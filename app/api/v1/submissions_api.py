from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session, joinedload, selectinload

from app.database import get_db
from app.models.sites_models import Site
from app.models.submissions_models import ActionRun, Submission
from app.schemas.submissions_schemas import ActionRunResponse, SubmissionResponse

router = APIRouter()


@router.get("/submissions", response_model=List[SubmissionResponse])
def get_submissions(
        site: Optional[str] = Query(None, description="Site slug"),
        form_name: Optional[str] = None,
        failed: bool = Query(False, description="Only submissions with a failed action"),
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
        db: Session = Depends(get_db)
):
    query = db.query(Submission).options(
        joinedload(Submission.site), selectinload(Submission.action_runs).joinedload(ActionRun.site)
    )
    if site:
        query = query.filter(Submission.site.has(Site.slug == site))
    if form_name:
        query = query.filter(Submission.form_name == form_name)
    if failed:
        query = query.filter(Submission.action_runs.any(ActionRun.status == "failed"))
    return query.order_by(Submission.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/action-runs", response_model=List[ActionRunResponse])
def get_action_runs(
        site: Optional[str] = Query(None, description="Site slug"),
        status: Optional[Literal["success", "failed"]] = None,
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
        db: Session = Depends(get_db)
):
    """All flow steps, including those of submissions that could not be saved."""
    query = db.query(ActionRun).options(joinedload(ActionRun.site))
    if site:
        query = query.filter(ActionRun.site.has(Site.slug == site))
    if status:
        query = query.filter(ActionRun.status == status)
    return query.order_by(ActionRun.started_at.desc()).offset(offset).limit(limit).all()
