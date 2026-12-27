from app.database import SessionLocal
from app.models.submissions_models import Submission
from app.services.actions.base_action import BaseAction


class DbSaveAction(BaseAction):
    required = True

    async def execute(self, data: dict, params: dict) -> dict:
        with SessionLocal() as db:
            submission = Submission(client_id=params["client_id"], form_name=params["form_name"], data=data)
            db.add(submission)
            db.commit()
            return {"submission_id": submission.id}
