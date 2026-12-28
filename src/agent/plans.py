from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID, uuid4

import pytz
from pydantic import BaseModel, Field

from ..location.base import Location
from .message import AgentMessage


class PlanStatus(Enum):
    IN_PROGRESS = "in_progress"
    TODO = "todo"
    DONE = "done"
    FAILED = "failed"


class LLMSinglePlan(BaseModel):
    index: int = Field(description="The plan number")
    description: str = Field(description="A description of the plan")
    stop_condition: str = Field(
        description="The condition that will cause this plan to be completed"
    )
    max_duration_hrs: float = Field(
        description="The maximum amount of time to spend on this activity before reassessing"
    )
    location_name: str = Field(
        description="The name of the location. Must match the location name exactly."
    )


class LLMPlanResponse(BaseModel):
    plans: list[LLMSinglePlan] = Field(description="A numbered list of plans")


class SinglePlan(BaseModel):
    id: UUID
    description: str
    location: Optional[Location]
    max_duration_hrs: float
    created_at: datetime
    agent_id: UUID
    related_message: Optional[AgentMessage] = None
    stop_condition: str
    status: PlanStatus
    scratchpad: list[dict] = []
    completed_at: Optional[datetime] = None

    def __init__(
        self,
        description: str,
        max_duration_hrs: float,
        stop_condition: str,
        agent_id: UUID,
        status: PlanStatus = PlanStatus.TODO,
        scratchpad: Optional[list[dict]] = [],
        location: Optional[Location] = None,
        created_at: datetime = None,
        completed_at: datetime = None,
        id: UUID = None,
        related_message: AgentMessage = None,
    ):
        if id is None:
            id = uuid4()

        if created_at is None:
            created_at = datetime.now(tz=pytz.utc)

        if scratchpad is None:
            scratchpad = []

        super().__init__(
            id=id,
            description=description,
            location=location,
            max_duration_hrs=max_duration_hrs,
            created_at=created_at,
            agent_id=agent_id,
            stop_condition=stop_condition,
            completed_at=completed_at,
            status=status,
            scratchpad=scratchpad,
            related_message=related_message,
        )

    def __str__(self):
        return f"[PLAN] - {self.description} at {self.location.name}"

    def _db_dict(self):
        row = {
            "id": str(self.id),
            "description": self.description,
            "location_id": str(self.location.id),
            "max_duration_hrs": self.max_duration_hrs,
            "created_at": self.created_at.isoformat(),
            "agent_id": str(self.agent_id),
            "related_event_id": (
                str(self.related_message.event_id) if self.related_message else None
            ),
            "stop_condition": self.stop_condition,
            "status": self.status.value,
            "scratchpad": self.scratchpad,
            "completed_at": (
                self.completed_at.isoformat() if self.completed_at else None
            ),
        }

        return row

    def make_plan_prompt(self):
        return f"\nDo this: {self.description}\nAt this location: {self.location.name}\nStop when this happens: {self.stop_condition}\nIf do not finish within {self.max_duration_hrs} hours, stop."
