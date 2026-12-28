"""Tools for the trading team. Every trade is simulated."""

import asyncio
from typing import Optional

from pydantic import BaseModel, Field

from src.tools.context import ToolContext
from src.trading.analysis import describe
from src.trading.broker import TradeRefused, get_broker
from src.trading.prices import PriceUnavailable
from src.trading.research import describe_trade, research
from src.utils.logging import agent_logger


class ProposeTradeInput(BaseModel):
    symbol: str
    side: str = Field(description="buy or sell")
    reason: str
    stop: Optional[float] = None
    target: Optional[float] = None
    quantity: Optional[float] = None


class ReviewTradeInput(BaseModel):
    proposal_id: int
    approve: bool
    note: str


# The broker may have to fetch prices, so it runs in a thread, and the other agents
# can carry on


def _name(tool_context: ToolContext) -> str:
    return tool_context.context.get_agent_full_name(tool_context.agent_id)


def _market_data() -> str:
    feed = get_broker().feed
    lines = [f"{feed.status().description}. Prices ({feed.description}):"]
    for symbol in feed.symbols:
        try:
            lines.append(describe(feed, symbol))
        except PriceUnavailable as e:
            lines.append(str(e))
    return "\n".join(lines)


async def market_data(agent_input: str = "") -> str:
    return await asyncio.to_thread(_market_data)


async def research_stock(agent_input: str, tool_context: ToolContext) -> str:
    broker = get_broker()
    symbol = agent_input.strip().strip("\"'").upper()
    if symbol not in broker.feed.symbols:
        return f"{symbol or 'Nothing'} can't be researched. Choose from {', '.join(broker.feed.symbols)}."

    # Asking again would cost the same model calls for the same answer
    max_age = broker.limits.research_max_age_minutes
    latest = next(iter(broker.research(symbol, limit=1)), None)
    if latest and broker.clock() - latest["created_at"] < max_age * 60:
        minutes = (broker.clock() - latest["created_at"]) / 60
        return f"The desk did this research {minutes:.0f} minutes ago, and it stands for {max_age:g} minutes.\n{latest['report']}"

    name = _name(tool_context)
    color = tool_context.context.get_agent_color(tool_context.agent_id)

    def log(title: str, text: str):
        agent_logger.info(f"[{name}] [{color}] [{title}] {' '.join(text.split())}")

    try:
        return (await research(broker, symbol, log))["report"]
    except PriceUnavailable as e:
        return f"Not researched. {e}"


def _portfolio() -> str:
    broker = get_broker()
    account = broker.portfolio()
    limits = broker.limits
    lines = [
        f"Paper account value {account['value']:,.2f} (profit {account['profit']:+,.2f}, today {account['day_change_pct']:+.2%}), cash {account['cash']:,.2f}"
    ]
    lines += [
        f"{p['symbol']}: {p['quantity']:g} at average cost {p['average_cost']:,.2f}, {'last seen at' if p['price_is_old'] else 'now'} {p['price']:,.2f}, value {p['value']:,.2f} ({p['value'] / account['value']:.1%} of the account), profit {p['profit']:+,.2f}, sells by itself at the stop {p['stop']:,.2f} or the target {p['target']:,.2f}"
        for p in account["positions"]
    ] or ["No positions"]
    lines += [
        "Closed: " + describe_trade(trade, broker.feed.benchmark)
        for trade in broker.trades(limit=3)
    ]
    rules = f"Limits: a buy may lose at most {limits.max_loss_per_trade_pct:.1%} of the account at its stop, and must stand to gain at least {limits.min_reward_risk:g} times what it may lose. At most {limits.max_position_pct:.0%} in one stock, {limits.max_invested_pct:.0%} invested and {limits.max_buys_per_day} buys a day. No buying after a {limits.max_daily_loss_pct:.0%} loss in a day, and no short selling."
    if limits.research_max_age_minutes:
        rules += f" A buy needs research from the last {limits.research_max_age_minutes:g} minutes that rates the stock a buy."
    lines.append(rules)
    return "\n".join(lines)


async def portfolio(agent_input: str = "") -> str:
    return await asyncio.to_thread(_portfolio)


def list_proposals(agent_input: str = "") -> str:
    proposals = get_broker().proposals(limit=10)
    if not proposals:
        return "There are no trade proposals yet."
    lines = []
    for p in proposals:
        line = f"#{p['id']} {p['status']}: {p['side']} {p['quantity']:g} {p['symbol']}"
        if p["side"] == "buy":
            line += (
                f" with a stop at {p['stop']:,.2f} and a target at {p['target']:,.2f}"
            )
        line += f", proposed by {p['proposed_by']} because: {p['reason']}"
        if p["status"] == "pending" and p["plan_test"]:
            line += f" | {p['plan_test']}"
        if p["fill_price"]:
            line += f" | filled at {p['fill_price']:,.2f}"
        if p["review_note"]:
            line += f" | review by {p['reviewed_by']}: {p['review_note']}"
        lines.append(line)
    return "\n".join(lines)


async def propose_trade(
    symbol: str,
    side: str,
    reason: str,
    stop: Optional[float],
    target: Optional[float],
    quantity: Optional[float],
    tool_context: ToolContext,
) -> str:
    try:
        proposal = await asyncio.to_thread(
            get_broker().propose,
            symbol,
            side,
            reason,
            _name(tool_context),
            quantity=quantity,
            stop=stop,
            target=target,
        )
    except TradeRefused as e:
        return f"Not proposed. {e}"
    text = f"Proposal #{proposal['id']} to {proposal['side']} {proposal['quantity']:g} {proposal['symbol']} is waiting for a review. Nothing has been traded yet."
    if proposal["plan_test"]:
        text += f" {proposal['plan_test']}"
    return text


async def review_trade(
    proposal_id: int, approve: bool, note: str, tool_context: ToolContext
) -> str:
    try:
        result = await asyncio.to_thread(
            get_broker().review, proposal_id, approve, note, _name(tool_context)
        )
    except TradeRefused as e:
        return f"Not reviewed. {e}"
    trade = f"{result['side']} {result['quantity']:g} {result['symbol']}"
    if result["status"] == "filled":
        return f"Approved proposal #{proposal_id}. Simulated {trade} filled at {result['fill_price']:,.2f}, fee {result['fee']:,.2f}."
    if result["status"] == "refused":
        return f"Proposal #{proposal_id} ({trade}) was approved but blocked by the account limits. {result['review_note']}"
    return f"Rejected proposal #{proposal_id} ({trade})."
