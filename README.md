# SDC435L-Group2
This is a repository for SDC435L Group 2's GitHub Archive Explorer application.

# GitHub Archive Explorer
A menu-driven Python command-line application that loads the course **GitHubArchive-Dataset** (GitHub repository data: commits, programming languages, licenses, and watcher counts) and stores, queries, and analyzes it using a different database each week:

| Week | Database  | Type                  | Status       |
|------|-----------|-----------------------|--------------|
| 1    | Redis     | In-memory key-value   | Complete     |
| 2    | MongoDB   | Document              | Complete     |
| 3    | Cassandra | Wide-column           | Complete     |
| 4    | Neo4j     | Graph                 | Complete     |
| 5    | SQLite    | Relational            | Complete     |

## Team Members
- Francis Hampton
- Emily Gillespie
- Daniel Dobyns
- Joshua Taylor

## Prerequisites
- **Python 3.10+**
- **Git**
- **Redis Server 7.x** (Week 1)
- **MongoDB Community Server 6.x or newer** (Week 2)
- **Apache Cassandra 4.x or newer** (Week 3)
- **Neo4j 5.x** (Week 4; Neo4j 4.4 also works)
- **SQLite** (Week 5): built into Python, nothing to install. The database is the file `GitHubArchive.db`, created next to `main.py` the first time you choose SQLite.

You only need the database servers you want to use. Each database has its own menu, and a menu that cannot connect simply shows an error message.

## Setup
### 1. Clone the repository
```bash
git clone https://github.com/ffrenchonionsoupp/SDC435L-Group2.git
cd SDC435L-Group2
```
### 2. Install dependencies
```bash
pip install -r requirements.txt
```
This installs `redis`, `pymongo`, `cassandra-driver`, `neo4j`, and the optional `python-dotenv`. Each package is optional: if one will not install, only that database's menu is unavailable and the app tells you which package is missing.

### 3. Start the database servers
#### Redis (Linux)
```bash
sudo apt install redis-server
sudo service redis-server start
redis-cli ping
# Expected output: PONG
```
#### MongoDB
Windows (Command Prompt **as administrator**):
```cmd
net start MongoDB
```
Linux:
```bash
sudo systemctl start mongod
```
MongoDB runs at `mongodb://localhost:27017/` by default.

#### Cassandra (Linux / course Ubuntu VM)
```bash
sudo systemctl start cassandra
nodetool status
# Look for "UN" (Up / Normal) next to 127.0.0.1
```
Cassandra can take a minute to start. If `nodetool status` shows an error, wait and try again. 

#### Neo4j
Windows (course VCASTLE machine), following the graph database guided practices:
1. Open **Neo4j Desktop** (choose *Register later* or *Later* if a pop-up appears).
2. Click **Create instance**, name it (for example `GitHub Archive`), set a password (the guided practices use `password1`), and click **Create**.
3. Click the **Start** button for the instance.

Linux:
```bash
sudo systemctl start neo4j
sudo systemctl status neo4j
```

Neo4j runs at `neo4j://localhost:7687`. The user is `neo4j`. The app asks for the instance password when you choose Neo4j (the typing is hidden), or you can put it in `.env` as `NEO4J_PASSWORD`.

### 4. Add the dataset
The dataset is **not** included in the repository because it is too large for GitHub.

1. Download `GitHubArchive-Dataset.zip` from the course page or https://ecpi.instructure.com/courses/168279/files/42293011?verifier=j69DUlactxQ5XhqHNnAgvTdNuGMOSme9cpDj3ODC&wrap=1
2. Create a `data` folder in the project root and put the zip inside it, **without unzipping it**:
   ```
   SDC435L-Group2/data/GitHubArchive-Dataset.zip
   ```

The application reads the files straight from the zip.

### 5. Configure environment variables (optional)
Only needed if your settings or dataset location are different. Create a file named `.env` in the project root:
```env
REDIS_HOST=localhost
REDIS_PORT=6379
MONGO_URI=mongodb://localhost:27017/
CASS_HOST=127.0.0.1
CASS_PORT=9042
NEO4J_URI=neo4j://localhost:7687
NEO4J_USER=neo4j
SQLITE_DB=GitHubArchive.db
DATA_PATH=data/GitHubArchive-Dataset.zip
```
- `DATA_PATH` can also point to the zip somewhere else (for example `~/Downloads/GitHubArchive-Dataset.zip`), or to a folder of the extracted `.json` files.
- `MONGO_URI` must end at `27017/`, with nothing after the slash.

**Database logins (optional).** If your MongoDB or Cassandra server requires a username and password (see the "Securing a MongoDB/Cassandra Database" guided practices), add them to `.env`:
```env
MONGO_USER=newAdminUser
MONGO_PASSWORD=yourPassword
CASS_USER=cassUser
CASS_PASSWORD=yourPassword
NEO4J_PASSWORD=password1
```
Passwords are read from `.env` and never written in the code. `.env` is listed in `.gitignore`, so it is never committed.

### Dataset files
| File | Records | Contents | Used for |
|---|---|---|---|
| `Commits.json`, `Sample_Commits.json` | 25,000 each | Commit hash, author, committer, message, parent commits, repository name | CRUD, Feature 3 |
| `Languages.json` | ~3.3 million | Each repository's languages and bytes of code | Feature 1 |
| `Sample_Repos.json` | 400,000 | Repository name and watch count | Feature 2 |
| `Licenses.json` | 25,000 | Repository name and license | Feature 2 |
| `Files.json`, `Sample_Files.json` | 25,000 each | File paths in each repository | SQLite Feature 1 |
| `Contents.json`, `Sample_Contents.json` | 25,000 each | File contents | Not used |

---

## Running the Application
From the project root:
```bash
python3 main.py      # Linux / macOS
python main.py       # Windows
```
### Main menu
```
 ★ ★ ★ GitHub Archive Explorer★ ★ ★
1. Redis
2. MongoDB
3. Cassandra
4. Neo4j
5. SQLite 
0. Exit
```
### Database menus
Redis, MongoDB, and Cassandra have the same options, so their results can be compared side by side. Neo4j and SQLite use the same options 1–5 (load and CRUD), and their options 6–8 are features suited to each database (see Weeks 4 and 5 below):
```
 ★ Cassandra(0 commits stored)★
1. Load dataset into Cassandra
2. Create a commit
3. Read a commit
4. Update a commit
5. Delete a commit
6. Language leaderboard
7. Repository popularity & licenses
8. Commit search & top contributors
0. Back to main menu
```
**Run option 1 first** in each menu to load the dataset before using options 2–8. Loading takes a minute or two in Redis and several minutes in MongoDB, Cassandra, and Neo4j (about a minute in SQLite) because `Languages.json` is large.

### Things to try
- **Options 3–5:** copy one of the sample commit hashes that are shown.
- **Option 7 → 2:** look up `FreeCodeCamp/FreeCodeCamp` or `apple/swift`.
- **Option 7 → 3 (Cassandra):** license distribution with a text bar chart.
- **Option 8 → 1:** search commit messages for `memory leak`.
- **Option 8 → 4 (Cassandra):** list the commits of `apple/swift`.
- **Neo4j option 6 → 3:** find the connection path between two of the example authors shown.
- **Neo4j option 7 → 1:** repositories that share contributors with `apple/swift`.
- **Neo4j option 8 → 3:** enter `Python`, then paste the printed query into Neo4j Browser to see the graph.
- **SQLite option 6 → 4:** look up `apple/swift` (uses the `RepoSummary` view).
- **SQLite option 8 → 1:** average committers per repository with a text bar chart.

### Input checks
All typed input is cleaned before it is used: extra spaces and control characters are removed and the length is limited. Commit hashes must be 40 characters of `0-9` and `a-f`, repository names must look like `owner/repo`, and menu choices and numbers are validated. Values are always passed to the databases as parameters (never pasted into query text), so typed input cannot change a query.

---

## Week 1 Features (Redis)

| Feature | Description | Redis structures | Dataset files |
|---|---|---|---|
| **Data loader** | Reads each file line by line and sends data to Redis in batches with pipelines. Skips commits that appear in both commit files. Asks before clearing and reloading. | Pipelines | Commits, Sample_Commits, Sample_Repos, Licenses, Languages |
| **CRUD** | Create, read, update, and delete commits by commit hash. New commits get a Git-style SHA-1 hash. Updates and deletes also update the rankings and search index. | Strings `commit:<hash>`, Set `commits` | Commits, Sample_Commits |
| **1. Language leaderboard** | Ranks languages by number of repositories or by total bytes of code. | Sorted Sets `lang_repos`, `lang_bytes` (`ZREVRANGE`) | Languages |
| **2. Repository popularity & licenses** | Most-watched repositories, license breakdown, and a lookup showing one repository's watchers, rank, license, languages, and commit count. | Sorted Sets `repo_watchers`, `license_counts` (`ZSCORE`, `ZREVRANK`); Hashes `repo_licenses`, `repo_languages` | Sample_Repos, Licenses, Languages |
| **3. Commit search & top contributors** | Keyword search on commit messages (finds commits containing every keyword), most active authors, and repositories with the most commits. | Sets `word:<word>` (`SINTER`); Sorted Sets `top_authors`, `repo_commits` | Commits, Sample_Commits |

## Week 2 Features (MongoDB)

Data is stored in the `GitHubArchive` database in four collections. Each JSON record becomes one document:

| Collection | Documents | Fields |
|---|---|---|
| `Commits` | One per commit | Full commit record (`author` and `committer` as embedded documents) |
| `Repos` | One per repository | `repo_name`, `watch_count` (stored as a number) |
| `Licenses` | One per repository | `repo_name`, `license` |
| `Languages` | One per repository that lists a language | `repo_name`, `language` (array of `{name, bytes}`) |

| Feature | Description | MongoDB operations | Dataset files |
|---|---|---|---|
| **Data loader** | Inserts documents in batches of 5,000 with `insert_many`, skips duplicate commits, lists the collections when done, and creates indexes on `commit`, `repo_name`, and `watch_count`. Asks before dropping and reloading. | `insert_many`, `create_index`, `drop` | Commits, Sample_Commits, Sample_Repos, Licenses, Languages |
| **CRUD** | Create, read, update, and delete commits by commit hash. Updates use `$set`, including dot notation (`author.name`) for nested fields. Delete shows the document count before and after. | `insert_one`, `find_one`, `update_one`, `delete_one`, `count_documents` | Commits, Sample_Commits |
| **1. Language leaderboard** | Aggregation pipeline that splits each repository's language array and totals repositories and bytes per language. | `aggregate` with `$unwind`, `$group`, `$sort`, `$limit` | Languages |
| **2. Repository popularity & licenses** | Most-watched repositories, a lookup that combines all four collections (watchers, rank, license, languages, commit count), and a license breakdown. | `find().sort().limit()`, `$gt` for rank, `$group` | Sample_Repos, Licenses, Languages, Commits |
| **3. Commit search & top contributors** | Case-insensitive keyword search on commit messages (every word must match), most active authors, and repositories with the most commits. | `$regex` with `$and`, `$group` | Commits, Sample_Commits |

## Week 3 Features (Cassandra)

Data is stored in the `GitHubArchive` keyspace (`SimpleStrategy`, replication factor 1). Cassandra can only find rows quickly by their **partition key**, so each table is designed around one question the app asks, and some data is copied into more than one table:

| Table | Primary key | Answers |
|---|---|---|
| `commits` | `commit_hash` | Look up one commit (CRUD) |
| `commits_by_repo` | `((repo_name), commit_hash)` | All commits for one repository |
| `commit_words` | `((word), commit_hash)` | Which commits contain a word (keyword search) |
| `repos` | `repo_name` | One repository's watchers, license, and languages |
| `repos_by_watchers` | `((bucket), watch_count, repo_name)` sorted `watch_count DESC` | Most-watched repositories, already in order |
| `language_stats` | `language` (counters `repo_count`, `code_bytes`) | Language totals |
| `license_counts` | `license` (counter `repo_count`) | License distribution |
| `author_commits`, `repo_commits` | author / repository (counter `commit_count`) | Top authors and repositories |
| `stats` | `name` (counter `total`) | Number of commits stored |

| Feature | Description | Cassandra / CQL concepts | Dataset files |
|---|---|---|---|
| **Data loader** | Creates the keyspace and tables, then writes rows with prepared statements, sending 100 requests at a time (`execute_concurrent_with_args`). Totals are counted in Python and saved once to counter tables. Reloading drops and recreates the keyspace. | Keyspace, replication, prepared statements, upserts | Commits, Sample_Commits, Sample_Repos, Licenses, Languages |
| **CRUD** | Create, read, update, and delete commits by commit hash. Every change is also made in the copied tables and counters so all tables stay in step. | `INSERT`, `SELECT ... WHERE commit_hash = %s`, `UPDATE ... SET`, `DELETE` | Commits, Sample_Commits |
| **1. Language leaderboard** | Ranks languages by number of repositories or bytes of code from the `language_stats` counter table (sorted in Python, because Cassandra cannot sort a whole table). | Counter columns | Languages |
| **2. Repository popularity & licenses** | Most-watched repositories read straight from the sorted `repos_by_watchers` partition, a repository lookup with its rank (a `COUNT(*)` range on the clustering column), and a license distribution with percentages and a text bar chart. | Clustering order, range queries, counters | Sample_Repos, Licenses, Languages |
| **3. Commit search & top contributors** | Keyword search (one partition per word, results intersected for multiple words), most active authors, repositories with the most commits (trending repositories), and a list of a repository's commits from its partition. | Partition-key lookups, counters | Commits, Sample_Commits |

---

## Week 4 Features (Neo4j)

Neo4j stores the data as a graph of **nodes** connected by **relationships**:

```
(:Author {name})-[:AUTHORED]->(:Commit {hash, subject, message})
(:Commit)-[:COMMITTED_TO]->(:Repository {name, watch_count})
(:Author)-[:CONTRIBUTED_TO {commits}]->(:Repository)
(:Repository)-[:WRITTEN_IN {bytes}]->(:Language {name})
(:Repository)-[:LICENSED_UNDER]->(:License {name})
```
`CONTRIBUTED_TO` sums up how many commits an author made to a repository, so collaboration queries can go straight from authors to repositories. Only repositories that appear in the commit or license files are added (with their watch counts, licenses, and languages), so the graph loads in a few minutes. Each node type has a uniqueness constraint, which also creates an index. Queries that change data run in write transactions (`session.execute_write`) and lookups in read transactions (`session.execute_read`), as in the securing guided practice, and every value is passed as a `$parameter` instead of being added into the query text.

| Feature | Description | Neo4j / Cypher concepts | Dataset files |
|---|---|---|---|
| **Data loader** | Creates constraints, then sends rows in batches of 5,000 to `UNWIND` queries that `MERGE` nodes and create relationships. Asks before deleting and reloading. | `UNWIND`, `MERGE`, `CREATE`, constraints | Commits, Sample_Commits, Licenses, Sample_Repos, Languages |
| **CRUD** | Create a Commit node linked to its Author and Repository; read it with its connections; update its message (`SET`) or move it to another author or repository (delete and recreate the relationship); delete it with `DETACH DELETE`. Authors or repositories left with no relationships are removed. | `CREATE`, `MATCH`, `SET`, `DETACH DELETE` | Commits, Sample_Commits |
| **1. Collaboration patterns** | An author's collaborators (authors who committed to the same repositories), the most collaborative authors, the shortest connection path between two authors, and the most active authors. | Multi-hop patterns, `shortestPath`, `collect`, `count(DISTINCT)` | Commits, Sample_Commits |
| **2. Similar repositories** | Repositories similar to a chosen one through shared contributors or shared languages, and a repository lookup (watchers, license, languages, contributors, commits). | Two-hop traversals, `OPTIONAL MATCH` | Commits, Licenses, Sample_Repos, Languages |
| **3. Language network** | Languages most often used together, the most-watched repositories using a language, and a language's connections shown as a text bar chart plus a Cypher query to view the graph in Neo4j Browser. | Co-occurrence patterns, graph visualization | Languages, Sample_Repos |

## Week 5 Features (SQLite)

Data is stored in `GitHubArchive.db` in five related tables:

| Table | Primary key | Foreign keys | Other columns |
|---|---|---|---|
| `Repositories` | `RepoName` | | `WatchCount` (must be 0 or more), `License` |
| `Authors` | `AuthorName` | | `Email` |
| `Commits` | `CommitHash` (must be 40 characters) | `RepoName` → Repositories, `AuthorName` → Authors | `Subject`, `Message` |
| `Languages` | (`RepoName`, `LanguageName`) | `RepoName` → Repositories | `Bytes` |
| `Files` | (`RepoName`, `Ref`, `Path`) | `RepoName` → Repositories | `FileID` |

Following the securing guided practice, the database also has:
- a **view**, `RepoSummary`, that joins all the tables into one summary row per repository
- a **trigger**, `removeUnusedAuthors`, that deletes an author once they have no commits left
- a **stored SQL function**, `fileExtension()`, written in Python and used inside SQL queries
- **foreign key and CHECK rules** (`PRAGMA foreign_keys = ON`), so invalid data is rejected
- **transactions**: the whole load is saved with one `db.commit()`, or undone with `db.rollback()` if anything fails
- **concurrency**: WAL mode and a 10-second timeout, so one connection can read while another writes

Only repositories that appear in the commit, license, or file data are stored (with their watch counts and languages). Every value is passed with a `?` placeholder.

| Feature | Description | SQL concepts | Dataset files |
|---|---|---|---|
| **Data loader** | Drops and recreates the tables (asking first if data exists), then inserts all rows with `executemany` inside one transaction. | `CREATE TABLE`, `executemany`, `commit` / `rollback` | Commits, Sample_Commits, Licenses, Files, Sample_Files, Sample_Repos, Languages |
| **CRUD** | Create, read, update, and delete commits by hash. Read joins the commit with its author and repository; create and update add any new author or repository first to satisfy the foreign keys; delete shows the count before and after. | `INSERT`, `SELECT ... INNER JOIN`, `UPDATE`, `DELETE`, trigger | Commits, Sample_Commits |
| **1. Repository files & popularity** | Number of files in the most-watched repositories, repositories with the most files, the most common file types, and a repository lookup. | `INNER JOIN`, `GROUP BY`, stored function, view | Files, Sample_Files, Sample_Repos, Licenses, Languages |
| **2. Repository languages** | Repositories with the most unique languages, a language leaderboard by repositories or bytes, and how many repositories use at least N languages. | `COUNT(DISTINCT)`, `GROUP_CONCAT`, `HAVING` | Languages |
| **3. Committers per repository** | The average number of committers per repository with a text bar chart of the distribution, the repositories with the most committers, and the most active authors. | Subqueries, `AVG`, `CASE` | Commits, Sample_Commits |

## Project Structure
```
.
├── main.py           # Application: menus, Redis, MongoDB, Cassandra, Neo4j, and SQLite CRUD and features
├── data/             # GitHubArchive-Dataset.zip goes here (not committed)
├── GitHubArchive.db  # SQLite database, created by the app (not committed)
├── requirements.txt
├── .env              # Optional local settings and logins (not committed)
└── README.md
```

---

## Troubleshooting
| Problem | Fix |
|---|---|
| `ERROR: Could not connect to Redis` | Start Redis (`sudo service redis-server start`) and check with `redis-cli ping`. |
| `ERROR: Could not connect to MongoDB` | Start MongoDB (`net start MongoDB` as administrator on Windows, or `sudo systemctl start mongod` on Linux). |
| `ERROR: Could not connect to Neo4j (AuthError)` | The username or password is wrong. Log in to Neo4j Browser (http://localhost:7474) to check or reset it. |
| `ERROR: Could not connect to Neo4j (ServiceUnavailable)` | Neo4j is not running. Click **Start** on your instance in Neo4j Desktop (or run `sudo systemctl start neo4j` on Linux). |
| `Author ... was not found` (Neo4j) | Author names are case-sensitive. Copy one of the example authors shown. |
| `SQLite error!! database is locked` | Another program (for example DB Browser for SQLite) has the database open for writing. Close it and try again. |
| SQLite tables look wrong after changing the code | Choose option 1 and answer `y` to drop and recreate the tables, or delete `GitHubArchive.db` and run the app again. |
| `ERROR: Could not connect to Cassandra` | Start Cassandra (`sudo systemctl start cassandra`), wait a minute, and check with `nodetool status`. |
| `The ... package is not installed` | Install the package named in the message, e.g. `pip install cassandra-driver`. If it still fails, run `python -m pip install <package>`. |
| `pymongo.errors.InvalidURI: Bad database name` | `MONGO_URI` has extra text after `27017/`. It should be exactly `mongodb://localhost:27017/`. |
| `Invalid hash` or `Invalid repository name` | Copy a full 40-character hash from the samples shown, and type repositories as `owner/repo`. |
| `Commits.json not found - skipped` | Make sure the zip is at `data/GitHubArchive-Dataset.zip`, or set `DATA_PATH` to where it is saved. |
| Keyword search finds nothing (Redis, Cassandra) | Use words with 3+ letters. Very common words (e.g. "the", "fix", "update") are not indexed. MongoDB's search has no such limit. |
| `Cassandra error!! ... timed out` | Cassandra may still be starting or is busy. Wait a moment and try again. |
| Loading is slow | `Languages.json` has about 3.3 million rows, so give it a few minutes. |
| Want a fresh start | Choose option 1 and answer `y` to clear and reload. |
