from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.sites_models import Build, Site
from app.services.build_queue import BuildQueue
from app.services.release_service import ReleaseService

router = APIRouter()

COMMIT_PATTERN = "^[0-9a-f]{7,40}$"


def get_site_by_slug(slug: str, db: Session = Depends(get_db)) -> Site:
    site = db.query(Site).filter(Site.slug == slug).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    return site


def get_build(
        build_id: Optional[str] = Form(None),
        site: Site = Depends(get_site_by_slug),
        db: Session = Depends(get_db)
) -> Optional[Build]:
    """The queued build a result belongs to; none when the owner published the site by hand."""
    if not build_id:
        return None
    build = db.query(Build).filter(Build.id == build_id, Build.site_id == site.id).first()
    if not build:
        raise HTTPException(status_code=404, detail="Build not found")
    return build


@router.post("/builds/claim")
def claim_build(db: Session = Depends(get_db)):
    """Give the builder its next build, or 204 when the queue is empty."""
    build = BuildQueue(db).claim()
    if not build:
        return Response(status_code=204)
    return {"build_id": build.id, "site": build.site.slug}


@router.post("/sites/{slug}/releases")
def publish_release(
        archive: UploadFile = File(...),
        commit: Optional[str] = Form(None, pattern=COMMIT_PATTERN),
        log: str = Form(""),
        build: Optional[Build] = Depends(get_build),
        site: Site = Depends(get_site_by_slug),
        db: Session = Depends(get_db)
):
    return ReleaseService(db).publish(site, archive.file, commit, log, build)


@router.post("/sites/{slug}/failures")
def report_failure(
        commit: Optional[str] = Form(None, pattern=COMMIT_PATTERN),
        log: str = Form(""),
        build: Optional[Build] = Depends(get_build),
        site: Site = Depends(get_site_by_slug),
        db: Session = Depends(get_db)
):
    return ReleaseService(db).report_failure(site, commit, log, build)
