import json
import os
from typing import Optional

from dotenv import load_dotenv
from pydantic import BaseModel

from src.tools.name import ToolName
from src.trading.config import TradingConfig

from .general import seed_uuid


class LocationConfig(BaseModel):
    id: str
    name: str
    description: str


class AgentConfig(BaseModel):
    id: str
    first_name: str
    private_bio: str
    public_bio: str
    directives: list[str]
    initial_plan: dict[str, str]
    authorized_tools: list[ToolName] = []


class WorldConfig(BaseModel):
    world_id: str
    world_name: str
    default_location_id: str
    locations: list[LocationConfig]
    agents: list[AgentConfig]
    # Without it, the world has no trading tools
    trading: Optional[TradingConfig] = None


load_dotenv()


def load_config():
    path = os.getenv("WORLD_CONFIG") or "./config.json"
    with open(path, "r", encoding="utf-8") as f:
        config = json.load(f)

    if len(config["locations"]) == 0:
        raise ValueError("You must specify at least one location.")

    if len(config["agents"]) == 0:
        raise ValueError("You must specify at least one agent.")

    default_location_id = seed_uuid(f"location-{config['locations'][0]['name']}")
    locations = [
        LocationConfig(
            id=seed_uuid(f"location-{location['name']}"),
            **location,
        )
        for location in config["locations"]
    ]

    agents = [
        AgentConfig(id=seed_uuid(f"agent-{agent['first_name']}"), **agent)
        for agent in config["agents"]
    ]

    return WorldConfig(
        world_id=seed_uuid(f"world-{config['world_name']}"),
        world_name=config["world_name"],
        default_location_id=default_location_id,
        locations=locations,
        agents=agents,
        trading=config.get("trading"),
    )
