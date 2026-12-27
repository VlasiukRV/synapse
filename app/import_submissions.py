"""Import submissions from the old JSON files into the database.

Usage: python -m app.import_submissions [folder]

Reads storage_<client_id>.json files from data/storage by default and does not change them.
Can be repeated safely: submissions that are already in the database are skipped.
"""
import glob
import json
import os
import sys
from datetime import datetime

from app.database import Base, SessionLocal, engine
from app.models.submissions_models import Submission


def import_file(db, path: str) -> tuple[int, int]:
    client_id = os.path.basename(path)[len("storage_"):-len(".json")]
    with open(path, encoding="utf-8") as f:
        records = json.load(f)

    def key(created_at, data):
        return created_at, json.dumps(data, sort_keys=True)

    known = {key(s.created_at, s.data) for s in db.query(Submission).filter(Submission.client_id == client_id)}
    added = 0
    for record in records:
        created_at = datetime.fromisoformat(record["timestamp"])
        if key(created_at, record["payload"]) in known:
            continue
        db.add(Submission(client_id=client_id, data=record["payload"], created_at=created_at))
        added += 1
    db.commit()
    return added, len(records) - added


if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    folder = sys.argv[1] if len(sys.argv) > 1 else "data/storage"
    failed = False
    with SessionLocal() as session:
        for file_path in sorted(glob.glob(os.path.join(folder, "storage_*.json"))):
            try:
                imported, skipped = import_file(session, file_path)
                print(f"{file_path}: imported {imported}, already present {skipped}")
            except Exception as e:
                session.rollback()
                failed = True
                print(f"{file_path}: FAILED, nothing imported from it: {e}")
    sys.exit(1 if failed else 0)
