"""
 Names:       Francis Hampton, Emily Gillespie, Daniel Dobyns, and Joshua Taylor
 Date:        December 12, 2026
 Assignment:  SDC435L Group Project - Week 5: SQLite Integration
 Program:     GitHub Archive Explorer (main.py)
 Objective:   A menu-driven Python application that imports the
              GitHubArchive-Dataset into different databases, performs
              CRUD (Create, Read, Update, Delete) operations on commit
              records, and provides three analysis features:
                Weeks 1-3: language leaderboard, repository popularity &
                           licenses, commit search & top contributors
                Week 4:    collaboration patterns, similar repositories,
                           language network (graph features)
                Week 5:    repository files & popularity, repository
                           languages, committers per repository
              Week 1 - Redis:     Strings, Sets, Sorted Sets and Hashes
              Week 2 - MongoDB:   Collections of documents, queries,
                                  indexes and aggregation pipelines
              Week 3 - Cassandra: A keyspace of query-first tables,
                                  partition and clustering keys, counter
                                  tables and parameterized CQL
              Week 4 - Neo4j:     A graph of nodes and relationships
                                  queried with Cypher
              Week 5 - SQLite:    Related tables with primary and foreign
                                  keys, SQL joins, a view, a trigger,
                                  a stored function and transactions
"""

import hashlib
import json
import os
import re
import sqlite3
import time
import zipfile
from getpass import getpass

# --
# Database drivers
# --
# Each driver is now optional: if one is not installed, only that database's
# menu is unavailable and the rest of the application still works.
# why: I ran into an issue week 2 with trying to run the pymongo portions while
# not having redis on my windows box, big headache
try:
    import redis
except ImportError:
    redis = None

try:
    import pymongo
except ImportError:
    pymongo = None

try:
    import cassandra
    from cassandra.auth import PlainTextAuthProvider
    from cassandra.cluster import Cluster, NoHostAvailable
    from cassandra.concurrent import execute_concurrent_with_args
    # Errors that mean a Cassandra request failed (bad query, timeout, server down)
    CASSANDRA_ERRORS = (cassandra.DriverException, cassandra.OperationTimedOut, NoHostAvailable)
except ImportError:
    cassandra = None
    CASSANDRA_ERRORS = ()

try:
    import neo4j
    from neo4j import GraphDatabase
    # Errors that mean a Neo4j request failed (bad query, wrong login, server down)
    NEO4J_ERRORS = (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError)
except ImportError:
    neo4j = None
    NEO4J_ERRORS = ()

# Read settings from a .env file if python-dotenv is installed (optional)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# --
# Settings (each one can be changed in a .env file)
# --
REDIS_HOST = os.getenv("REDIS_HOST", "127.0.0.1")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
MONGO_USER = os.getenv("MONGO_USER")            # optional login 
MONGO_PASSWORD = os.getenv("MONGO_PASSWORD")

CASS_HOST = os.getenv("CASS_HOST", "127.0.0.1")
CASS_PORT = int(os.getenv("CASS_PORT", "9042"))
CASS_USER = os.getenv("CASS_USER")              # optional login 
CASS_PASSWORD = os.getenv("CASS_PASSWORD")

NEO4J_URI = os.getenv("NEO4J_URI", "neo4j://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")    # asked for (hidden) when connecting if not set

SQLITE_DB = os.getenv("SQLITE_DB", "GitHubArchive.db")   # SQLite database file (created if missing)

# Location of the dataset: the .zip file, or a folder of extracted .json files
DATA_PATH = os.path.expanduser(os.getenv("DATA_PATH", "data/GitHubArchive-Dataset.zip"))

# Common words that are not added to the keyword search index
STOP_WORDS = {"the", "and", "for", "with", "from", "this", "that", "into",
              "add", "fix", "update", "remove", "use", "new", "not", "are"}


# --
# Input sanitizing helpers (based on week 2 feedback)
# --
# Every value typed by the user goes through one of these functions, so it is
# trimmed, stripped of control characters, limited in length and checked
# against the format it should have before any database sees it.
COMMIT_HASH_PATTERN = re.compile(r"^[0-9a-f]{40}$")              # 40 hexadecimal characters
REPO_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")  # owner/repo


def clean_input(prompt, max_length=200):
    """Read a line of input, remove non-printable characters and limit its length."""
    text = input(prompt)
    text = "".join(ch for ch in text if ch.isprintable())
    return text.strip()[:max_length]


def ask_yes_no(prompt):
    """Return True only if the user answers y or yes."""
    return clean_input(prompt + " (y/n): ", 3).lower() in ("y", "yes")


def ask_choice(prompt, choices):
    """Return the user's choice if it is one of the allowed choices, otherwise None."""
    choice = clean_input(prompt, 2)
    if choice not in choices:
        print("Invalid option.")
        return None
    return choice


def ask_number(prompt, default=10, maximum=100):
    """Ask for a whole number between 1 and maximum (uses the default if left blank)."""
    text = clean_input("{} [{}]: ".format(prompt, default), 5)
    if not text:
        return default
    if not text.isdigit() or int(text) < 1:
        print("Not a valid number - using {}.".format(default))
        return default
    return min(int(text), maximum)


def ask_commit_hash(action):
    """Ask for a commit hash and check it is a valid 40-character hexadecimal hash."""
    sha = clean_input("Enter the commit hash to {}: ".format(action), 40).lower()
    if not COMMIT_HASH_PATTERN.match(sha):
        print("Invalid hash - a commit hash is 40 characters using 0-9 and a-f.")
        return None
    return sha


def ask_repo_name(prompt="Repository name (owner/repo): "):
    """Ask for a repository name in owner/repo format."""
    repo = clean_input(prompt, 201)
    if not REPO_NAME_PATTERN.match(repo):
        print("Invalid repository name - use the format owner/repo (letters, numbers, - _ .).")
        return None
    return repo


def ask_new_commit():
    """Ask for the fields of a new commit. Returns (repo, author, message) or None."""
    repo = ask_repo_name()
    if not repo:
        return None
    author = clean_input("Author name: ", 100)
    message = clean_input("Commit message: ", 500)
    if not author or not message:
        print("Author name and commit message are required.")
        return None
    return repo, author, message


def ask_update():
    """Ask which commit field to change and its new value. Returns (choice, value) or None."""
    print("1. Commit message\n2. Author name\n3. Repository name")
    choice = ask_choice("Field to update: ", ("1", "2", "3"))
    if choice == "1":
        value = clean_input("New message: ", 500)
    elif choice == "2":
        value = clean_input("New author name: ", 100)
    elif choice == "3":
        value = ask_repo_name("New repository name (owner/repo): ")
    else:
        return None
    if not value:
        print("Update cancelled.")
        return None
    return choice, value


# --
# Dataset and commit helpers (shared by every database)
# --
def read_file(name):
    """Yield each JSON record in a dataset file (from the .zip or from a folder)."""
    if not os.path.exists(DATA_PATH):
        print("  Sorry...Data path not found: {}".format(DATA_PATH))
        return
    if DATA_PATH.lower().endswith(".zip"):
        z = zipfile.ZipFile(DATA_PATH)
        member = next((m for m in z.namelist() if os.path.basename(m) == name), None)
        if member is None:
            print("  {} not found - skipped".format(name))
            return
        f = (line.decode("utf-8") for line in z.open(member))
    else:
        found = [os.path.join(root, name) for root, _, files in os.walk(DATA_PATH) if name in files]
        if not found:
            print("  {} not found - skipped".format(name))
            return
        f = open(found[0], encoding="utf-8")

    print("  Loading {}".format(name))
    for line in f:
        if line.strip():
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue  # skip any line that is not valid JSON


def unique_commits():
    """Yield every commit from both commit files once (some commits are in both)."""
    seen = set()
    for name in ("Commits.json", "Sample_Commits.json"):
        for commit in read_file(name):
            if commit.get("commit") and commit["commit"] not in seen:
                seen.add(commit["commit"])
                yield commit


def repo_of(commit):
    """repo_name is a list in Commits.json but plain text in Sample_Commits.json."""
    repo = commit.get("repo_name") or "unknown"
    return repo[0] if isinstance(repo, list) else repo


def author_of(commit):
    """Return the author's name, or 'unknown' if it is missing."""
    return (commit.get("author") or {}).get("name") or "unknown"


def one_line(text, length=60):
    """Collapse tabs, new lines and extra spaces so text fits on one line."""
    return " ".join((text or "").split())[:length]


def words_in(commit):
    """Unique, lowercase words (3+ letters) from a commit message, used for keyword search."""
    words = set()
    for word in (commit.get("message") or "").lower().split():
        word = word.strip(".,:;!?()[]{}'\"`#*")
        if len(word) >= 3 and word.isalpha() and word not in STOP_WORDS:
            words.add(word)
    return words


def new_commit_hash(repo, author, message):
    """Make a Git-style 40-character SHA-1 hash for a commit created in the app."""
    return hashlib.sha1("{}{}{}{}".format(repo, author, message, time.time()).encode()).hexdigest()


def print_ranking(rows):
    """Print a numbered list of (name, number) pairs."""
    for rank, (name, score) in enumerate(rows, start=1):
        print("{:<4} {:<45} {:>12,}".format(rank, str(name)[:45], int(score)))
    if not rows:
        print("No data yet!! Load the dataset first (option 1).")


def print_commit_summary(repo, author, message):
    """Print the main fields of one commit."""
    print("\n  Repository: {}".format(repo))
    print("  Author:     {}".format(author))
    print("  Message:    {}".format(one_line(message, 100)))


# --
# ★★★ WEEK 1 - REDIS SECTION ★★★
# --
# --
# Redis helper functions
# --
def connect():
    """Connect to Redis and make sure the server is running."""
    if redis is None:
        print("The redis package is not installed. Run: pip install redis")
        return None
    print("Connecting to Redis at {}:{}...".format(REDIS_HOST, REDIS_PORT))
    r = redis.StrictRedis(host=REDIS_HOST, port=REDIS_PORT, db=0, decode_responses=True)
    try:
        r.ping()
    except redis.exceptions.ConnectionError:
        print("\nERROR: Could not connect to Redis.")
        print("Start the redis server and check it with: redis-cli ping")
        return None
    print("Connected!!")
    return r


def index_commit(pipe, commit, amount):
    """Add (amount=1) or remove (amount=-1) a commit from the search and ranking keys."""
    sha = commit["commit"]
    pipe.zincrby("top_authors", amount, author_of(commit))
    pipe.zincrby("repo_commits", amount, repo_of(commit))
    for word in words_in(commit):
        if amount > 0:
            pipe.sadd("word:" + word, sha)
        else:
            pipe.srem("word:" + word, sha)
    if amount < 0:  # drop authors/repos whose count reached 0
        pipe.zremrangebyscore("top_authors", "-inf", 0)
        pipe.zremrangebyscore("repo_commits", "-inf", 0)


def get_commit(r, sha):
    """Return a commit as a dictionary, or None if it is not stored."""
    data = r.get("commit:" + sha)
    return json.loads(data) if data else None


def ask_for_commit(r, action):
    """Show sample hashes, ask for one, and return (hash, commit)."""
    print("Sample commit hashes:")
    for sha in r.srandmember("commits", 3):
        print("  " + sha)
    sha = ask_commit_hash(action)
    if not sha:
        return None, None
    commit = get_commit(r, sha)
    if not commit:
        print("No commit found with hash {}.".format(sha))
    return sha, commit


# --
# ***REDIS CREATE SECTION***
# --
def load_dataset(r):
    """Import the dataset into Redis."""
    if r.dbsize() > 0:
        if not ask_yes_no("Redis already has data. Clear it and reload?"):
            return
        r.flushdb()

    print("Importing data from {} ...".format(DATA_PATH))
    pipe = r.pipeline(transaction=False)  # sends commands in batches (much faster)

    # Commits -> one String per commit, plus search and ranking keys
    for count, commit in enumerate(unique_commits(), start=1):
        pipe.set("commit:" + commit["commit"], json.dumps(commit))
        pipe.sadd("commits", commit["commit"])
        index_commit(pipe, commit, 1)
        if count % 1000 == 0:
            pipe.execute()
    pipe.execute()

    # Watcher counts -> Sorted Set
    for i, repo in enumerate(read_file("Sample_Repos.json"), start=1):
        pipe.zadd("repo_watchers", {repo["repo_name"]: int(repo["watch_count"])})
        if i % 1000 == 0:
            pipe.execute()
    pipe.execute()

    # Licenses -> Hash (repo -> license) and Sorted Set (license -> count)
    for repo in read_file("Licenses.json"):
        pipe.hset("repo_licenses", repo["repo_name"], repo["license"])
        pipe.zincrby("license_counts", 1, repo["license"])
    pipe.execute()

    # Languages -> totals counted in Python first (3.3 million rows), then saved
    print("  (Languages.json is large - this takes a minute)")
    repos_per_lang, bytes_per_lang = {}, {}
    commit_repos = set(r.zrange("repo_commits", 0, -1))
    for row in read_file("Languages.json"):
        for lang in row.get("language") or []:
            name = lang["name"]
            repos_per_lang[name] = repos_per_lang.get(name, 0) + 1
            bytes_per_lang[name] = bytes_per_lang.get(name, 0) + int(lang["bytes"])
        # Remember the languages of repositories that also have commits
        if row.get("language") and row["repo_name"] in commit_repos:
            names = ", ".join(lang["name"] for lang in row["language"])
            pipe.hset("repo_languages", row["repo_name"], names)
    pipe.execute()
    if repos_per_lang:
        r.zadd("lang_repos", repos_per_lang)
        r.zadd("lang_bytes", bytes_per_lang)

    print("\nData imported successfully!! {:,} commits, {:,} repositories, {:,} languages."
          .format(r.scard("commits"), r.zcard("repo_watchers"), r.zcard("lang_repos")))


def create_commit(r):
    """Create a new commit from values entered by the user."""
    print("\n~ Create a Commit ~")
    fields = ask_new_commit()
    if not fields:
        return
    repo, author, message = fields
    sha = new_commit_hash(repo, author, message)
    commit = {"commit": sha, "author": {"name": author}, "message": message,
              "subject": message, "parent": [], "repo_name": repo}

    pipe = r.pipeline()
    pipe.set("commit:" + sha, json.dumps(commit))
    pipe.sadd("commits", sha)
    index_commit(pipe, commit, 1)
    pipe.execute()
    print("Commit created with hash: {}".format(sha))


# --
# ***REDIS READ SECTION***
# --
def read_commit(r):
    """Look up a commit by its hash."""
    print("\n~ Read a Commit ~")
    sha, commit = ask_for_commit(r, "read")
    if commit:
        print_commit_summary(repo_of(commit), author_of(commit), commit.get("message"))
        if ask_yes_no("\nShow full JSON?"):
            print(json.dumps(commit, indent=2))


# --
# ***REDIS UPDATE SECTION***
# --
def update_commit(r):
    """Change the message, author or repository of a commit."""
    print("\n~ Update a Commit ~")
    sha, commit = ask_for_commit(r, "update")
    if not commit:
        return
    change = ask_update()
    if not change:
        return
    choice, value = change

    pipe = r.pipeline()
    index_commit(pipe, commit, -1)          # remove the old values...
    if choice == "1":
        commit["message"] = commit["subject"] = value
    elif choice == "2":
        commit["author"] = dict(commit.get("author") or {}, name=value)
    else:
        commit["repo_name"] = value
    pipe.set("commit:" + sha, json.dumps(commit))
    index_commit(pipe, commit, 1)           # ...and add the new ones
    pipe.execute()
    print("Commit updated.")


# --
# ***REDIS DELETE SECTION***
# --
def delete_commit(r):
    """Delete a commit and remove it from the search and ranking keys."""
    print("\n~ Delete a Commit ~")
    sha, commit = ask_for_commit(r, "delete")
    if not commit or not ask_yes_no("Are you sure?"):
        return

    pipe = r.pipeline()
    index_commit(pipe, commit, -1)
    pipe.delete("commit:" + sha)
    pipe.srem("commits", sha)
    pipe.execute()
    print("Commit deleted.")


# --
# ***REDIS KEY FEATURES***
# --
def language_leaderboard(r):
    """Feature 1: rank languages by number of repositories or by bytes of code."""
    print("\n~ Language Leaderboard ~")
    print("1. By number of repositories\n2. By total size of code (bytes)")
    choice = ask_choice("Choose: ", ("1", "2"))
    if not choice:
        return
    key = "lang_bytes" if choice == "2" else "lang_repos"
    rows = r.zrevrange(key, 0, ask_number("How many languages to show", 15) - 1, withscores=True)
    print_ranking(rows)


def repo_popularity(r):
    """Feature 2: most-watched repositories, repository lookup, license breakdown."""
    print("\n~ Repository Popularity & Licenses ~")
    print("1. Most-watched repositories\n2. Look up a repository\n3. License breakdown")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        rows = r.zrevrange("repo_watchers", 0, ask_number("How many to show") - 1, withscores=True)
        print_ranking(rows)
    elif choice == "2":
        repo = ask_repo_name()
        if not repo:
            return
        watchers = r.zscore("repo_watchers", repo)
        print("\n  Repository: {}".format(repo))
        if watchers is not None:
            rank = r.zrevrank("repo_watchers", repo) + 1
            print("  Watchers:   {:,} (rank #{:,})".format(int(watchers), rank))
        print("  License:    {}".format(r.hget("repo_licenses", repo) or "not listed"))
        print("  Languages:  {}".format(r.hget("repo_languages", repo) or "not listed"))
        print("  Commits in dataset: {}".format(int(r.zscore("repo_commits", repo) or 0)))
    elif choice == "3":
        print_ranking(r.zrevrange("license_counts", 0, -1, withscores=True))


def commit_search(r):
    """Feature 3: keyword search on commit messages and top contributors."""
    print("\n~ Commit Search & Top Contributors ~")
    print("1. Search commit messages\n2. Most active authors\n3. Repositories with the most commits")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        words = words_in({"message": clean_input("Keyword(s), e.g. memory leak: ", 100)})
        if not words:
            print("Enter at least one word with 3+ letters.")
            return
        matches = r.sinter(["word:" + w for w in words])  # commits containing ALL the words
        print("\n{:,} commits found.".format(len(matches)))
        for sha in list(matches)[:10]:
            commit = get_commit(r, sha)
            print("  {}  {:<30} {}".format(sha[:10], repo_of(commit)[:30], one_line(commit.get("message"))))
    elif choice in ("2", "3"):
        key = "top_authors" if choice == "2" else "repo_commits"
        print_ranking(r.zrevrange(key, 0, ask_number("How many to show") - 1, withscores=True))


# --
# Redis menu
# --
def redis_menu(r):
    actions = {"1": load_dataset, "2": create_commit, "3": read_commit, "4": update_commit,
               "5": delete_commit, "6": language_leaderboard, "7": repo_popularity,
               "8": commit_search}
    while True:
        print("\n ★ Redis({:,} commits stored)★".format(r.scard("commits")))
        print("1. Load dataset into Redis")
        print("2. Create a commit")
        print("3. Read a commit")
        print("4. Update a commit")
        print("5. Delete a commit")
        print("6. Language leaderboard")
        print("7. Repository popularity & licenses")
        print("8. Commit search & top contributors")
        print("0. Back to main menu")
        choice = clean_input("Choose an option: ", 2)
        if choice == "0":
            return
        if choice in actions:
            try:
                actions[choice](r)
            except redis.exceptions.RedisError as error:
                print("Redis error!! {}".format(error))
        else:
            print("Invalid option.")


# --
# ★★★ WEEK 2 - MONGODB SECTION ★★★
# --
# --
# MongoDB helper functions
# --
def mongo_connect():
    """Connect to the local Mongo database and make sure it is running."""
    if pymongo is None:
        print("The pymongo package is not installed. Run: pip install pymongo")
        return None
    print("Connecting to local Mongo database...")
    try:
        if MONGO_USER:
            # Log in with a database user, as in the securing guided practice
            myClient = pymongo.MongoClient(MONGO_URI, username=MONGO_USER, password=MONGO_PASSWORD,
                                           authMechanism="SCRAM-SHA-256", serverSelectionTimeoutMS=3000)
        else:
            myClient = pymongo.MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
        myClient.admin.command("ping")
    except pymongo.errors.PyMongoError:
        print("\nERROR: Could not connect to MongoDB.")
        print("Check that MongoDB is running and MONGO_URI is mongodb://localhost:27017/")
        return None
    print("Connected!!")
    return myClient["GitHubArchive"]


def mongo_insert(myCollection, documents, batch_size=5000):
    """Insert documents in batches with insert_many (much faster than insert_one)."""
    batch = []
    for doc in documents:
        batch.append(doc)
        if len(batch) == batch_size:
            myCollection.insert_many(batch)
            batch = []
    if batch:
        myCollection.insert_many(batch)


def mongo_ask_for_commit(db, action):
    """Show sample hashes, ask for one, and return (hash, commit document)."""
    print("Sample commit hashes:")
    for doc in db["Commits"].aggregate([{"$sample": {"size": 3}}]):
        print("  " + doc["commit"])
    sha = ask_commit_hash(action)
    if not sha:
        return None, None
    commit = db["Commits"].find_one({"commit": sha}, {"_id": 0})
    if not commit:
        print("No commit found with hash {}.".format(sha))
    return sha, commit


# --
# ***MONGODB CREATE SECTION***
# --
def mongo_load_dataset(db):
    """Import the dataset into MongoDB collections."""
    if db.list_collection_names():
        if not ask_yes_no("MongoDB already has data. Clear it and reload?"):
            return
        for name in db.list_collection_names():
            db[name].drop()

    print("Importing data from {} ...".format(DATA_PATH))

    # Commits -> Commits collection (repo_name is saved as plain text)
    def commits():
        for commit in unique_commits():
            commit["repo_name"] = repo_of(commit)
            yield commit
    mongo_insert(db["Commits"], commits())

    # Watcher counts -> Repos collection (watch_count saved as a number)
    mongo_insert(db["Repos"], ({"repo_name": repo["repo_name"], "watch_count": int(repo["watch_count"])}
                               for repo in read_file("Sample_Repos.json")))

    # Licenses -> Licenses collection
    mongo_insert(db["Licenses"], read_file("Licenses.json"))

    # Languages -> Languages collection (only repos that list a language)
    print("  (Languages.json is large - this takes a few minutes)")
    def languages():
        for row in read_file("Languages.json"):
            if row.get("language"):
                yield {"repo_name": row["repo_name"],
                       "language": [{"name": lang["name"], "bytes": int(lang["bytes"])}
                                    for lang in row["language"]]}
    mongo_insert(db["Languages"], languages())

    # Indexes make searching and sorting these fields much faster
    print("  Creating indexes...")
    db["Commits"].create_index("commit", unique=True)
    db["Commits"].create_index("repo_name")
    db["Repos"].create_index("repo_name")
    db["Repos"].create_index([("watch_count", pymongo.DESCENDING)])
    db["Licenses"].create_index("repo_name")
    db["Languages"].create_index("repo_name")

    print("\nData imported successfully!!")
    print("List of available collections in this database: ")
    print(db.list_collection_names())
    print("{:,} commits, {:,} repositories, {:,} language documents.".format(
        db["Commits"].count_documents({}), db["Repos"].count_documents({}),
        db["Languages"].count_documents({})))


def mongo_create_commit(db):
    """Insert a new commit document from values entered by the user."""
    print("\n~ Create a Commit ~")
    fields = ask_new_commit()
    if not fields:
        return
    repo, author, message = fields
    sha = new_commit_hash(repo, author, message)
    newData = {"commit": sha, "author": {"name": author}, "message": message,
               "subject": message, "parent": [], "repo_name": repo}
    db["Commits"].insert_one(newData)
    print("New document inserted with hash: {}".format(sha))


# --
# ***MONGODB READ SECTION***
# --
def mongo_read_commit(db):
    """Look up a commit document by its hash."""
    print("\n~ Read a Commit ~")
    sha, commit = mongo_ask_for_commit(db, "read")
    if commit:
        print_commit_summary(commit.get("repo_name"), author_of(commit), commit.get("message"))
        if ask_yes_no("\nShow full document?"):
            print(json.dumps(commit, indent=2))


# --
# ***MONGODB UPDATE SECTION***
# --
def mongo_update_commit(db):
    """Change one field of a commit document with $set."""
    print("\n~ Update a Commit ~")
    sha, commit = mongo_ask_for_commit(db, "update")
    if not commit:
        return
    change = ask_update()
    if not change:
        return
    choice, value = change

    if choice == "1":
        updateData = {"$set": {"message": value, "subject": value}}
    elif choice == "2":
        updateData = {"$set": {"author.name": value}}   # dot notation updates a nested field
    else:
        updateData = {"$set": {"repo_name": value}}
    db["Commits"].update_one({"commit": sha}, updateData)

    print("Document has been updated to: ")
    print(db["Commits"].find_one({"commit": sha}, {"_id": 0, "repo_name": 1, "author": 1, "subject": 1}))


# --
# ***MONGODB DELETE SECTION***
# --
def mongo_delete_commit(db):
    """Delete one commit document."""
    print("\n~ Delete a Commit ~")
    sha, commit = mongo_ask_for_commit(db, "delete")
    if not commit or not ask_yes_no("Are you sure?"):
        return

    print("Number of documents before: {:,}".format(db["Commits"].count_documents({})))
    db["Commits"].delete_one({"commit": sha})
    print("Number of documents after:  {:,}".format(db["Commits"].count_documents({})))
    print("Commit deleted.")


# --
# ***MONGODB KEY FEATURES***
# --
def mongo_language_leaderboard(db):
    """Feature 1: rank languages using an aggregation pipeline."""
    print("\n~ Language Leaderboard ~")
    print("1. By number of repositories\n2. By total size of code (bytes)")
    choice = ask_choice("Choose: ", ("1", "2"))
    if not choice:
        return
    field = "bytes" if choice == "2" else "repos"
    n = ask_number("How many languages to show", 15)
    print("Counting... (this can take a few seconds)")

    pipeline = [
        {"$unwind": "$language"},                        # one document per language
        {"$group": {"_id": "$language.name",             # group by language name
                    "repos": {"$sum": 1},
                    "bytes": {"$sum": "$language.bytes"}}},
        {"$sort": {field: -1}},
        {"$limit": n},
    ]
    print_ranking([(doc["_id"], doc[field]) for doc in db["Languages"].aggregate(pipeline)])


def mongo_repo_popularity(db):
    """Feature 2: most-watched repositories, repository lookup, license breakdown."""
    print("\n~ Repository Popularity & Licenses ~")
    print("1. Most-watched repositories\n2. Look up a repository\n3. License breakdown")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        query = db["Repos"].find({}, {"_id": 0}).sort("watch_count", pymongo.DESCENDING)
        print_ranking([(doc["repo_name"], doc["watch_count"])
                       for doc in query.limit(ask_number("How many to show"))])
    elif choice == "2":
        repo = ask_repo_name()
        if not repo:
            return
        repo_doc = db["Repos"].find_one({"repo_name": repo})
        license_doc = db["Licenses"].find_one({"repo_name": repo})
        language_doc = db["Languages"].find_one({"repo_name": repo})
        print("\n  Repository: {}".format(repo))
        if repo_doc:
            # Rank = number of repositories with more watchers, plus one
            rank = db["Repos"].count_documents({"watch_count": {"$gt": repo_doc["watch_count"]}}) + 1
            print("  Watchers:   {:,} (rank #{:,})".format(repo_doc["watch_count"], rank))
        print("  License:    {}".format(license_doc["license"] if license_doc else "not listed"))
        print("  Languages:  {}".format(", ".join(lang["name"] for lang in language_doc["language"])
                                        if language_doc else "not listed"))
        print("  Commits in dataset: {}".format(db["Commits"].count_documents({"repo_name": repo})))
    elif choice == "3":
        pipeline = [{"$group": {"_id": "$license", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1}}]
        print_ranking([(doc["_id"], doc["count"]) for doc in db["Licenses"].aggregate(pipeline)])


def mongo_commit_search(db):
    """Feature 3: keyword search on commit messages and top contributors."""
    print("\n~ Commit Search & Top Contributors ~")
    print("1. Search commit messages\n2. Most active authors\n3. Repositories with the most commits")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        words = clean_input("Keyword(s), e.g. memory leak: ", 100).split()[:5]
        if not words:
            print("Enter at least one word.")
            return
        # $regex finds the word anywhere in the message; $and requires ALL the words.
        # re.escape() makes special characters like * or ( search for themselves.
        query = {"$and": [{"message": {"$regex": re.escape(w), "$options": "i"}} for w in words]}
        print("\n{:,} commits found.".format(db["Commits"].count_documents(query)))
        showFields = {"_id": False, "commit": True, "repo_name": True, "message": True}
        for doc in db["Commits"].find(query, showFields).limit(10):
            print("  {}  {:<30} {}".format(doc["commit"][:10], doc["repo_name"][:30], one_line(doc.get("message"))))
    elif choice in ("2", "3"):
        field = "$author.name" if choice == "2" else "$repo_name"
        pipeline = [{"$group": {"_id": field, "commits": {"$sum": 1}}},
                    {"$sort": {"commits": -1}},
                    {"$limit": ask_number("How many to show")}]
        print_ranking([(doc["_id"] or "unknown", doc["commits"])
                       for doc in db["Commits"].aggregate(pipeline)])


# --
# MongoDB menu
# --
def mongo_menu(db):
    actions = {"1": mongo_load_dataset, "2": mongo_create_commit, "3": mongo_read_commit,
               "4": mongo_update_commit, "5": mongo_delete_commit,
               "6": mongo_language_leaderboard, "7": mongo_repo_popularity,
               "8": mongo_commit_search}
    while True:
        print("\n ★ MongoDB({:,} commits stored)★".format(db["Commits"].count_documents({})))
        print("1. Load dataset into MongoDB")
        print("2. Create a commit")
        print("3. Read a commit")
        print("4. Update a commit")
        print("5. Delete a commit")
        print("6. Language leaderboard")
        print("7. Repository popularity & licenses")
        print("8. Commit search & top contributors")
        print("0. Back to main menu")
        choice = clean_input("Choose an option: ", 2)
        if choice == "0":
            return
        if choice in actions:
            try:
                actions[choice](db)
            except pymongo.errors.PyMongoError as error:
                print("MongoDB error!! {}".format(error))
        else:
            print("Invalid option.")


# --
# ★★★ WEEK 3 - CASSANDRA SECTION ★★★
# --

KEYSPACE = "GitHubArchive"
WATCHERS_BUCKET = "all"    # repos_by_watchers keeps every repository in one sorted partition

CASSANDRA_TABLES = [
    """CREATE TABLE IF NOT EXISTS commits (
           commit_hash text PRIMARY KEY,
           repo_name text,
           author_name text,
           author_email text,
           subject text,
           message text
       );""",
    """CREATE TABLE IF NOT EXISTS commits_by_repo (
           repo_name text,
           commit_hash text,
           subject text,
           PRIMARY KEY ((repo_name), commit_hash)
       );""",
    """CREATE TABLE IF NOT EXISTS commit_words (
           word text,
           commit_hash text,
           PRIMARY KEY ((word), commit_hash)
       );""",
    """CREATE TABLE IF NOT EXISTS repos (
           repo_name text PRIMARY KEY,
           watch_count int,
           license text,
           languages text
       );""",
    """CREATE TABLE IF NOT EXISTS repos_by_watchers (
           bucket text,
           watch_count int,
           repo_name text,
           PRIMARY KEY ((bucket), watch_count, repo_name)
       ) WITH CLUSTERING ORDER BY (watch_count DESC, repo_name ASC);""",
    """CREATE TABLE IF NOT EXISTS language_stats (
           language text PRIMARY KEY,
           repo_count counter,
           code_bytes counter
       );""",
    """CREATE TABLE IF NOT EXISTS license_counts (
           license text PRIMARY KEY,
           repo_count counter
       );""",
    """CREATE TABLE IF NOT EXISTS author_commits (
           author_name text PRIMARY KEY,
           commit_count counter
       );""",
    """CREATE TABLE IF NOT EXISTS repo_commits (
           repo_name text PRIMARY KEY,
           commit_count counter
       );""",
    """CREATE TABLE IF NOT EXISTS stats (
           name text PRIMARY KEY,
           total counter
       );""",
]


# --
# Cassandra helper functions
# --
def cass_connect():
    """Connect to the local Cassandra cluster and set up the keyspace and tables."""
    if cassandra is None:
        print("The cassandra-driver package is not installed. Run: pip install cassandra-driver")
        return None
    print("Connecting to local Cassandra database...")
    try:
        # Log in with a username and password (SASL) if one is set, as in the securing guide
        auth = PlainTextAuthProvider(username=CASS_USER, password=CASS_PASSWORD) if CASS_USER else None
        cluster = Cluster([CASS_HOST], port=CASS_PORT, auth_provider=auth)
        session = cluster.connect()
        cass_create_schema(session)
    except CASSANDRA_ERRORS:
        print("\nERROR: Could not connect to Cassandra.")
        print("Start it with: sudo systemctl start cassandra  (check it with: nodetool status)")
        return None
    print("Connected!!")
    return session


def cass_create_schema(session):
    """Create the keyspace and tables if they do not exist yet, then use the keyspace."""
    session.execute("""
        CREATE KEYSPACE IF NOT EXISTS {} WITH
        replication = {{'class':'SimpleStrategy','replication_factor':1}};
    """.format(KEYSPACE))
    session.execute("USE {};".format(KEYSPACE))
    for table in CASSANDRA_TABLES:
        session.execute(table)


def cass_insert_many(session, query, rows, chunk_size=5000):
    """Run a prepared statement for many rows at once (100 requests at a time).

    Sending rows one by one with session.execute(), as in the guided practice,
    would take far too long for hundreds of thousands of rows.
    """
    statement = session.prepare(query)
    chunk = []
    for row in rows:
        chunk.append(row)
        if len(chunk) == chunk_size:
            execute_concurrent_with_args(session, statement, chunk, concurrency=100)
            chunk = []
    if chunk:
        execute_concurrent_with_args(session, statement, chunk, concurrency=100)


def cass_count(session, table, key_column, key):
    """Read one counter value (0 if the row does not exist)."""
    column = {"stats": "total", "repo_commits": "commit_count", "author_commits": "commit_count"}[table]
    row = session.execute("SELECT {} FROM {} WHERE {} = %s;".format(column, table, key_column), [key]).one()
    return getattr(row, column) if row else 0


def cass_get_commit(session, sha):
    """Return one row from the commits table, or None."""
    return session.execute("SELECT * FROM commits WHERE commit_hash = %s;", [sha]).one()


def cass_index_commit(session, sha, repo, author, subject, message, amount):
    """Add (amount=1) or remove (amount=-1) a commit from every query table and counter.

    The commits table itself is written by the caller; this keeps the other
    tables that copy its data in step with it.
    """
    if amount > 0:
        session.execute("INSERT INTO commits_by_repo (repo_name, commit_hash, subject) VALUES (%s, %s, %s);",
                        [repo, sha, subject])
    else:
        session.execute("DELETE FROM commits_by_repo WHERE repo_name = %s AND commit_hash = %s;", [repo, sha])
    for word in words_in({"message": message}):
        if amount > 0:
            session.execute("INSERT INTO commit_words (word, commit_hash) VALUES (%s, %s);", [word, sha])
        else:
            session.execute("DELETE FROM commit_words WHERE word = %s AND commit_hash = %s;", [word, sha])
    session.execute("UPDATE author_commits SET commit_count = commit_count + %s WHERE author_name = %s;",
                    [amount, author])
    session.execute("UPDATE repo_commits SET commit_count = commit_count + %s WHERE repo_name = %s;",
                    [amount, repo])
    session.execute("UPDATE stats SET total = total + %s WHERE name = 'commits';", [amount])


def cass_ask_for_commit(session, action):
    """Show sample hashes, ask for one, and return (hash, commit row)."""
    print("Sample commit hashes:")
    for row in session.execute("SELECT commit_hash FROM commits LIMIT 3;"):
        print("  " + row.commit_hash)
    sha = ask_commit_hash(action)
    if not sha:
        return None, None
    row = cass_get_commit(session, sha)
    if not row:
        print("No commit found with hash {}.".format(sha))
    return sha, row


# --
# ***CASSANDRA CREATE SECTION***
# --
def cass_load_dataset(session):
    """Import the dataset into the Cassandra tables."""
    if cass_count(session, "stats", "name", "commits") > 0:
        if not ask_yes_no("Cassandra already has data. Clear it and reload?"):
            return
        print("Removing the {} keyspace...".format(KEYSPACE))
        session.execute("DROP KEYSPACE IF EXISTS {};".format(KEYSPACE))
        cass_create_schema(session)

    print("Importing data from {} ...".format(DATA_PATH))

    # Commits -> commits, commits_by_repo and commit_words tables.
    # Author and repository totals are counted in Python and saved once each.
    commit_rows, by_repo_rows, word_rows = [], [], []
    author_totals, repo_totals = {}, {}
    for commit in unique_commits():
        sha, repo, author = commit["commit"], repo_of(commit), author_of(commit)
        subject = one_line(commit.get("subject") or commit.get("message"), 200)
        commit_rows.append([sha, repo, author, (commit.get("author") or {}).get("email"),
                            subject, commit.get("message")])
        by_repo_rows.append([repo, sha, subject])
        word_rows.extend([word, sha] for word in words_in(commit))
        author_totals[author] = author_totals.get(author, 0) + 1
        repo_totals[repo] = repo_totals.get(repo, 0) + 1

    cass_insert_many(session, """INSERT INTO commits (commit_hash, repo_name, author_name, author_email,
                                 subject, message) VALUES (?, ?, ?, ?, ?, ?);""", commit_rows)
    cass_insert_many(session, "INSERT INTO commits_by_repo (repo_name, commit_hash, subject) VALUES (?, ?, ?);",
                     by_repo_rows)
    print("  Building the keyword search table...")
    cass_insert_many(session, "INSERT INTO commit_words (word, commit_hash) VALUES (?, ?);", word_rows)
    cass_insert_many(session, "UPDATE author_commits SET commit_count = commit_count + ? WHERE author_name = ?;",
                     ([total, author] for author, total in author_totals.items()))
    cass_insert_many(session, "UPDATE repo_commits SET commit_count = commit_count + ? WHERE repo_name = ?;",
                     ([total, repo] for repo, total in repo_totals.items()))
    session.execute("UPDATE stats SET total = total + %s WHERE name = 'commits';", [len(commit_rows)])

    # Watcher counts -> repos table and the sorted repos_by_watchers table
    repo_rows = [[repo["repo_name"], int(repo["watch_count"])] for repo in read_file("Sample_Repos.json")]
    cass_insert_many(session, "INSERT INTO repos (repo_name, watch_count) VALUES (?, ?);", repo_rows)
    cass_insert_many(session, "INSERT INTO repos_by_watchers (bucket, watch_count, repo_name) VALUES (?, ?, ?);",
                     ([WATCHERS_BUCKET, watchers, name] for name, watchers in repo_rows))

    # Licenses -> license column in repos (an UPDATE creates the row if it is missing:
    # Cassandra "upserts") and the license_counts counter table
    license_rows = [[row["license"], row["repo_name"]] for row in read_file("Licenses.json")]
    cass_insert_many(session, "UPDATE repos SET license = ? WHERE repo_name = ?;", license_rows)
    license_totals = {}
    for license_name, _ in license_rows:
        license_totals[license_name] = license_totals.get(license_name, 0) + 1
    cass_insert_many(session, "UPDATE license_counts SET repo_count = repo_count + ? WHERE license = ?;",
                     ([total, name] for name, total in license_totals.items()))

    # Languages -> totals counted in Python first (3.3 million rows), then saved as counters.
    # Each repository's language list is only kept for repositories used elsewhere.
    print("  (Languages.json is large - this takes a few minutes)")
    keep_repos = set(repo_totals) | {name for _, name in license_rows}
    repos_per_lang, bytes_per_lang, language_rows = {}, {}, []
    for row in read_file("Languages.json"):
        languages = row.get("language") or []
        for lang in languages:
            repos_per_lang[lang["name"]] = repos_per_lang.get(lang["name"], 0) + 1
            bytes_per_lang[lang["name"]] = bytes_per_lang.get(lang["name"], 0) + int(lang["bytes"])
        if languages and row["repo_name"] in keep_repos:
            language_rows.append([", ".join(lang["name"] for lang in languages), row["repo_name"]])
    cass_insert_many(session, "UPDATE repos SET languages = ? WHERE repo_name = ?;", language_rows)
    cass_insert_many(session, """UPDATE language_stats SET repo_count = repo_count + ?,
                                 code_bytes = code_bytes + ? WHERE language = ?;""",
                     ([repos_per_lang[name], bytes_per_lang[name], name] for name in repos_per_lang))

    print("\nData imported successfully!! {:,} commits, {:,} repositories, {:,} languages."
          .format(len(commit_rows), len(repo_rows), len(repos_per_lang)))


def cass_create_commit(session):
    """Insert a new commit into the commits table and its query tables."""
    print("\n~ Create a Commit ~")
    fields = ask_new_commit()
    if not fields:
        return
    repo, author, message = fields
    sha = new_commit_hash(repo, author, message)
    query = """INSERT INTO commits (commit_hash, repo_name, author_name, subject, message)
               VALUES (%s, %s, %s, %s, %s);"""
    session.execute(query, [sha, repo, author, message, message])
    cass_index_commit(session, sha, repo, author, message, message, 1)
    print("New row inserted with hash: {}".format(sha))


# --
# ***CASSANDRA READ SECTION***
# --
def cass_read_commit(session):
    """Look up a commit by its partition key (commit_hash)."""
    print("\n~ Read a Commit ~")
    sha, row = cass_ask_for_commit(session, "read")
    if row:
        print_commit_summary(row.repo_name, row.author_name, row.message)
        if ask_yes_no("\nShow full row?"):
            for column, value in row._asdict().items():
                print("  {:<13} {}".format(column + ":", value))


# --
# ***CASSANDRA UPDATE SECTION***
# --
def cass_update_commit(session):
    """Change one column of a commit and keep the copies in other tables in step."""
    print("\n~ Update a Commit ~")
    sha, row = cass_ask_for_commit(session, "update")
    if not row:
        return
    change = ask_update()
    if not change:
        return
    choice, value = change

    repo, author, subject, message = row.repo_name, row.author_name, row.subject, row.message
    # Remove the old values from the query tables and counters...
    cass_index_commit(session, sha, repo, author, subject, message, -1)
    if choice == "1":
        subject = message = value
        session.execute("UPDATE commits SET subject = %s, message = %s WHERE commit_hash = %s;",
                        [value, value, sha])
    elif choice == "2":
        author = value
        session.execute("UPDATE commits SET author_name = %s WHERE commit_hash = %s;", [value, sha])
    else:
        repo = value
        session.execute("UPDATE commits SET repo_name = %s WHERE commit_hash = %s;", [value, sha])
    # ...and add the new ones
    cass_index_commit(session, sha, repo, author, subject, message, 1)

    updated = cass_get_commit(session, sha)
    print("Row has been updated to: ")
    print("  repo_name={}, author_name={}, subject={}".format(
        updated.repo_name, updated.author_name, one_line(updated.subject)))


# --
# ***CASSANDRA DELETE SECTION***
# --
def cass_delete_commit(session):
    """Delete a commit row and its copies in the query tables."""
    print("\n~ Delete a Commit ~")
    sha, row = cass_ask_for_commit(session, "delete")
    if not row or not ask_yes_no("Are you sure?"):
        return

    print("Number of commits before: {:,}".format(cass_count(session, "stats", "name", "commits")))
    cass_index_commit(session, sha, row.repo_name, row.author_name, row.subject, row.message, -1)
    session.execute("DELETE FROM commits WHERE commit_hash = %s;", [sha])
    print("Number of commits after:  {:,}".format(cass_count(session, "stats", "name", "commits")))
    print("Commit deleted.")


# --
# ***CASSANDRA KEY FEATURES***
# --
def cass_language_leaderboard(session):
    """Feature 1: rank languages using the language_stats counter table."""
    print("\n~ Language Leaderboard ~")
    print("1. By number of repositories\n2. By total size of code (bytes)")
    choice = ask_choice("Choose: ", ("1", "2"))
    if not choice:
        return
    n = ask_number("How many languages to show", 15)
    # Cassandra cannot sort a whole table by a counter (ORDER BY only works on
    # clustering columns inside one partition), so the rows are sorted in Python.
    rows = session.execute("SELECT language, repo_count, code_bytes FROM language_stats;")
    if choice == "2":
        ranking = [(row.language, row.code_bytes) for row in rows]
    else:
        ranking = [(row.language, row.repo_count) for row in rows]
    print_ranking(sorted(ranking, key=lambda pair: pair[1], reverse=True)[:n])


def cass_repo_popularity(session):
    """Feature 2: most-watched repositories, repository lookup, license distribution."""
    print("\n~ Repository Popularity & Licenses ~")
    print("1. Most-watched repositories\n2. Look up a repository\n3. License distribution")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        # repos_by_watchers is already stored in watch_count DESC order (clustering
        # order), so the top repositories are simply the first rows of the partition.
        query = "SELECT repo_name, watch_count FROM repos_by_watchers WHERE bucket = %s LIMIT %s;"
        rows = session.execute(query, [WATCHERS_BUCKET, ask_number("How many to show")])
        print_ranking([(row.repo_name, row.watch_count) for row in rows])
    elif choice == "2":
        repo = ask_repo_name()
        if not repo:
            return
        row = session.execute("SELECT * FROM repos WHERE repo_name = %s;", [repo]).one()
        print("\n  Repository: {}".format(repo))
        if row and row.watch_count is not None:
            # Rank = repositories with more watchers + 1 (a range on the clustering column)
            try:
                query = "SELECT COUNT(*) FROM repos_by_watchers WHERE bucket = %s AND watch_count > %s;"
                rank = session.execute(query, [WATCHERS_BUCKET, row.watch_count]).one().count + 1
                print("  Watchers:   {:,} (rank #{:,})".format(row.watch_count, rank))
            except CASSANDRA_ERRORS:
                print("  Watchers:   {:,} (rank unavailable - query timed out)".format(row.watch_count))
        print("  License:    {}".format(row.license if row and row.license else "not listed"))
        print("  Languages:  {}".format(row.languages if row and row.languages else "not listed"))
        print("  Commits in dataset: {}".format(cass_count(session, "repo_commits", "repo_name", repo)))
    elif choice == "3":
        rows = session.execute("SELECT license, repo_count FROM license_counts;")
        ranking = sorted(((row.license, row.repo_count) for row in rows), key=lambda pair: pair[1], reverse=True)
        total = sum(count for _, count in ranking) or 1
        for rank, (license_name, count) in enumerate(ranking, start=1):
            bar = "#" * int(count / ranking[0][1] * 30)   # simple text bar chart
            print("{:<4} {:<15} {:>8,} {:>6.1f}%  {}".format(rank, license_name, count, count / total * 100, bar))
        if not ranking:
            print("No data yet!! Load the dataset first (option 1).")


def cass_commit_search(session):
    """Feature 3: keyword search, top contributors and trending repositories."""
    print("\n~ Commit Search & Top Contributors ~")
    print("1. Search commit messages\n2. Most active authors\n3. Repositories with the most commits")
    print("4. List a repository's commits")
    choice = ask_choice("Choose: ", ("1", "2", "3", "4"))

    if choice == "1":
        words = list(words_in({"message": clean_input("Keyword(s), e.g. memory leak: ", 100)}))[:5]
        if not words:
            print("Enter at least one word with 3+ letters.")
            return
        # Each word is its own partition in commit_words, so each lookup is fast.
        # Commits containing ALL the words = the intersection of the results.
        matches = None
        for word in words:
            rows = session.execute("SELECT commit_hash FROM commit_words WHERE word = %s;", [word])
            found = {row.commit_hash for row in rows}
            matches = found if matches is None else matches & found
        print("\n{:,} commits found.".format(len(matches)))
        for sha in sorted(matches)[:10]:
            row = cass_get_commit(session, sha)
            if row:
                print("  {}  {:<30} {}".format(sha[:10], row.repo_name[:30], one_line(row.message)))
    elif choice in ("2", "3"):
        table, key = ("author_commits", "author_name") if choice == "2" else ("repo_commits", "repo_name")
        n = ask_number("How many to show")
        rows = session.execute("SELECT {}, commit_count FROM {};".format(key, table))
        ranking = [(getattr(row, key), row.commit_count) for row in rows if row.commit_count > 0]
        print_ranking(sorted(ranking, key=lambda pair: pair[1], reverse=True)[:n])
    elif choice == "4":
        repo = ask_repo_name()
        if not repo:
            return
        # repo_name is the partition key of commits_by_repo: all of a repository's
        # commits are stored together, so this needs no ALLOW FILTERING.
        n = ask_number("How many to show")
        rows = list(session.execute("SELECT commit_hash, subject FROM commits_by_repo WHERE repo_name = %s LIMIT %s;",
                                    [repo, n]))
        print("\nCommits in {} (showing up to {}):".format(repo, n))
        for row in rows:
            print("  {}  {}".format(row.commit_hash[:10], one_line(row.subject, 70)))
        if not rows:
            print("  No commits found for this repository.")


# --
# Cassandra menu
# --
def cass_menu(session):
    actions = {"1": cass_load_dataset, "2": cass_create_commit, "3": cass_read_commit,
               "4": cass_update_commit, "5": cass_delete_commit,
               "6": cass_language_leaderboard, "7": cass_repo_popularity,
               "8": cass_commit_search}
    while True:
        try:
            stored = cass_count(session, "stats", "name", "commits")
        except CASSANDRA_ERRORS:
            stored = 0
        print("\n ★ Cassandra({:,} commits stored)★".format(stored))
        print("1. Load dataset into Cassandra")
        print("2. Create a commit")
        print("3. Read a commit")
        print("4. Update a commit")
        print("5. Delete a commit")
        print("6. Language leaderboard")
        print("7. Repository popularity & licenses")
        print("8. Commit search & top contributors")
        print("0. Back to main menu")
        choice = clean_input("Choose an option: ", 2)
        if choice == "0":
            session.cluster.shutdown()   # close the connection, as in the securing guide
            return
        if choice in actions:
            try:
                actions[choice](session)
            except CASSANDRA_ERRORS as error:
                print("Cassandra error!! {}".format(error))
        else:
            print("Invalid option.")

# --
# ★★★ WEEK 4 - NEO4J SECTION ★★★
# --
# Neo4j stores the data as a graph: nodes (things) connected by
# relationships (how they are connected). The graph model is:
#
#   (:Author {name})-[:AUTHORED]->(:Commit {hash, subject, message})
#   (:Commit)-[:COMMITTED_TO]->(:Repository {name, watch_count})
#   (:Author)-[:CONTRIBUTED_TO {commits}]->(:Repository)
#   (:Repository)-[:WRITTEN_IN {bytes}]->(:Language {name})
#   (:Repository)-[:LICENSED_UNDER]->(:License {name})
#
# CONTRIBUTED_TO is a shortcut that sums up how many commits an author made
# to a repository. It lets the collaboration features jump straight from
# author to repository instead of walking through thousands of commits.
#
# Only repositories that appear in the commit or license files are added,
# with their watch counts, licenses and languages, so the graph stays small
# enough to load in a few minutes.
#
# Queries that change data run in write transactions (session.execute_write)
# and lookups in read transactions (session.execute_read), as in the securing
# guided practice. Unlike the guided practices, which add values into the
# query text with +, every value here is passed as a $parameter, so names
# containing quotes work and typed input can never change a query.

NEO4J_CONSTRAINTS = [("Commit", "hash"), ("Author", "name"), ("Repository", "name"),
                     ("Language", "name"), ("License", "name")]


# --
# Neo4j helper functions
# --
def neo_connect():
    """Connect to the local Neo4j database, check the login and set up constraints."""
    if neo4j is None:
        print("The neo4j package is not installed. Run: pip install neo4j")
        return None
    # The password is read from .env, or typed in hidden (never written in the code)
    password = NEO4J_PASSWORD or getpass("Neo4j password for user '{}': ".format(NEO4J_USER))
    AUTH = (NEO4J_USER, password)
    try:
        username = os.getlogin()          # name of the user logged into the computer
    except OSError:
        username = "user"
    print(f"Hello {username}, connecting to Neo4j...")
    try:
        driver = GraphDatabase.driver(NEO4J_URI, auth=AUTH)
        driver.verify_connectivity()      # fails here if Neo4j is not running or the login is wrong
        neo_create_schema(driver)
    except NEO4J_ERRORS + (ValueError,) as error:
        print("\nERROR: Could not connect to Neo4j ({}).".format(type(error).__name__))
        print("Check that your instance is started in Neo4j Desktop (or sudo systemctl start neo4j)")
        print("and that the username and password are correct.")
        return None
    print("Connection success!!")
    return driver


def run_query(tx, query, params):
    """Run one Cypher query inside a transaction and return its rows as a list."""
    return list(tx.run(query, params))


def neo_read(driver, query, **params):
    """Run a query that only reads data, in a read transaction (session.execute_read)."""
    with driver.session() as session:
        return session.execute_read(run_query, query, params)


def neo_write(driver, query, **params):
    """Run a query that changes data, in a write transaction (session.execute_write),
    as in the securing guided practice. Neo4j retries it if the database is briefly busy."""
    with driver.session() as session:
        return session.execute_write(run_query, query, params)


def neo_create_schema(driver):
    """Create a uniqueness constraint (which also adds an index) for each node type."""
    for label, prop in NEO4J_CONSTRAINTS:
        name = "{}_{}".format(label.lower(), prop)
        try:
            # Neo4j 4.4 and newer
            neo_write(driver, "CREATE CONSTRAINT {} IF NOT EXISTS FOR (n:{}) REQUIRE n.{} IS UNIQUE"
                    .format(name, label, prop))
        except neo4j.exceptions.CypherSyntaxError:
            # Older Neo4j versions use different wording
            neo_write(driver, "CREATE CONSTRAINT {} IF NOT EXISTS ON (n:{}) ASSERT n.{} IS UNIQUE"
                    .format(name, label, prop))


def neo_write_batches(driver, query, rows, batch_size=5000):
    """Send rows to an UNWIND query in batches (much faster than one query per row)."""
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) == batch_size:
            neo_write(driver, query, rows=batch)
            batch = []
    if batch:
        neo_write(driver, query, rows=batch)


def neo_commit_count(driver):
    """Return the number of Commit nodes."""
    return neo_read(driver, "MATCH (c:Commit) RETURN count(c) AS total")[0]["total"]


def neo_get_commit(driver, sha):
    """Return a commit's properties with its author and repository, or None."""
    rows = neo_read(driver, """
        MATCH (c:Commit {hash: $hash})
        OPTIONAL MATCH (a:Author)-[:AUTHORED]->(c)
        OPTIONAL MATCH (c)-[:COMMITTED_TO]->(r:Repository)
        RETURN properties(c) AS commit, a.name AS author, r.name AS repo
    """, hash=sha)
    return rows[0] if rows else None


def neo_ask_for_commit(driver, action):
    """Show sample hashes, ask for one, and return (hash, commit record)."""
    print("Sample commit hashes:")
    for row in neo_read(driver, "MATCH (c:Commit) RETURN c.hash AS hash LIMIT 3"):
        print("  " + row["hash"])
    sha = ask_commit_hash(action)
    if not sha:
        return None, None
    record = neo_get_commit(driver, sha)
    if not record:
        print("No commit found with hash {}.".format(sha))
    return sha, record


def neo_change_contribution(driver, author, repo, amount):
    """Add amount (1 or -1) to an author's CONTRIBUTED_TO count for a repository."""
    if amount > 0:
        neo_write(driver, """
            MATCH (a:Author {name: $author}), (r:Repository {name: $repo})
            MERGE (a)-[k:CONTRIBUTED_TO]->(r)
            ON CREATE SET k.commits = $amount
            ON MATCH SET k.commits = k.commits + $amount
        """, author=author, repo=repo, amount=amount)
    else:
        # Lower the count, and remove the relationship when it reaches 0
        neo_write(driver, """
            MATCH (:Author {name: $author})-[k:CONTRIBUTED_TO]->(:Repository {name: $repo})
            SET k.commits = k.commits + $amount
            WITH k WHERE k.commits <= 0
            DELETE k
        """, author=author, repo=repo, amount=amount)


def neo_remove_if_unused(driver, author=None, repo=None):
    """Delete an Author or Repository node that no longer has any relationships."""
    if author:
        neo_write(driver, "MATCH (a:Author {name: $name}) WHERE NOT (a)--() DELETE a", name=author)
    if repo:
        neo_write(driver, "MATCH (r:Repository {name: $name}) WHERE NOT (r)--() DELETE r", name=repo)


def neo_ask_author(driver, prompt="Author name: "):
    """Show the most active authors as examples, then ask for an author that exists."""
    rows = neo_read(driver, """
        MATCH (a:Author)-[k:CONTRIBUTED_TO]->()
        RETURN a.name AS name, sum(k.commits) AS commits
        ORDER BY commits DESC LIMIT 3
    """)
    if rows:
        print("Example authors: {}".format(", ".join(row["name"] for row in rows)))
    name = clean_input(prompt, 100)
    if not name or not neo_read(driver, "MATCH (a:Author {name: $name}) RETURN a.name AS name", name=name):
        print("Author '{}' was not found (names are case-sensitive).".format(name))
        return None
    return name


def neo_ask_language(driver):
    """Ask for a language name and return it as stored in the graph (any capitalization)."""
    language = clean_input("Language (e.g. Python, JavaScript, C): ", 40)
    rows = neo_read(driver, "MATCH (l:Language) WHERE toLower(l.name) = toLower($language) "
                           "RETURN l.name AS name", language=language)
    if not language or not rows:
        print("Language '{}' was not found.".format(language))
        return None
    return rows[0]["name"]


# --
# ***NEO4J CREATE SECTION***
# --
def neo_load_dataset(driver):
    """Import the dataset into Neo4j as nodes and relationships."""
    if neo_read(driver, "MATCH (n) RETURN count(n) AS total")[0]["total"] > 0:
        if not ask_yes_no("Neo4j already has data. Clear it and reload?"):
            return
        print("Removing existing nodes...")
        # Delete in groups of 10,000 so one transaction does not use too much memory
        while neo_write(driver, "MATCH (n) WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS deleted")[0]["deleted"]:
            pass

    print("Importing data from {} ...".format(DATA_PATH))

    # Commits -> Author, Commit and Repository nodes with AUTHORED and COMMITTED_TO.
    # The number of commits per (author, repository) is counted in Python for CONTRIBUTED_TO.
    commit_rows, contributions = [], {}
    for commit in unique_commits():
        author, repo = author_of(commit), repo_of(commit)
        commit_rows.append({"hash": commit["commit"], "author": author, "repo": repo,
                            "subject": one_line(commit.get("subject") or commit.get("message"), 200),
                            "message": commit.get("message")})
        contributions[(author, repo)] = contributions.get((author, repo), 0) + 1
    neo_write_batches(driver, """
        UNWIND $rows AS row
        MERGE (a:Author {name: row.author})
        MERGE (r:Repository {name: row.repo})
        CREATE (c:Commit {hash: row.hash, subject: row.subject, message: row.message})
        CREATE (a)-[:AUTHORED]->(c)
        CREATE (c)-[:COMMITTED_TO]->(r)
    """, commit_rows)
    print("  Linking authors to repositories...")
    neo_write_batches(driver, """
        UNWIND $rows AS row
        MATCH (a:Author {name: row.author}), (r:Repository {name: row.repo})
        CREATE (a)-[:CONTRIBUTED_TO {commits: row.commits}]->(r)
    """, ({"author": author, "repo": repo, "commits": total}
          for (author, repo), total in contributions.items()))

    # Licenses -> License nodes and LICENSED_UNDER relationships
    license_rows = [{"repo": row["repo_name"], "license": row["license"]}
                    for row in read_file("Licenses.json")]
    neo_write_batches(driver, """
        UNWIND $rows AS row
        MERGE (r:Repository {name: row.repo})
        MERGE (l:License {name: row.license})
        MERGE (r)-[:LICENSED_UNDER]->(l)
    """, license_rows)

    # Only repositories already in the graph get watch counts and languages
    keep_repos = {repo for _, repo in contributions} | {row["repo"] for row in license_rows}

    # Watcher counts -> watch_count property on Repository nodes
    neo_write_batches(driver, """
        UNWIND $rows AS row
        MATCH (r:Repository {name: row.repo})
        SET r.watch_count = row.watchers
    """, ({"repo": row["repo_name"], "watchers": int(row["watch_count"])}
          for row in read_file("Sample_Repos.json") if row["repo_name"] in keep_repos))

    # Languages -> Language nodes and WRITTEN_IN relationships (with bytes of code)
    print("  (Languages.json is large - this takes a few minutes)")
    neo_write_batches(driver, """
        UNWIND $rows AS row
        MATCH (r:Repository {name: row.repo})
        UNWIND row.languages AS lang
        MERGE (l:Language {name: lang.name})
        MERGE (r)-[w:WRITTEN_IN]->(l)
        SET w.bytes = lang.bytes
    """, ({"repo": row["repo_name"],
           "languages": [{"name": lang["name"], "bytes": int(lang["bytes"])} for lang in row["language"]]}
          for row in read_file("Languages.json") if row.get("language") and row["repo_name"] in keep_repos))

    print("\nData imported successfully!! Nodes in the graph:")
    for row in neo_read(driver, "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS total ORDER BY label"):
        print("  {:<12} {:>10,}".format(row["label"], row["total"]))


def neo_create_commit(driver):
    """Create a Commit node and connect it to its Author and Repository."""
    print("\n~ Create a Commit ~")
    fields = ask_new_commit()
    if not fields:
        return
    repo, author, message = fields
    sha = new_commit_hash(repo, author, message)
    # MERGE reuses an existing Author/Repository node or creates a new one
    neo_write(driver, """
        MERGE (a:Author {name: $author})
        MERGE (r:Repository {name: $repo})
        CREATE (c:Commit {hash: $hash, subject: $message, message: $message})
        CREATE (a)-[:AUTHORED]->(c)
        CREATE (c)-[:COMMITTED_TO]->(r)
    """, author=author, repo=repo, hash=sha, message=message)
    neo_change_contribution(driver, author, repo, 1)
    print("New Commit node created with hash: {}".format(sha))


# --
# ***NEO4J READ SECTION***
# --
def neo_read_commit(driver):
    """Look up a Commit node and the nodes it is connected to."""
    print("\n~ Read a Commit ~")
    sha, record = neo_ask_for_commit(driver, "read")
    if record:
        print_commit_summary(record["repo"], record["author"], record["commit"].get("message"))
        print("  Graph:      ({})-[:AUTHORED]->(Commit)-[:COMMITTED_TO]->({})".format(
            record["author"], record["repo"]))
        if ask_yes_no("\nShow all node properties?"):
            for key, value in record["commit"].items():
                print("  {:<8} {}".format(key + ":", value))


# --
# ***NEO4J UPDATE SECTION***
# --
def neo_update_commit(driver):
    """Change a commit's message, or move it to a different author or repository."""
    print("\n~ Update a Commit ~")
    sha, record = neo_ask_for_commit(driver, "update")
    if not record:
        return
    change = ask_update()
    if not change:
        return
    choice, value = change
    old_author, old_repo = record["author"], record["repo"]

    if choice == "1":
        # A property change: SET the new values on the Commit node
        neo_write(driver, "MATCH (c:Commit {hash: $hash}) SET c.message = $value, c.subject = $value",
                hash=sha, value=value)
    elif choice == "2":
        # A relationship change: delete the old AUTHORED link and connect the new author
        neo_change_contribution(driver, old_author, old_repo, -1)
        neo_write(driver, """
            MATCH (:Author)-[rel:AUTHORED]->(c:Commit {hash: $hash})
            DELETE rel
            WITH DISTINCT c
            MERGE (a:Author {name: $value})
            CREATE (a)-[:AUTHORED]->(c)
        """, hash=sha, value=value)
        neo_change_contribution(driver, value, old_repo, 1)
        neo_remove_if_unused(driver, author=old_author)
    else:
        # Move the commit to another repository the same way
        neo_change_contribution(driver, old_author, old_repo, -1)
        neo_write(driver, """
            MATCH (c:Commit {hash: $hash})-[rel:COMMITTED_TO]->(:Repository)
            DELETE rel
            WITH DISTINCT c
            MERGE (r:Repository {name: $value})
            CREATE (c)-[:COMMITTED_TO]->(r)
        """, hash=sha, value=value)
        neo_change_contribution(driver, old_author, value, 1)
        neo_remove_if_unused(driver, repo=old_repo)

    updated = neo_get_commit(driver, sha)
    print("Commit has been updated to: ")
    print("  ({})-[:AUTHORED]->(Commit: {})-[:COMMITTED_TO]->({})".format(
        updated["author"], one_line(updated["commit"].get("subject"), 40), updated["repo"]))


# --
# ***NEO4J DELETE SECTION***
# --
def neo_delete_commit(driver):
    """Delete a Commit node together with its relationships (DETACH DELETE)."""
    print("\n~ Delete a Commit ~")
    sha, record = neo_ask_for_commit(driver, "delete")
    if not record or not ask_yes_no("Are you sure?"):
        return

    print("Number of Commit nodes before: {:,}".format(neo_commit_count(driver)))
    neo_change_contribution(driver, record["author"], record["repo"], -1)
    neo_write(driver, "MATCH (c:Commit {hash: $hash}) DETACH DELETE c", hash=sha)
    neo_remove_if_unused(driver, author=record["author"], repo=record["repo"])
    print("Number of Commit nodes after:  {:,}".format(neo_commit_count(driver)))
    print("Commit deleted.")


# --
# ***NEO4J KEY FEATURES***
# --
def neo_collaboration(driver):
    """Feature 1: collaboration patterns between authors."""
    print("\n~ Collaboration Patterns ~")
    print("1. Find an author's collaborators\n2. Most collaborative authors")
    print("3. Connection path between two authors\n4. Most active authors")
    choice = ask_choice("Choose: ", ("1", "2", "3", "4"))

    if choice == "1":
        author = neo_ask_author(driver)
        if not author:
            return
        # Authors who contributed to at least one of the same repositories
        rows = neo_read(driver, """
            MATCH (a:Author {name: $author})-[:CONTRIBUTED_TO]->(r:Repository)<-[:CONTRIBUTED_TO]-(other:Author)
            RETURN other.name AS name, count(r) AS shared, collect(r.name)[..3] AS repos
            ORDER BY shared DESC, name LIMIT $n
        """, author=author, n=ask_number("How many to show"))
        print("\nCollaborators of {}:".format(author))
        for rank, row in enumerate(rows, start=1):
            print("{:<4} {:<30} {:>3} shared repo(s): {}".format(rank, row["name"][:30], row["shared"],
                                                                 ", ".join(row["repos"])))
        if not rows:
            print("  No collaborators found - nobody else committed to this author's repositories.")
    elif choice == "2":
        # Authors connected to the most other authors through shared repositories
        rows = neo_read(driver, """
            MATCH (a:Author)-[:CONTRIBUTED_TO]->(:Repository)<-[:CONTRIBUTED_TO]-(b:Author)
            RETURN a.name AS name, count(DISTINCT b) AS collaborators
            ORDER BY collaborators DESC, name LIMIT $n
        """, n=ask_number("How many to show"))
        print_ranking([(row["name"], row["collaborators"]) for row in rows])
    elif choice == "3":
        first = neo_ask_author(driver, "First author: ")
        second = neo_ask_author(driver, "Second author: ") if first else None
        if not second:
            return
        if first == second:
            print("Choose two different authors.")
            return
        # shortestPath finds the fewest author-repository hops between the two authors
        rows = neo_read(driver, """
            MATCH (a:Author {name: $first}), (b:Author {name: $second})
            MATCH p = shortestPath((a)-[:CONTRIBUTED_TO*..10]-(b))
            RETURN [node IN nodes(p) | node.name] AS names
        """, first=first, second=second)
        if rows:
            print("\nConnection ({} hops):".format(len(rows[0]["names"]) - 1))
            print("  " + " -> ".join(rows[0]["names"]))
        else:
            print("\nThese authors are not connected through shared repositories.")
    elif choice == "4":
        rows = neo_read(driver, """
            MATCH (a:Author)-[k:CONTRIBUTED_TO]->()
            RETURN a.name AS name, sum(k.commits) AS commits
            ORDER BY commits DESC, name LIMIT $n
        """, n=ask_number("How many to show"))
        print_ranking([(row["name"], row["commits"]) for row in rows])


def neo_similar_repos(driver):
    """Feature 2: repositories that are similar through shared contributors or languages."""
    print("\n~ Similar Repositories ~")
    print("1. Similar by shared contributors\n2. Similar by shared languages\n3. Look up a repository")
    choice = ask_choice("Choose: ", ("1", "2", "3"))
    if not choice:
        return
    repo = ask_repo_name("Repository name, e.g. apple/swift: ")
    if not repo:
        return
    if not neo_read(driver, "MATCH (r:Repository {name: $repo}) RETURN r.name AS name", repo=repo):
        print("Repository '{}' is not in the graph.".format(repo))
        return

    if choice == "1":
        # Repositories reached in two hops: repo <- author -> other repo
        rows = neo_read(driver, """
            MATCH (r:Repository {name: $repo})<-[:CONTRIBUTED_TO]-(a:Author)-[:CONTRIBUTED_TO]->(other:Repository)
            RETURN other.name AS name, count(DISTINCT a) AS shared, collect(DISTINCT a.name)[..3] AS authors
            ORDER BY shared DESC, name LIMIT $n
        """, repo=repo, n=ask_number("How many to show"))
        print("\nRepositories sharing contributors with {}:".format(repo))
        for rank, row in enumerate(rows, start=1):
            print("{:<4} {:<40} {:>3} shared: {}".format(rank, row["name"][:40], row["shared"],
                                                         ", ".join(row["authors"])))
        if not rows:
            print("  None found - this repository's authors have not committed anywhere else.")
    elif choice == "2":
        # Repositories reached in two hops: repo -> language <- other repo
        rows = neo_read(driver, """
            MATCH (r:Repository {name: $repo})-[:WRITTEN_IN]->(l:Language)<-[:WRITTEN_IN]-(other:Repository)
            RETURN other.name AS name, count(l) AS shared, collect(l.name) AS languages,
                   coalesce(other.watch_count, 0) AS watchers
            ORDER BY shared DESC, watchers DESC LIMIT $n
        """, repo=repo, n=ask_number("How many to show"))
        print("\nRepositories using the same languages as {} (most-watched first):".format(repo))
        for rank, row in enumerate(rows, start=1):
            print("{:<4} {:<40} {:>2} shared: {}".format(rank, row["name"][:40], row["shared"],
                                                         ", ".join(row["languages"])))
        if not rows:
            print("  None found - no languages are listed for this repository.")
    elif choice == "3":
        row = neo_read(driver, """
            MATCH (r:Repository {name: $repo})
            OPTIONAL MATCH (r)-[:LICENSED_UNDER]->(l:License)
            OPTIONAL MATCH (r)-[:WRITTEN_IN]->(lang:Language)
            WITH r, collect(DISTINCT l.name) AS licenses, collect(DISTINCT lang.name) AS languages
            OPTIONAL MATCH (a:Author)-[k:CONTRIBUTED_TO]->(r)
            RETURN r.watch_count AS watchers, licenses, languages,
                   count(a) AS contributors, sum(k.commits) AS commits
        """, repo=repo)[0]
        print("\n  Repository:   {}".format(repo))
        print("  Watchers:     {}".format("{:,}".format(row["watchers"]) if row["watchers"] is not None else "not listed"))
        print("  License:      {}".format(", ".join(row["licenses"]) or "not listed"))
        print("  Languages:    {}".format(", ".join(row["languages"]) or "not listed"))
        print("  Contributors: {}".format(row["contributors"]))
        print("  Commits in dataset: {}".format(row["commits"]))


def neo_language_network(driver):
    """Feature 3: how languages and repositories connect, with a graph to view in Neo4j Browser."""
    print("\n~ Language Network ~")
    print("1. Languages most often used together\n2. Repositories that use a language")
    print("3. A language's connections (with a Neo4j Browser visualization)")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        # Two languages are connected when the same repository is written in both
        rows = neo_read(driver, """
            MATCH (l1:Language)<-[:WRITTEN_IN]-(r:Repository)-[:WRITTEN_IN]->(l2:Language)
            WHERE l1.name < l2.name
            RETURN l1.name + " + " + l2.name AS pair, count(r) AS repos
            ORDER BY repos DESC, pair LIMIT $n
        """, n=ask_number("How many pairs to show"))
        print_ranking([(row["pair"], row["repos"]) for row in rows])
    elif choice == "2":
        language = neo_ask_language(driver)
        if not language:
            return
        rows = neo_read(driver, """
            MATCH (l:Language {name: $language})<-[:WRITTEN_IN]-(r:Repository)
            RETURN r.name AS name, coalesce(r.watch_count, 0) AS watchers
            ORDER BY watchers DESC, name LIMIT $n
        """, language=language, n=ask_number("How many to show"))
        print("\nMost-watched repositories written in {}:".format(language))
        print_ranking([(row["name"], row["watchers"]) for row in rows])
    elif choice == "3":
        language = neo_ask_language(driver)
        if not language:
            return
        total = neo_read(driver, "MATCH (:Language {name: $language})<-[:WRITTEN_IN]-(r) RETURN count(r) AS total",
                        language=language)[0]["total"]
        rows = neo_read(driver, """
            MATCH (l:Language {name: $language})<-[:WRITTEN_IN]-(r:Repository)-[:WRITTEN_IN]->(other:Language)
            RETURN other.name AS name, count(r) AS repos
            ORDER BY repos DESC, name LIMIT 10
        """, language=language)
        # Text version of the network: the languages most often used with this one
        print("\n{} is used in {:,} repositories. It is most often used with:".format(language, total))
        for row in rows:
            bar = "#" * max(1, int(row["repos"] / rows[0]["repos"] * 30))
            print("  {:<20} {:>7,}  {}".format(row["name"][:20], row["repos"], bar))
        # Cypher to paste into Neo4j Browser (http://localhost:7474) to see the graph.
        # json.dumps() puts the name in quotes and escapes any special characters.
        print("\nTo see this network as a graph, paste this into Neo4j Browser (http://localhost:7474):")
        print("  MATCH p = (l:Language {{name: {}}})<-[:WRITTEN_IN]-(:Repository)-[:WRITTEN_IN]->(:Language)"
              .format(json.dumps(language)))
        print("  RETURN p LIMIT 100")


# --
# Neo4j menu
# --
def neo_menu(driver):
    actions = {"1": neo_load_dataset, "2": neo_create_commit, "3": neo_read_commit,
               "4": neo_update_commit, "5": neo_delete_commit,
               "6": neo_collaboration, "7": neo_similar_repos, "8": neo_language_network}
    while True:
        try:
            stored = neo_commit_count(driver)
        except NEO4J_ERRORS:
            stored = 0
        print("\n ★ Neo4j({:,} commits stored)★".format(stored))
        print("1. Load dataset into Neo4j")
        print("2. Create a commit")
        print("3. Read a commit")
        print("4. Update a commit")
        print("5. Delete a commit")
        print("6. Collaboration patterns")
        print("7. Similar repositories")
        print("8. Language network")
        print("0. Back to main menu")
        choice = clean_input("Choose an option: ", 2)
        if choice == "0":
            driver.close()   # close the connection to the database
            print("Connection to Neo4j closed.")
            return
        if choice in actions:
            try:
                actions[choice](driver)
            except NEO4J_ERRORS as error:
                print("Neo4j error!! {}".format(error))
        else:
            print("Invalid option.")

# --
# ★★★ WEEK 5 - SQLITE SECTION ★★★
# --

SQLITE_TABLES = [
    """CREATE TABLE IF NOT EXISTS Repositories (
           RepoName TEXT PRIMARY KEY,
           WatchCount INTEGER CHECK (WatchCount >= 0),
           License TEXT
       );""",
    """CREATE TABLE IF NOT EXISTS Authors (
           AuthorName TEXT PRIMARY KEY,
           Email TEXT
       );""",
    """CREATE TABLE IF NOT EXISTS Commits (
           CommitHash TEXT PRIMARY KEY CHECK (length(CommitHash) = 40),
           RepoName TEXT NOT NULL,
           AuthorName TEXT NOT NULL,
           Subject TEXT,
           Message TEXT,
           FOREIGN KEY(RepoName) REFERENCES Repositories(RepoName),
           FOREIGN KEY(AuthorName) REFERENCES Authors(AuthorName)
       );""",
    """CREATE TABLE IF NOT EXISTS Languages (
           RepoName TEXT NOT NULL,
           LanguageName TEXT NOT NULL,
           Bytes INTEGER CHECK (Bytes >= 0),
           PRIMARY KEY (RepoName, LanguageName),
           FOREIGN KEY(RepoName) REFERENCES Repositories(RepoName)
       );""",
    """CREATE TABLE IF NOT EXISTS Files (
           RepoName TEXT NOT NULL,
           Ref TEXT NOT NULL,
           Path TEXT NOT NULL,
           FileID TEXT,
           PRIMARY KEY (RepoName, Ref, Path),
           FOREIGN KEY(RepoName) REFERENCES Repositories(RepoName)
       );""",
    # Indexes make the JOIN and GROUP BY queries on these columns fast
    "CREATE INDEX IF NOT EXISTS idxCommitsRepo ON Commits(RepoName);",
    "CREATE INDEX IF NOT EXISTS idxCommitsAuthor ON Commits(AuthorName);",
    "CREATE INDEX IF NOT EXISTS idxLanguagesName ON Languages(LanguageName);",
    # Trigger: after a commit is deleted or moved to another author, remove the
    # old author if they have no commits left (keeps the Authors table clean)
    """CREATE TRIGGER IF NOT EXISTS removeUnusedAuthors
       AFTER DELETE ON Commits
       FOR EACH ROW
       BEGIN
           DELETE FROM Authors WHERE AuthorName = OLD.AuthorName
           AND NOT EXISTS (SELECT 1 FROM Commits WHERE AuthorName = OLD.AuthorName);
       END;""",
    """CREATE TRIGGER IF NOT EXISTS removeUnusedAuthorsOnUpdate
       AFTER UPDATE OF AuthorName ON Commits
       FOR EACH ROW
       BEGIN
           DELETE FROM Authors WHERE AuthorName = OLD.AuthorName
           AND NOT EXISTS (SELECT 1 FROM Commits WHERE AuthorName = OLD.AuthorName);
       END;""",
    # View: one summary row per repository, built by joining the other tables
    """CREATE VIEW IF NOT EXISTS RepoSummary AS
       SELECT R.RepoName, R.WatchCount, R.License,
              (SELECT COUNT(*) FROM Commits C WHERE C.RepoName = R.RepoName) AS CommitCount,
              (SELECT COUNT(DISTINCT C.AuthorName) FROM Commits C WHERE C.RepoName = R.RepoName) AS CommitterCount,
              (SELECT COUNT(*) FROM Languages L WHERE L.RepoName = R.RepoName) AS LanguageCount,
              (SELECT COUNT(*) FROM Files F WHERE F.RepoName = R.RepoName) AS FileCount
       FROM Repositories R;""",
]


# --
# SQLite helper functions
# --
def fileExtension(path):
    """Stored SQL function: return a file's extension, e.g. 'src/app.py' -> '.py'."""
    name = os.path.basename(path or "")
    if "." not in name.strip("."):
        return "(no extension)"
    return "." + name.rsplit(".", 1)[1].lower()


def sqlite_connect():
    """Connect to (or create) the SQLite database file and set up its tables."""
    print("Connecting to local SQLite database...")
    try:
        # timeout: wait up to 10 seconds if another connection is writing
        db = sqlite3.connect(SQLITE_DB, timeout=10)
        db.execute("PRAGMA foreign_keys = ON;")     # enforce FOREIGN KEY rules
        db.execute("PRAGMA journal_mode = WAL;")    # readers and a writer can work at the same time
        db.create_function("fileExtension", 1, fileExtension)   # stored SQL function
        sqlite_create_tables(db)
    except sqlite3.Error as error:
        print("\nERROR: Could not open the SQLite database ({}).".format(error))
        return None
    print("Connected to {}!!".format(SQLITE_DB))
    return db


def sqlite_create_tables(db):
    """Create the tables, indexes, triggers and view if they do not exist yet."""
    for statement in SQLITE_TABLES:
        db.execute(statement)
    db.commit()


def sqlite_delete_tables(db):
    """Remove the view and all tables (children first because of the foreign keys)."""
    print("\nRemoving the Tables from the database...")
    db.execute("DROP VIEW IF EXISTS RepoSummary;")
    for table in ("Files", "Languages", "Commits", "Authors", "Repositories"):
        db.execute("DROP TABLE IF EXISTS {};".format(table))
    db.commit()
    print("Complete!")


def sqlite_commit_count(db):
    """Return the number of rows in the Commits table."""
    return db.execute("SELECT COUNT(*) FROM Commits;").fetchone()[0]


def sqlite_get_commit(db, sha):
    """Return one commit joined with its repository details, or None."""
    query = '''
        SELECT C.CommitHash, C.RepoName, C.AuthorName, A.Email, C.Subject, C.Message,
               R.WatchCount, R.License
        FROM Commits C
        INNER JOIN Authors A ON C.AuthorName = A.AuthorName
        INNER JOIN Repositories R ON C.RepoName = R.RepoName
        WHERE C.CommitHash = ?;
    '''
    return db.execute(query, (sha,)).fetchone()


def sqlite_ask_for_commit(db, action):
    """Show sample hashes, ask for one, and return (hash, commit row)."""
    print("Sample commit hashes:")
    for row in db.execute("SELECT CommitHash FROM Commits ORDER BY RANDOM() LIMIT 3;"):
        print("  " + row[0])
    sha = ask_commit_hash(action)
    if not sha:
        return None, None
    row = sqlite_get_commit(db, sha)
    if not row:
        print("No commit found with hash {}.".format(sha))
    return sha, row


def sqlite_add_parents(db, repo, author):
    """Make sure the Repositories and Authors rows a commit points to exist."""
    db.execute("INSERT OR IGNORE INTO Repositories (RepoName) VALUES (?);", (repo,))
    db.execute("INSERT OR IGNORE INTO Authors (AuthorName) VALUES (?);", (author,))


# --
# ***SQLITE CREATE SECTION***
# --
def sqlite_load_dataset(db):
    """Import the dataset into the SQLite tables inside one transaction."""
    if sqlite_commit_count(db) > 0:
        if not ask_yes_no("SQLite already has data. Clear it and reload?"):
            return
    # If tables currently exist, remove them (as in the securing guided practice)
    sqlite_delete_tables(db)
    sqlite_create_tables(db)

    print("Importing data from {} ...".format(DATA_PATH))

    # Commits -> Commits rows, plus the authors and repositories they use
    commitList, authorEmails = [], {}
    for commit in unique_commits():
        repo, author = repo_of(commit), author_of(commit)
        authorEmails.setdefault(author, (commit.get("author") or {}).get("email"))
        commitList.append((commit["commit"], repo, author,
                           one_line(commit.get("subject") or commit.get("message"), 200),
                           commit.get("message")))

    # Licenses -> one license per repository
    licenses = {row["repo_name"]: row["license"] for row in read_file("Licenses.json")}

    # Files.json and Sample_Files.json -> the files stored in each repository
    fileList = [(row["repo_name"], row.get("ref") or "", row["path"], row.get("id"))
                for name in ("Files.json", "Sample_Files.json")
                for row in read_file(name) if row.get("repo_name") and row.get("path")]

    # Only repositories that appear in the commit, license or file data are kept,
    # with their watch counts and languages, so the database stays a manageable size
    keepRepos = {c[1] for c in commitList} | set(licenses) | {f[0] for f in fileList}
    watchers = {row["repo_name"]: int(row["watch_count"]) for row in read_file("Sample_Repos.json")
                if row["repo_name"] in keepRepos}
    print("  (Languages.json is large - this takes a minute)")
    languageList = [(row["repo_name"], lang["name"], int(lang["bytes"]))
                    for row in read_file("Languages.json")
                    if row["repo_name"] in keepRepos
                    for lang in row.get("language") or []]

    # Insert everything in one transaction: either all of it is saved, or none of it
    print("  Inserting rows into the tables...")
    try:
        db.executemany("INSERT INTO Repositories (RepoName, WatchCount, License) VALUES (?, ?, ?);",
                       [(repo, watchers.get(repo), licenses.get(repo)) for repo in keepRepos])
        db.executemany("INSERT INTO Authors (AuthorName, Email) VALUES (?, ?);", authorEmails.items())
        db.executemany("""INSERT INTO Commits (CommitHash, RepoName, AuthorName, Subject, Message)
                          VALUES (?, ?, ?, ?, ?);""", commitList)
        db.executemany("INSERT OR REPLACE INTO Languages (RepoName, LanguageName, Bytes) VALUES (?, ?, ?);",
                       languageList)
        db.executemany("INSERT OR IGNORE INTO Files (RepoName, Ref, Path, FileID) VALUES (?, ?, ?, ?);",
                       fileList)
        db.commit()
    except sqlite3.Error as error:
        db.rollback()     # undo the partly finished load
        print("Load failed and was rolled back: {}".format(error))
        return

    print("\nDatabase created and data loaded!!")
    for table in ("Repositories", "Authors", "Commits", "Languages", "Files"):
        print("  {:<13} {:>10,} rows".format(table, db.execute("SELECT COUNT(*) FROM {};".format(table)).fetchone()[0]))


def sqlite_create_commit(db):
    """Insert a new commit row (and its author and repository if they are new)."""
    print("\n~ Create a Commit ~")
    fields = ask_new_commit()
    if not fields:
        return
    repo, author, message = fields
    sha = new_commit_hash(repo, author, message)
    sqlite_add_parents(db, repo, author)
    query = '''
        INSERT INTO Commits (CommitHash, RepoName, AuthorName, Subject, Message)
        VALUES (?, ?, ?, ?, ?);
    '''
    db.execute(query, (sha, repo, author, message, message))
    db.commit()
    print("New row inserted with hash: {}".format(sha))


# --
# ***SQLITE READ SECTION***
# --
def sqlite_read_commit(db):
    """Look up a commit and show it joined with its repository's details."""
    print("\n~ Read a Commit ~")
    sha, row = sqlite_ask_for_commit(db, "read")
    if row:
        print_commit_summary(row[1], row[2], row[5])
        print("  Repository watchers: {}   License: {}".format(
            "{:,}".format(row[6]) if row[6] is not None else "not listed", row[7] or "not listed"))
        if ask_yes_no("\nShow full row?"):
            columns = ("CommitHash", "RepoName", "AuthorName", "Email", "Subject", "Message",
                       "WatchCount", "License")
            for column, value in zip(columns, row):
                print("  {:<11} {}".format(column + ":", value))


# --
# ***SQLITE UPDATE SECTION***
# --
def sqlite_update_commit(db):
    """Change the message, author or repository of a commit with UPDATE."""
    print("\n~ Update a Commit ~")
    sha, row = sqlite_ask_for_commit(db, "update")
    if not row:
        return
    change = ask_update()
    if not change:
        return
    choice, value = change

    if choice == "1":
        db.execute("UPDATE Commits SET Subject = ?, Message = ? WHERE CommitHash = ?;", (value, value, sha))
    elif choice == "2":
        sqlite_add_parents(db, row[1], value)      # the new author must exist (foreign key)
        db.execute("UPDATE Commits SET AuthorName = ? WHERE CommitHash = ?;", (value, sha))
    else:
        sqlite_add_parents(db, value, row[2])      # the new repository must exist (foreign key)
        db.execute("UPDATE Commits SET RepoName = ? WHERE CommitHash = ?;", (value, sha))
    db.commit()

    updated = sqlite_get_commit(db, sha)
    print("Row has been updated to: ")
    print("  RepoName={}, AuthorName={}, Subject={}".format(updated[1], updated[2], one_line(updated[4])))


# --
# ***SQLITE DELETE SECTION***
# --
def sqlite_delete_commit(db):
    """Delete a commit row (the trigger removes its author if they have no commits left)."""
    print("\n~ Delete a Commit ~")
    sha, row = sqlite_ask_for_commit(db, "delete")
    if not row or not ask_yes_no("Are you sure?"):
        return

    print("Previous Commit Count: {:,}".format(sqlite_commit_count(db)))
    db.execute("DELETE FROM Commits WHERE CommitHash = ?;", (sha,))
    db.commit()
    print("Current Commit Count:  {:,}".format(sqlite_commit_count(db)))
    print("Commit deleted.")


# --
# ***SQLITE KEY FEATURES***
# --
def sqlite_repo_files(db):
    """Feature 1: files in the most popular repositories, file types, repository lookup."""
    print("\n~ Repository Files & Popularity ~")
    print("1. Number of files in the most-watched repositories\n2. Repositories with the most files")
    print("3. Most common file types\n4. Look up a repository")
    choice = ask_choice("Choose: ", ("1", "2", "3", "4"))

    if choice == "1":
        # INNER JOIN keeps only watched repositories that have files in the dataset
        query = '''
            SELECT R.RepoName, R.WatchCount, COUNT(F.Path) AS FileCount
            FROM Repositories R
            INNER JOIN Files F ON F.RepoName = R.RepoName
            WHERE R.WatchCount IS NOT NULL
            GROUP BY R.RepoName
            ORDER BY R.WatchCount DESC
            LIMIT ?;
        '''
        rows = db.execute(query, (ask_number("How many to show"),)).fetchall()
        print("{:<4} {:<45} {:>10} {:>8}".format("#", "Repository", "Watchers", "Files"))
        for rank, (repo, watchCount, fileCount) in enumerate(rows, start=1):
            print("{:<4} {:<45} {:>10,} {:>8,}".format(rank, repo[:45], watchCount, fileCount))
        if not rows:
            print("No data yet!! Load the dataset first (option 1).")
    elif choice == "2":
        query = "SELECT RepoName, COUNT(*) FROM Files GROUP BY RepoName ORDER BY COUNT(*) DESC, RepoName LIMIT ?;"
        print_ranking(db.execute(query, (ask_number("How many to show"),)).fetchall())
    elif choice == "3":
        # fileExtension() is the stored SQL function registered when connecting
        query = '''
            SELECT fileExtension(Path) AS Extension, COUNT(*) AS FileCount
            FROM Files GROUP BY Extension ORDER BY FileCount DESC LIMIT ?;
        '''
        print_ranking(db.execute(query, (ask_number("How many to show", 15),)).fetchall())
    elif choice == "4":
        repo = ask_repo_name("Repository name, e.g. apple/swift: ")
        if not repo:
            return
        row = db.execute("SELECT * FROM RepoSummary WHERE RepoName = ?;", (repo,)).fetchone()
        if not row:
            print("Repository '{}' is not in the database.".format(repo))
            return
        languages = db.execute("SELECT GROUP_CONCAT(LanguageName, ', ') FROM Languages WHERE RepoName = ?;",
                               (repo,)).fetchone()[0]
        print("\n  Repository:  {}".format(row[0]))
        print("  Watchers:    {}".format("{:,}".format(row[1]) if row[1] is not None else "not listed"))
        print("  License:     {}".format(row[2] or "not listed"))
        print("  Commits:     {}  (by {} committer(s))".format(row[3], row[4]))
        print("  Languages:   {}".format(languages or "not listed"))
        print("  Files:       {}".format(row[6]))


def sqlite_languages(db):
    """Feature 2: unique languages per repository and language rankings."""
    print("\n~ Repository Languages ~")
    print("1. Repositories with the most unique languages\n2. Language leaderboard")
    print("3. How many repositories use at least N languages")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    if choice == "1":
        query = '''
            SELECT RepoName, COUNT(DISTINCT LanguageName) AS LanguageCount
            FROM Languages GROUP BY RepoName
            ORDER BY LanguageCount DESC, RepoName LIMIT ?;
        '''
        rows = db.execute(query, (ask_number("How many to show"),)).fetchall()
        print_ranking(rows)
        if rows:
            top = db.execute("SELECT GROUP_CONCAT(LanguageName, ', ') FROM Languages WHERE RepoName = ?;",
                             (rows[0][0],)).fetchone()[0]
            print("\n{} uses: {}".format(rows[0][0], top))
    elif choice == "2":
        print("1. By number of repositories\n2. By total size of code (bytes)")
        order = "SUM(Bytes)" if ask_choice("Choose: ", ("1", "2")) == "2" else "COUNT(*)"
        # order is one of two fixed strings chosen above, never typed text
        query = "SELECT LanguageName, {} FROM Languages GROUP BY LanguageName ORDER BY {} DESC LIMIT ?;".format(order, order)
        print_ranking(db.execute(query, (ask_number("How many languages to show", 15),)).fetchall())
    elif choice == "3":
        n = ask_number("Minimum number of languages", 5, maximum=50)
        # HAVING filters the groups after they are counted
        query = '''
            SELECT RepoName FROM Languages GROUP BY RepoName
            HAVING COUNT(DISTINCT LanguageName) >= ?;
        '''
        rows = db.execute(query, (n,)).fetchall()
        total = db.execute("SELECT COUNT(DISTINCT RepoName) FROM Languages;").fetchone()[0] or 1
        print("\n{:,} of {:,} repositories ({:.1f}%) use {} or more languages.".format(
            len(rows), total, len(rows) / total * 100, n))
        for (repo,) in rows[:5]:
            print("  e.g. {}".format(repo))


def sqlite_committers(db):
    """Feature 3: committers per repository, with a text bar chart."""
    print("\n~ Committers per Repository ~")
    print("1. Average committers per repository (with chart)\n2. Repositories with the most committers")
    print("3. Most active authors")
    choice = ask_choice("Choose: ", ("1", "2", "3"))

    # Number of different authors who committed to each repository
    committers = "SELECT RepoName, COUNT(DISTINCT AuthorName) AS Committers FROM Commits GROUP BY RepoName"
    if choice == "1":
        stats = db.execute("SELECT AVG(Committers), MAX(Committers), COUNT(*) FROM ({});".format(committers)).fetchone()
        if not stats[2]:
            print("No data yet!! Load the dataset first (option 1).")
            return
        print("\nAverage committers per repository: {:.2f}  (max {}, across {:,} repositories)".format(*stats))
        # Group repositories by how many committers they have: 1, 2, ... 9, 10+
        query = '''
            SELECT CASE WHEN Committers >= 10 THEN '10+' ELSE CAST(Committers AS TEXT) END AS Bucket,
                   COUNT(*) AS Repos, MIN(Committers) AS SortKey
            FROM ({}) GROUP BY Bucket ORDER BY SortKey;
        '''.format(committers)
        rows = db.execute(query).fetchall()
        biggest = max(repos for _, repos, _ in rows)
        print("\nRepositories by number of committers:")
        for bucket, repos, _ in rows:
            bar = "#" * max(1, int(repos / biggest * 40))
            print("  {:>3} committer(s)  {:>8,}  {}".format(bucket, repos, bar))
    elif choice == "2":
        query = committers + " ORDER BY Committers DESC, RepoName LIMIT ?;"
        print_ranking(db.execute(query, (ask_number("How many to show"),)).fetchall())
    elif choice == "3":
        query = '''
            SELECT AuthorName, COUNT(*) AS CommitCount FROM Commits
            GROUP BY AuthorName ORDER BY CommitCount DESC, AuthorName LIMIT ?;
        '''
        print_ranking(db.execute(query, (ask_number("How many to show"),)).fetchall())


# --
# SQLite menu
# --
def sqlite_menu(db):
    actions = {"1": sqlite_load_dataset, "2": sqlite_create_commit, "3": sqlite_read_commit,
               "4": sqlite_update_commit, "5": sqlite_delete_commit,
               "6": sqlite_repo_files, "7": sqlite_languages, "8": sqlite_committers}
    while True:
        print("\n ★ SQLite({:,} commits stored)★".format(sqlite_commit_count(db)))
        print("1. Load dataset into SQLite")
        print("2. Create a commit")
        print("3. Read a commit")
        print("4. Update a commit")
        print("5. Delete a commit")
        print("6. Repository files & popularity")
        print("7. Repository languages")
        print("8. Committers per repository")
        print("0. Back to main menu")
        choice = clean_input("Choose an option: ", 2)
        if choice == "0":
            db.close()   # close connection to database
            print("Connection to SQLite closed.")
            return
        if choice in actions:
            try:
                actions[choice](db)
            except sqlite3.Error as error:
                db.rollback()   # undo any half-finished change
                print("SQLite error!! {}".format(error))
        else:
            print("Invalid option.")

# --
# Main menu
# --
def main():
    while True:
        print("\n ★ ★ ★ GitHub Archive Explorer★ ★ ★")
        print("1. Redis")
        print("2. MongoDB")
        print("3. Cassandra")
        print("4. Neo4j")
        print("5. SQLite")
        print("0. Exit")
        choice = clean_input("Choose an option: ", 2)
        if choice == "1":
            r = connect()
            if r:
                redis_menu(r)
        elif choice == "2":
            db = mongo_connect()
            if db is not None:
                mongo_menu(db)
        elif choice == "3":
            session = cass_connect()
            if session is not None:
                cass_menu(session)
        elif choice == "4":
            driver = neo_connect()
            if driver is not None:
                neo_menu(driver)
        elif choice == "5":
            db = sqlite_connect()
            if db is not None:
                sqlite_menu(db)
        elif choice == "0":
            print("\nProgram has ended!!")
            break
        else:
            print("Invalid option.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n\nProgram has ended!!")
