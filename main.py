"""
 Names:       Francis Hampton, Emily Gillespie, Daniel Dobyns, and Joshua Taylor
 Date:        November 29, 2026
 Assignment:  SDC435L Group Project - Week 3: Cassandra Integration
 Program:     GitHub Archive Explorer (main.py)
 Objective:   A menu-driven Python application that imports the
              GitHubArchive-Dataset into different databases, performs
              CRUD (Create, Read, Update, Delete) operations on commit
              records, and provides three analysis features:
                1. Language leaderboard
                2. Repository popularity & licenses
                3. Commit keyword search & top contributors
              Week 1 - Redis:     Strings, Sets, Sorted Sets and Hashes
              Week 2 - MongoDB:   Collections of documents, queries,
                                  indexes and aggregation pipelines
              Week 3 - Cassandra: A keyspace of query-first tables,
                                  partition and clustering keys, counter
                                  tables and parameterized CQL
"""

import hashlib
import json
import os
import re
import time
import zipfile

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
# Main menu
# --
def main():
    while True:
        print("\n ★ ★ ★ GitHub Archive Explorer★ ★ ★")
        print("1. Redis")
        print("2. MongoDB")
        print("3. Cassandra")
        print("4. Neo4j      (coming Week 4)")
        print("5. SQLite     (coming Week 5)")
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
        elif choice in ("4", "5"):
            print("This database will be added in a later week.")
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
