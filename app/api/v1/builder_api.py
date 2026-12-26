from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.sites_models import Site
from app.services.release_service import ReleaseService

router = APIRouter()

COMMIT_PATTERN = "^[0-9a-f]{7,40}$"


def get_site_by_slug(slug: str, db: Session = Depends(get_db)) -> Site:
    site = db.query(Site).filter(Site.slug == slug).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    return site


@router.post("/sites/{slug}/releases")
def publish_release(
        archive: UploadFile = File(...),
        commit: Optional[str] = Form(None, pattern=COMMIT_PATTERN),
        log: str = Form(""),
        site: Site = Depends(get_site_by_slug),
        db: Session = Depends(get_db)
):
    return ReleaseService(db).publish(site, archive.file, commit, log)


@router.post("/sites/{slug}/failures")
def report_failure(
        commit: Optional[str] = Form(None, pattern=COMMIT_PATTERN),
        log: str = Form(""),
        site: Site = Depends(get_site_by_slug),
        db: Session = Depends(get_db)
):
    return ReleaseService(db).report_failure(site, commit, log)
