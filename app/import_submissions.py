"""Import submissions from the old JSON files into the database.

Usage: python -m app.import_submissions [<old client id>=<site slug> ...]

Reads data/storage/storage_<client id>.json files and does not change them. A file belongs to the site whose
slug equals the client id. Files with another client id are skipped unless they are mapped to a site, for
example: client_tsb=tsb-enterprise
Can be repeated safely: submissions that are already in the database are skipped.
"""
import glob
import json
import os
import sys
from datetime import datetime

from app.database import Base, SessionLocal, engine
from app.models.sites_models import Site
from app.models.submissions_models import Submission


def import_file(db, path: str, site: Site) -> tuple[int, int]:
    with open(path, encoding="utf-8") as f:
        records = json.load(f)

    def key(created_at, data):
        return created_at, json.dumps(data, sort_keys=True)

    known = {key(s.created_at, s.data) for s in db.query(Submission).filter(Submission.site_id == site.id)}
    added = 0
    for record in records:
        created_at = datetime.fromisoformat(record["timestamp"])
        if key(created_at, record["payload"]) in known:
            continue
        db.add(Submission(site_id=site.id, data=record["payload"], created_at=created_at))
        added += 1
    db.commit()
    return added, len(records) - added


if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    if any("=" not in arg for arg in sys.argv[1:]):
        sys.exit(__doc__)
    mapping = dict(arg.split("=", 1) for arg in sys.argv[1:])
    failed = False
    with SessionLocal() as session:
        for file_path in sorted(glob.glob("data/storage/storage_*.json")):
            client_id = os.path.basename(file_path)[len("storage_"):-len(".json")]
            slug = mapping.get(client_id, client_id)
            target = session.query(Site).filter(Site.slug == slug).first()
            if not target:
                # A wrong slug in the mapping is a mistake; an unmapped file may be left out on purpose.
                failed = failed or client_id in mapping
                print(f"{file_path}: SKIPPED, there is no site '{slug}'. To import it, add {client_id}=<site slug>")
                continue
            try:
                imported, skipped = import_file(session, file_path, target)
                print(f"{file_path} -> {slug}: imported {imported}, already present {skipped}")
            except Exception as e:
                session.rollback()
                failed = True
                print(f"{file_path}: FAILED, nothing imported from it: {e}")
    sys.exit(1 if failed else 0)
