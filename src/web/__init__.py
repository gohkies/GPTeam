import asyncio
import os
import re

from quart import Quart, abort, make_response, send_file, websocket

from src.utils.database.base import Tables
from src.trading.broker import get_broker
from src.utils.database.client import get_database


def trading_state():
    """What the trading panel shows, or None if this world does not trade"""
    broker = get_broker()
    if broker is None:
        return None
    return {
        "feed": broker.feed.description,
        "market": broker.feed.status().description,
        "portfolio": broker.portfolio(),
        "proposals": broker.proposals(limit=8),
        "research": broker.research(limit=5),
        "trades": broker.trades(limit=5),
    }


def get_server():
    app = Quart(__name__)

    @app.route("/")
    async def index():
        file_path = os.path.join(os.path.dirname(__file__), "templates/logs.html")
        return await send_file(file_path)

    @app.websocket("/logs")
    async def logs_websocket():
        file_path = os.path.join(os.path.dirname(__file__), "logs/agent.txt")
        position = 0
        while True:
            await asyncio.sleep(0.25)
            with open(file_path, "r", encoding="utf-8") as log_file:
                log_file.seek(position)
                line = log_file.readline()
                if line:
                    position = log_file.tell()
                    matches = re.match(r"\[(.*?)\] \[(.*?)\] \[(.*?)\] (.*)$", line)
                    if matches:
                        agentName = matches.group(1).strip()
                        color = matches.group(2).strip().split(".")[1]
                        title = matches.group(3).strip()
                        description = matches.group(4).strip()

                        data = {
                            "agentName": agentName,
                            "color": color,
                            "title": title,
                            "description": description,
                        }
                        await websocket.send_json(data)

    @app.websocket("/world")
    async def world_websocket():
        while True:
            await asyncio.sleep(1)
            database = await get_database()
            worlds = await database.get_all(Tables.Worlds)

            if not worlds:
                abort(404, "No worlds found")

            world = worlds[-1]
            id = world["id"]

            # get all locations
            locations = await database.get_by_field(
                Tables.Locations, "world_id", str(id)
            )

            # get all agents
            agents = await database.get_by_field(Tables.Agents, "world_id", str(id))

            location_mapping = {
                location["id"]: location["name"] for location in locations
            }

            agents_state = [
                {
                    "full_name": agent["full_name"],
                    "location": location_mapping.get(
                        agent["location_id"], "Unknown Location"
                    ),
                }
                for agent in agents
            ]

            sorted_agents = sorted(agents_state, key=lambda k: k["full_name"])

            await websocket.send_json(
                {
                    "agents": sorted_agents,
                    "name": world["name"],
                    # Prices can take a moment to arrive
                    "trading": await asyncio.to_thread(trading_state),
                }
            )

    return app
