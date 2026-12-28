import asyncio
import os
import traceback
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from src.utils.database.base import Tables
from src.utils.database.client import get_database

from ..agent.base import Agent
from ..location.base import Location
from ..utils.models import ModelCallLimitReached
from .context import WorldContext, WorldData

# An agent that fails this many turns in a row stops the world, so that a bad key
# or an outage doesn't go on spending money
MAX_FAILURES_IN_A_ROW = 3


class World(BaseModel):
    id: UUID
    name: str
    locations: list[Location]
    agents: list[Agent]
    context: WorldContext

    model_config = ConfigDict(arbitrary_types_allowed=True)

    def __init__(
        self,
        name: str,
        context: WorldContext,
        locations: list[Location],
        agents: list[Agent],
        id: Optional[UUID] = None,
    ):
        if id is None:
            id = uuid4()

        super().__init__(
            id=id,
            name=name,
            locations=locations,
            agents=agents,
            context=context,
        )

    @classmethod
    async def from_id(cls, id: UUID):
        database = await get_database()
        data = await database.get_by_id(Tables.Worlds, str(id))

        # get all locations
        locations = await database.get_by_field(Tables.Locations, "world_id", str(id))

        # get all agents
        agents = await database.get_by_field(Tables.Agents, "world_id", str(id))

        context = await WorldContext.from_data(
            agents=agents, locations=locations, world=WorldData(**data[0])
        )

        locations = [Location(**location) for location in locations]
        agents = [
            await Agent.from_db_dict(agent_dict, locations, context=context)
            for agent_dict in agents
        ]

        return cls(locations=locations, agents=agents, context=context, **data[0])

    @classmethod
    async def from_name(cls, name: str):
        worlds = await (await get_database()).get_by_field(Tables.Worlds, "name", name)

        if not worlds:
            raise ValueError(f"World with name {name} not found")

        return await World.from_id(worlds[0]["id"])

    async def run_agent_loop(self, agent: Agent):
        failures = 0
        while True:
            try:
                await agent.run_for_one_step()
                failures = 0
            except ModelCallLimitReached:
                raise
            except Exception:
                failures += 1
                print(f"{agent.full_name}'s turn failed:\n{traceback.format_exc()}")
                if failures >= MAX_FAILURES_IN_A_ROW:
                    raise

    async def run(self):
        # Delete previous agents
        agents_folder = os.path.join(os.getcwd(), "agents")
        if not os.path.exists(agents_folder):
            os.mkdir(agents_folder)
        for agent in os.listdir(agents_folder):
            os.remove(os.path.join(agents_folder, agent))

        try:
            async with asyncio.TaskGroup() as group:
                for agent in self.agents:
                    group.create_task(self.run_agent_loop(agent))
        except* ModelCallLimitReached as limit:
            print(limit.exceptions[0])
