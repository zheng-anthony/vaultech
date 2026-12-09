import os

from pymongo import ASCENDING, DESCENDING, MongoClient

MONGODB_URI = os.getenv("MONGODB_URI")
MONGODB_DB = os.getenv("MONGODB_DB", "vaultech")

# Created once per Lambda instance and reused across requests. MongoClient keeps
# its own connection pool, so it should not be opened and closed per call.
_client = None
_indexes_ready = False


def get_client():
    global _client
    if _client is None:
        _client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    return _client


def get_db():
    return get_client()[MONGODB_DB]


def get_files_collection():
    """Return the `files` collection, creating its indexes once per Lambda instance."""
    global _indexes_ready
    files = get_db()["files"]
    if not _indexes_ready:
        # List one user's files, newest first. Also serves queries on userId alone.
        files.create_index([("userId", ASCENDING), ("createdAt", DESCENDING)], name="user_created")
        # Lets the SQS worker find a record by S3 key, and forbids duplicate keys.
        files.create_index("key", unique=True, name="key_unique")
        _indexes_ready = True
    return files
