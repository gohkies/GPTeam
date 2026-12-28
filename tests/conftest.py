"""Runs every test in a temporary folder, with made-up model replies.

No test needs an API key or the internet."""

import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).parent.parent

# The code reads config.json and writes its files in the current folder, and
# does so on import. Set this up before any test imports it.
workdir = tempfile.mkdtemp(prefix="gpteam-tests-")
shutil.copy(REPO / "config.json", workdir)
os.chdir(workdir)
sys.argv = [sys.argv[0], "--simulated"]
# Set to empty rather than removed, so that a .env file can't fill them in
for name in (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANNOUNCER_DISCORD_TOKEN",
    "SERPAPI_API_KEY",
    "WOLFRAM_ALPHA_APPID",
    "SMART_MODEL",
    "FAST_MODEL",
    "WORLD_CONFIG",
    "MAX_MODEL_CALLS",
    "SEC_USER_AGENT",
):
    os.environ[name] = ""
os.environ["DATABASE_PROVIDER"] = "sqlite"

import pytest

import src.utils.database.client as db_client
import src.utils.models as models
from src.utils.database.seed import seed


class FakeBackend:
    """Answers from functions keyed by schema name, or "text" for plain text"""

    def __init__(self):
        self.replies = {}
        self.prompts = []

    async def complete(self, model, prompt, effort):
        self.prompts.append(("text", prompt))
        return self.replies["text"](prompt)

    async def parse(self, model, prompt, schema, effort):
        self.prompts.append((schema.__name__, prompt))
        reply = self.replies[schema.__name__](prompt)
        return schema.model_validate(reply) if reply is not None else None


@pytest.fixture
def backend(monkeypatch):
    fake = FakeBackend()
    fake.replies = {
        "text": lambda prompt: "Working at the desk.",
        "ImportanceRatingResponse": lambda prompt: {"rating": 3},
        "LLMReactionResponse": lambda prompt: {
            "reaction": "continue",
            "thought_process": "I should continue my plan because it is still relevant",
            "new_plan": None,
        },
    }
    monkeypatch.setattr(models, "get_backend", lambda model: fake)
    monkeypatch.setattr(models, "call_counter", models.CallCounter(0))
    return fake


@pytest.fixture
async def database():
    """A freshly seeded database and paper account"""
    from src.trading.broker import reset_broker

    db_client.database = None
    Path("database.db").unlink(missing_ok=True)
    reset_broker()
    await seed()
    db_client.database = None
    database = await db_client.get_database()
    yield database
    await database.close()
    db_client.database = None


@pytest.fixture
async def world(database):
    from src.utils.database.base import Tables
    from src.world.base import World

    worlds = await database.get_all(Tables.Worlds)
    return await World.from_id(worlds[-1]["id"])


@pytest.fixture
def agents(world):
    return {agent.full_name: agent for agent in world.agents}
