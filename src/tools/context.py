from uuid import UUID

from pydantic import BaseModel

from ..memory.base import SingleMemory
from ..world.context import WorldContext


class ToolContext(BaseModel):
    agent_id: UUID
    context: WorldContext
    memories: list[SingleMemory] = []
