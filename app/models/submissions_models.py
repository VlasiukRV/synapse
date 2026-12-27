import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, JSON, String, Text, func
from sqlalchemy.orm import relationship

from app.database import Base
from app.models.sites_models import Site  # noqa: F401, the relationships refer to it


class Submission(Base):
    """Form data received from a site."""
    __tablename__ = "submissions"
    __table_args__ = (Index("ix_submissions_site_created", "site_id", "created_at"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.id"), nullable=False)
    form_name = Column(String, nullable=True)  # unknown for submissions imported from JSON files
    data = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, server_default=func.now())

    site = relationship("Site")
    action_runs = relationship("ActionRun", back_populates="submission", order_by="ActionRun.started_at")


class ActionRun(Base):
    """The outcome of one flow step."""
    __tablename__ = "action_runs"
    __table_args__ = (
        CheckConstraint("status IN ('success', 'failed')", name="ck_action_runs_status"),
        Index("ix_action_runs_status_started", "status", "started_at"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    # Empty when the flow has no db_save step or the step failed.
    submission_id = Column(String, ForeignKey("submissions.id"), nullable=True, index=True)
    site_id = Column(String, ForeignKey("sites.id"), nullable=False, index=True)
    form_name = Column(String, nullable=False)
    action = Column(String, nullable=False)
    status = Column(String, nullable=False)
    error = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=False)

    site = relationship("Site")
    submission = relationship("Submission", back_populates="action_runs")
