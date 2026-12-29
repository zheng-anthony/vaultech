from pymongo import ASCENDING, DESCENDING, MongoClient

from config import get_settings

# Created once per process and reused across requests. MongoClient keeps its own
# connection pool, so it should not be opened and closed per call.
_client = None
_indexes_ready = False
_text_indexes_ready = False
_users_indexes_ready = False


def get_client():
    global _client
    if _client is None:
        _client = MongoClient(get_settings().mongodb_uri, serverSelectionTimeoutMS=5000)
    return _client


def get_db():
    return get_client()[get_settings().mongodb_db]


def get_files_collection():
    """Return the `files` collection, creating its indexes once per process."""
    global _indexes_ready
    files = get_db()["files"]
    if not _indexes_ready:
        # List one user's files, newest first. Also serves queries on userId alone.
        files.create_index([("userId", ASCENDING), ("createdAt", DESCENDING)], name="user_created")
        # Look up a record by its storage key, and forbid duplicate keys.
        files.create_index("key", unique=True, name="key_unique")
        _indexes_ready = True
    return files


def get_file_text_collection():
    global _text_indexes_ready
    file_text = get_db()["file_text"]
    if not _text_indexes_ready:
        file_text.create_index("key", unique=True, name="key_unique")
        file_text.create_index([("userId", ASCENDING), ("text", "text")], name="text_search")
        _text_indexes_ready = True
    return file_text


def get_users_collection():
    global _users_indexes_ready
    users = get_db()["users"]
    if not _users_indexes_ready:
        users.create_index("googleSub", unique=True, name="google_sub_unique")
        _users_indexes_ready = True
    return users
