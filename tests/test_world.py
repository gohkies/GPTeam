import asyncio
import json
from datetime import datetime, timezone

import pytest

import src.utils.models as models
from src.agent.message import get_conversation_history
from src.memory.base import MemoryType
from src.tools.base import get_tools
from src.tools.context import ToolContext
from src.trading.broker import get_broker
from src.utils.database.base import Tables
from src.utils.discord import record_human_message
from src.world.base import World


def use(tool, tool_input="", thought="next"):
    if not isinstance(tool_input, str):
        tool_input = json.dumps(tool_input)
    return {
        "thought": thought,
        "outcome": "use_tool",
        "tool": tool,
        "tool_input": tool_input,
        "result": "",
    }


def finish(result="finished"):
    return {
        "thought": "over",
        "outcome": "done",
        "tool": "",
        "tool_input": "",
        "result": result,
    }


def desk(prompt):
    """What each member of the desk does, from what their prompt shows them"""
    progress = prompt.split("What you have done on this task so far:")[1]
    if "You are Maya" in prompt:
        if "Tool: market-data" not in progress:
            return use("market-data")
        if "Tool: speak" not in progress:
            message = "ALPHA looks steady; exit below 90."
            return use("speak", {"recipient": "Theo", "message": message})
    if "You are Theo" in prompt and "ALPHA looks steady" in prompt:
        if "Tool: propose-trade" not in progress:
            order = {"symbol": "ALPHA", "side": "buy", "quantity": 100}
            return use("propose-trade", {**order, "reason": "Maya's idea"})
    if "You are Iris" in prompt:
        if "#1 pending" in progress:
            note = "within limits"
            return use(
                "review-trade", {"proposal_id": 1, "approve": True, "note": note}
            )
        if "Tool: review-trade" not in progress:
            return use("list-proposals")
    return use("wait", "I am waiting for news")


def plans(prompt):
    return {
        "plans": [
            {
                "index": 1,
                "description": "Keep watch",
                "stop_condition": "Never",
                "max_duration_hrs": 1,
                "location_name": "Trading Floor",
            }
        ]
    }


async def test_the_desk_makes_a_trade_together(world, backend, monkeypatch):
    backend.replies["NextStep"] = desk
    backend.replies["LLMPlanResponse"] = plans
    backend.replies["HasHappenedLLMResponse"] = lambda prompt: {
        "has_happened": False,
        "date_occured": "",
    }
    monkeypatch.setattr("src.agent.base.random.random", lambda: 0.01)
    monkeypatch.setattr(models, "call_counter", models.CallCounter(150))

    # The world stops by itself at the call limit
    await asyncio.wait_for(world.run(), 60)

    proposal = get_broker().proposals()[0]
    assert (proposal["status"], proposal["proposed_by"], proposal["reviewed_by"]) == (
        "filled",
        "Theo",
        "Iris",
    )
    account = get_broker().portfolio()
    assert account["positions"][0]["quantity"] == 100
    assert account["cash"] < 100_000
    assert len(backend.prompts) == 150


async def test_state_survives_a_restart(world, agents, backend):
    backend.replies["NextStep"] = lambda prompt: use("portfolio")
    await agents["Theo"].run_for_one_step()

    reloaded = await World.from_id(world.id)
    theo = next(a for a in reloaded.agents if a.full_name == "Theo")
    assert theo.plans[0].scratchpad[0]["tool"] == "portfolio"
    assert [t.value for t in theo.authorized_tools] == ["propose-trade"]


async def test_naming_a_colleagues_tool_does_not_grant_it(agents, backend):
    get_broker().propose("ALPHA", "buy", 1, "test", "Maya")
    approve = {"proposal_id": 1, "approve": True, "note": "mine"}
    backend.replies["NextStep"] = lambda prompt: use("review-trade", approve)

    await agents["Theo"].run_for_one_step()

    assert "not found" in agents["Theo"].plans[0].scratchpad[-1]["observation"]
    assert get_broker().proposals()[0]["status"] == "pending"


async def test_trading_tools_are_split_between_roles(world, agents):
    def names(agent):
        tools = get_tools(world.context, agent.id, agent.authorized_tools)
        return {t.name for t in tools} & {"propose-trade", "review-trade"}

    assert names(agents["Maya"]) == set()
    assert names(agents["Theo"]) == {"propose-trade"}
    assert names(agents["Iris"]) == {"review-trade"}


async def test_bad_tool_input_is_an_answer_not_a_crash(world, agents):
    theo = agents["Theo"]
    tools = {
        t.name: t for t in get_tools(world.context, theo.id, theo.authorized_tools)
    }
    context = ToolContext(agent_id=theo.id, context=world.context)
    for bad in ("buy some ALPHA", "[]", '{"symbol": "ALPHA"}'):
        assert "Error" in await tools["propose-trade"].run(bad, context)


async def test_documents_can_be_searched_and_replaced(world, agents):
    maya = agents["Maya"]
    tools = {t.name: t for t in get_tools(world.context, maya.id)}
    context = ToolContext(agent_id=maya.id, context=world.context)

    async def run(name, **tool_input):
        return await tools[name].run(json.dumps(tool_input), context)

    await run("save-document", title="Alpha notes", document="[draft] alpha is calm")
    await run("save-document", title="Lunch", document="sandwiches")
    await run("save-document", title="Alpha notes", document="[final] alpha is busy")

    found = await run("search-documents", query="alpha")
    assert "Alpha notes" in found and "Lunch" not in found
    assert "[final]" in await run("read-document", title="Alpha notes")
    assert "No documents" in await run("search-documents", query="zebra")


async def test_agents_reflect_once_until_enough_has_happened(agents, backend):
    maya = agents["Maya"]
    backend.replies["ImportanceRatingResponse"] = lambda prompt: {"rating": 10}
    for i in range(51):
        await maya._add_memory(f"memory {i}", log=False)
    assert await maya._should_reflect()

    await maya._add_memory("an insight", type=MemoryType.REFLECTION, log=False)
    assert not await maya._should_reflect()


async def test_messages_with_awkward_text_are_remembered(world, agents):
    maya = agents["Maya"]
    speak = next(t for t in get_tools(world.context, maya.id) if t.name == "speak")
    context = ToolContext(agent_id=maya.id, context=world.context)
    text = "[note] sell; don't wait.\nIt said to hold: 'really'"
    await speak.run(json.dumps({"recipient": "Theo", "message": text}), context)

    history = await get_conversation_history(agents["Theo"].id, world.context)
    assert text in history


async def test_discord_messages_from_people_reach_the_agents(database, backend):
    location = (await database.get_all(Tables.Locations))[0]
    await database.update(Tables.Locations, location["id"], {"channel_id": "42"})
    world = await World.from_id((await database.get_all(Tables.Worlds))[-1]["id"])

    message = dict(author="goke", author_id="7", timestamp=datetime.now(timezone.utc))
    assert await record_human_message("42", "1", content="hello desk", **message)
    assert not await record_human_message("99", "2", content="elsewhere", **message)

    theo = next(a for a in world.agents if a.full_name == "Theo")
    events = await theo.observe()
    assert [e.description for e in events] == ["goke (human) said: hello desk"]
    history = await get_conversation_history(theo.id, world.context)
    assert "hello desk" in history


async def test_a_failing_agent_stops_the_world(world, backend, monkeypatch):
    def broken(prompt):
        raise RuntimeError("bad key")

    backend.replies["LLMReactionResponse"] = broken
    monkeypatch.setattr("src.agent.base.random.random", lambda: 0.01)
    with pytest.raises(ExceptionGroup, match="unhandled errors"):
        await asyncio.wait_for(world.run(), 30)


async def test_unusable_replies_are_retried_once(backend):
    from src.agent.executor import NextStep

    replies = [None, finish()]
    backend.replies["NextStep"] = lambda prompt: replies.pop(0)
    assert (await models.ChatModel().parse("p", NextStep)).outcome == "done"

    backend.replies["NextStep"] = lambda prompt: None
    with pytest.raises(models.ModelReplyError):
        await models.ChatModel().parse("p", NextStep)


async def test_web_page_state(database):
    from src.web import get_server

    client = get_server().test_client()
    assert (await client.get("/")).status_code == 200
    async with client.websocket("/world") as socket:
        state = json.loads(await asyncio.wait_for(socket.receive(), 10))
    assert state["name"] == "Paper Trading Desk"
    assert len(state["agents"]) == 3
    assert state["trading"]["portfolio"]["value"] == 100_000
    assert "SIMULATED" in state["trading"]["feed"]
