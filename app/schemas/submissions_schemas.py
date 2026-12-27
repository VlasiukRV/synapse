from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, field_validator


class SiteOwned(BaseModel):
    site_id: str
    site: str

    @field_validator("site", mode="before")
    @classmethod
    def slug(cls, site):
        return getattr(site, "slug", site)


class ActionRunResponse(SiteOwned):
    id: str
    submission_id: Optional[str]
    form_name: str
    action: str
    status: str
    error: Optional[str]
    started_at: datetime
    finished_at: datetime

    class Config:
        from_attributes = True


class SubmissionResponse(SiteOwned):
    id: str
    form_name: Optional[str]
    data: Dict[str, Any]
    created_at: datetime
    action_runs: List[ActionRunResponse]

    class Config:
        from_attributes = True
