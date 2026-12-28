"""Tools for the trading team. Every trade is simulated."""

from statistics import mean, pstdev

from pydantic import BaseModel, Field

from src.tools.context import ToolContext
from src.trading.broker import TradeRefused, get_broker


class ProposeTradeInput(BaseModel):
    symbol: str
    side: str = Field(description="buy or sell")
    quantity: float
    reason: str


class ReviewTradeInput(BaseModel):
    proposal_id: int
    approve: bool
    note: str


def _name(tool_context: ToolContext) -> str:
    return tool_context.context.get_agent_full_name(tool_context.agent_id)


def market_data(agent_input: str = "") -> str:
    feed = get_broker().feed
    lines = [f"Prices ({feed.description}):"]
    for symbol in feed.symbols:
        closes = feed.history(symbol, 241)
        price = closes[-1]
        moves = [b / a - 1 for a, b in zip(closes[-61:], closes[-60:])]
        lines.append(
            f"{symbol}: {price:,.2f} | 15 min {price / closes[-16] - 1:+.2%} | 1 h {price / closes[-61] - 1:+.2%} | 4 h {price / closes[0] - 1:+.2%} | 1 h average {mean(closes[-60:]):,.2f} | 4 h average {mean(closes[-240:]):,.2f} | 4 h range {min(closes):,.2f} to {max(closes):,.2f} | typical 1 min move {pstdev(moves):.2%}"
        )
    return "\n".join(lines)


def portfolio(agent_input: str = "") -> str:
    broker = get_broker()
    account = broker.portfolio()
    limits = broker.limits
    lines = [
        f"Paper account value {account['value']:,.2f} (profit {account['profit']:+,.2f}, today {account['day_change_pct']:+.2%}), cash {account['cash']:,.2f}"
    ]
    lines += [
        f"{p['symbol']}: {p['quantity']:g} at average cost {p['average_cost']:,.2f}, now {p['price']:,.2f}, value {p['value']:,.2f} ({p['value'] / account['value']:.1%} of the account), profit {p['profit']:+,.2f}"
        for p in account["positions"]
    ] or ["No positions"]
    lines.append(
        f"Limits: at most {limits.max_position_pct:.0%} in one instrument, at most {limits.max_invested_pct:.0%} invested, no buying after a {limits.max_daily_loss_pct:.0%} loss in a day, no short selling."
    )
    return "\n".join(lines)


def list_proposals(agent_input: str = "") -> str:
    proposals = get_broker().proposals(limit=10)
    if not proposals:
        return "There are no trade proposals yet."
    lines = []
    for p in proposals:
        line = f"#{p['id']} {p['status']}: {p['side']} {p['quantity']:g} {p['symbol']}, proposed by {p['proposed_by']} because: {p['reason']}"
        if p["fill_price"]:
            line += f" | filled at {p['fill_price']:,.2f}"
        if p["review_note"]:
            line += f" | review by {p['reviewed_by']}: {p['review_note']}"
        lines.append(line)
    return "\n".join(lines)


def propose_trade(
    symbol: str, side: str, quantity: float, reason: str, tool_context: ToolContext
) -> str:
    try:
        proposal_id = get_broker().propose(
            symbol, side, quantity, reason, _name(tool_context)
        )
    except TradeRefused as e:
        return f"Not proposed. {e}"
    return f"Proposal #{proposal_id} to {side.lower()} {quantity:g} {symbol.upper()} is waiting for a review. Nothing has been traded yet."


def review_trade(
    proposal_id: int, approve: bool, note: str, tool_context: ToolContext
) -> str:
    try:
        result = get_broker().review(proposal_id, approve, note, _name(tool_context))
    except TradeRefused as e:
        return f"Not reviewed. {e}"
    trade = f"{result['side']} {result['quantity']:g} {result['symbol']}"
    if result["status"] == "filled":
        return f"Approved proposal #{proposal_id}. Simulated {trade} filled at {result['fill_price']:,.2f}, fee {result['fee']:,.2f}."
    if result["status"] == "refused":
        return f"Proposal #{proposal_id} ({trade}) was approved but blocked by the account limits. {result['review_note']}"
    return f"Rejected proposal #{proposal_id} ({trade})."
