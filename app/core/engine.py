import logging
from datetime import datetime

from fastapi import HTTPException

from app.database import SessionLocal
from app.models.submissions_models import ActionRun
from app.services.actions.auth_actiion import AuthCheckAction
from app.services.actions.email_action import EmailAction
from app.services.actions.db_action import DbSaveAction

logger = logging.getLogger("uvicorn.error")


class FlowError(Exception):
    """The submission was neither stored nor passed on, so the visitor must be told."""


class SynapseEngine:
    def __init__(self):

        self._actions = {
            "email_send": EmailAction(),
            "db_save": DbSaveAction(),
            "auth_check": AuthCheckAction()
        }

    async def run_flow(self, flow_config: list, data: dict, context: dict):
        """Run the steps in order and return a report that is safe to show to the visitor."""
        report = []
        runs = []
        submission_id = None

        try:
            for step in flow_config:
                action_key = step['action']
                action = self._actions.get(action_key)
                started_at = datetime.utcnow()
                error = None

                try:
                    if action is None:
                        raise ValueError(f"Unknown action: {action_key}")
                    result = await action.execute(data, {**step.get('params', {}), **context})
                except HTTPException:
                    raise
                except Exception as e:
                    logger.exception(f"{action_key} failed for {context['client_id']}/{context['form_name']}")
                    error = f"{type(e).__name__}: {e}"

                if action is None or action.recorded:
                    runs.append(ActionRun(
                        client_id=context["client_id"], form_name=context["form_name"], action=action_key,
                        status="failed" if error else "success", error=error,
                        started_at=started_at, finished_at=datetime.utcnow()
                    ))

                if error:
                    report.append({"action": action_key, "status": "failed"})
                    if step.get('critical', False) or (action and action.required):
                        raise FlowError(action_key)
                    continue

                entry = {"action": action_key, "status": "success"}
                if action.public_result:
                    entry["result"] = result
                report.append(entry)
                if action_key == "db_save":
                    submission_id = result["submission_id"]

            if report and all(entry["status"] == "failed" for entry in report):
                raise FlowError("every action failed")
            return report
        finally:
            self._save_runs(runs, submission_id)

    @staticmethod
    def _save_runs(runs: list, submission_id: str | None) -> None:
        """Store the outcomes. A failure here must not turn a processed submission into an error."""
        if not runs:
            return
        try:
            with SessionLocal() as db:
                for run in runs:
                    run.submission_id = submission_id
                db.add_all(runs)
                db.commit()
        except Exception:
            logger.exception("Could not record action runs")
