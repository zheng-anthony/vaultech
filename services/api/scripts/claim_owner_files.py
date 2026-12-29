import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

OLD_USER_ID = "owner"
COLLECTIONS = ("files", "file_text")


def claim_owner_files(db, email: str, dry_run: bool = False, old_user_id: str = OLD_USER_ID) -> dict[str, int]:
    matches = list(db["users"].find({"email": email}))
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one user with email {email}, found {len(matches)}. Sign in once first.")
    new_user_id = matches[0]["_id"]
    counts = {}
    for name in COLLECTIONS:
        collection = db[name]
        if dry_run:
            counts[name] = collection.count_documents({"userId": old_user_id})
        else:
            counts[name] = collection.update_many({"userId": old_user_id}, {"$set": {"userId": new_user_id}}).modified_count
    return counts


def main():
    parser = argparse.ArgumentParser(description="Reassign files saved under the old shared user to a signed-in account.")
    parser.add_argument("email", help="Google email of the account that should own the old files")
    parser.add_argument("--dry-run", action="store_true", help="Only count the records that would change")
    args = parser.parse_args()

    from db import get_db

    counts = claim_owner_files(get_db(), args.email, dry_run=args.dry_run)
    verb = "Would reassign" if args.dry_run else "Reassigned"
    for name, count in counts.items():
        print(f"{verb} {count} record(s) in {name}")


if __name__ == "__main__":
    main()
