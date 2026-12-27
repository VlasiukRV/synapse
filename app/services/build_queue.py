from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.sites_models import Build, BuildLog, Site

# Must be longer than BUILD_TIMEOUT in builder/builder.py plus the upload.
STALE_AFTER = timedelta(minutes=30)


class BuildQueue:
    """Builds requested from synapse-builder. A site has at most one queued build."""

    def __init__(self, db: Session):
        self.db = db

    def enqueue(self, site: Site) -> dict:
        self.fail_stale()
        build = Build(site_id=site.id)
        self.db.add(build)
        site.status = "queued"
        try:
            self.db.commit()
        except IntegrityError:
            # The unique index on queued builds: a build that has not started yet will do.
            self.db.rollback()
            build = self._queued(site.id)
            if not build:
                # It was claimed a moment ago, so it may miss the latest changes.
                return self.enqueue(site)
            return {"message": "Build already queued", "site_slug": site.slug, "build_id": build.id}
        return {"message": "Build queued", "site_slug": site.slug, "build_id": build.id}

    def claim(self) -> Optional[Build]:
        """Hand the oldest queued build to the builder."""
        self.fail_stale()
        while True:
            build = self.db.query(Build).filter(Build.status == "queued").order_by(Build.created_at).first()
            if not build:
                return None
            # The status condition makes sure that only one caller gets the build.
            claimed = self.db.query(Build).filter(Build.id == build.id, Build.status == "queued").update(
                {"status": "running", "started_at": datetime.utcnow()}, synchronize_session=False
            )
            if claimed:
                build.site.status = "building"
            self.db.commit()
            if claimed:
                return build

    def finish(self, site: Site, build_log: BuildLog, build: Optional[Build]) -> None:
        """Set the final state of the site and of the build, if it came from the queue. Does not commit."""
        if build:
            build.status = "success" if build_log.success else "failed"
            build.finished_at = datetime.utcnow()
            build.build_log_id = build_log.id
        if self._queued(site.id):
            site.status = "queued"
        else:
            site.status = "active" if build_log.success else "build_failed"
        if build_log.success:
            site.last_build_at = datetime.utcnow()

    def list(self, site: Site) -> List[Build]:
        self.fail_stale()
        return (
            self.db.query(Build).filter(Build.site_id == site.id).order_by(Build.created_at.desc()).limit(50).all()
        )

    def fail_stale(self) -> None:
        """Fail builds whose builder disappeared, for example because the machine was turned off."""
        stale = self.db.query(Build).filter(
            Build.status == "running", Build.started_at < datetime.utcnow() - STALE_AFTER
        ).all()
        for build in stale:
            build_log = BuildLog(
                site_id=build.site_id, success=False, log_output="BUILD FAILED: synapse-builder stopped responding"
            )
            self.db.add(build_log)
            self.db.flush()
            self.finish(build.site, build_log, build)
        if stale:
            self.db.commit()

    def _queued(self, site_id: str) -> Optional[Build]:
        return self.db.query(Build).filter(Build.site_id == site_id, Build.status == "queued").first()
