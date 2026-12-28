import asyncio
import os
import traceback
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, PrivateAttr

from src.utils.database.base import Tables
from src.utils.database.client import get_database

from ..agent.base import Agent
from ..event.base import Event, EventType
from ..location.base import Location
from ..trading.broker import PaperBroker, get_broker
from ..trading.research import write_lesson
from ..utils.models import ModelCallLimitReached
from .context import WorldContext, WorldData

# An agent that fails this many turns in a row stops the world, so that a bad key
# or an outage doesn't go on spending money
MAX_FAILURES_IN_A_ROW = 3

# How often to compare the open positions with their stops and targets
WATCH_SECONDS = 60


class World(BaseModel):
    id: UUID
    name: str
    locations: list[Location]
    agents: list[Agent]
    context: WorldContext

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # The closed market that the console has already been told about
    _closed_until: Optional[float] = PrivateAttr(default=None)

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

    async def wait_for_market(self):
        """Hold the agents back while they couldn't trade, so that they don't spend
        money on model calls all night"""
        broker = get_broker()
        while broker and not (market := broker.feed.status()).open:
            if self._closed_until != market.next_open:
                self._closed_until = market.next_open
                print(
                    f"{market.description}. The agents wait until then, which costs nothing. To try the desk now with made-up prices, stop it and run `poetry run world --simulated`."
                )
            await asyncio.sleep(max(1, min(60, market.next_open - broker.clock())))

    async def run_agent_loop(self, agent: Agent):
        failures = 0
        while True:
            await self.wait_for_market()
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

    async def close_finished_trades(self, broker: PaperBroker):
        """Sell what has reached its stop or target, and tell the agents"""
        for trade in await asyncio.to_thread(broker.close_finished):
            news = f"The desk's {trade['symbol']} position {trade['closed_by']} and was sold, with a result of {trade['profit']:+,.2f}."
            print(news)
            for location in self.locations:
                await self.context.add_event(
                    Event(
                        type=EventType.NON_MESSAGE,
                        description=news,
                        location_id=location.id,
                    )
                )

    async def watch_trades(self, broker: PaperBroker):
        while True:
            try:
                await self.close_finished_trades(broker)
            except Exception:
                # Giving up would leave the positions without their stops
                print(f"Checking the stops failed:\n{traceback.format_exc()}")

            for trade in broker.trades():
                if trade["lesson"] is not None:
                    continue
                try:
                    await write_lesson(broker, trade)
                except ModelCallLimitReached:
                    raise
                except Exception:
                    print(f"Writing a lesson failed:\n{traceback.format_exc()}")
                    # Trying again every minute would cost more than it is worth
                    broker.save_lesson(trade["id"], "")
            await asyncio.sleep(WATCH_SECONDS)

    async def guard_open_positions(self):
        """After the agents have stopped, go on selling at the stops and targets.
        This needs no model."""
        broker = get_broker()
        while broker and (await asyncio.to_thread(broker.portfolio))["positions"]:
            try:
                await self.close_finished_trades(broker)
            except Exception:
                print(f"Checking the stops failed:\n{traceback.format_exc()}")
            await asyncio.sleep(WATCH_SECONDS)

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
                if broker := get_broker():
                    group.create_task(self.watch_trades(broker))
        except* ModelCallLimitReached as limit:
            print(limit.exceptions[0])
