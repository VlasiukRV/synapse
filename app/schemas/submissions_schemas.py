from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class ActionRunResponse(BaseModel):
    id: str
    submission_id: Optional[str]
    client_id: str
    form_name: str
    action: str
    status: str
    error: Optional[str]
    started_at: datetime
    finished_at: datetime

    class Config:
        from_attributes = True


class SubmissionResponse(BaseModel):
    id: str
    client_id: str
    form_name: Optional[str]
    data: Dict[str, Any]
    created_at: datetime
    action_runs: List[ActionRunResponse]

    class Config:
        from_attributes = True
