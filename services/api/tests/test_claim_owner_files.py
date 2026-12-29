import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from claim_owner_files import claim_owner_files


def fake_db(users):
    collections = {"users": Mock(), "files": Mock(), "file_text": Mock()}
    collections["users"].find.return_value = users
    collections["files"].update_many.return_value.modified_count = 3
    collections["file_text"].update_many.return_value.modified_count = 2
    collections["files"].count_documents.return_value = 3
    collections["file_text"].count_documents.return_value = 2
    db = MagicMock()
    db.__getitem__.side_effect = collections.__getitem__
    return db, collections


class ClaimOwnerFilesTests(unittest.TestCase):
    def test_reassigns_files_and_extracted_text_to_the_account(self):
        db, collections = fake_db([{"_id": "user-1"}])
        self.assertEqual(claim_owner_files(db, "me@example.test"), {"files": 3, "file_text": 2})
        for name in ("files", "file_text"):
            collections[name].update_many.assert_called_once_with({"userId": "owner"}, {"$set": {"userId": "user-1"}})

    def test_dry_run_counts_without_changing_anything(self):
        db, collections = fake_db([{"_id": "user-1"}])
        self.assertEqual(claim_owner_files(db, "me@example.test", dry_run=True), {"files": 3, "file_text": 2})
        collections["files"].update_many.assert_not_called()
        collections["file_text"].update_many.assert_not_called()

    def test_requires_exactly_one_matching_account(self):
        for users in ([], [{"_id": "a"}, {"_id": "b"}]):
            with self.subTest(matches=len(users)):
                db, collections = fake_db(users)
                with self.assertRaises(ValueError):
                    claim_owner_files(db, "me@example.test")
                collections["files"].update_many.assert_not_called()


if __name__ == "__main__":
    unittest.main()
