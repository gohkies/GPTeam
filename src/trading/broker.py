"""A paper-trading account. It holds pretend money and never contacts a broker.

The agents only ever propose and review trades. The limits are enforced here, in
code, so no message or model reply can get a trade past them. Selling is never
held back by the limits, only by a closed market or a missing price.

The rules on stops, position sizes and daily risk are based on trader-risk and
trader-budget in day-trader-skill (see THIRD_PARTY_NOTICES.md).
"""

import math
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

from .analysis import try_plan
from .config import TradingConfig
from .prices import PriceFeed, PriceUnavailable, Quote, SimulatedFeed, YahooFeed

# Each source of prices has its own account, so that made-up prices never mix
# with real ones
TRADING_DBS = {
    "yahoo": "paper_trading_yahoo.db",
    "simulated": "paper_trading_simulated.db",
}
# While a file with this name exists, nothing can be bought
STOP_FILE = "STOP_TRADING"

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    cash REAL NOT NULL,
    day TEXT NOT NULL,
    day_start_value REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    symbol TEXT PRIMARY KEY,
    quantity REAL NOT NULL,
    average_cost REAL NOT NULL,
    stop REAL NOT NULL,
    target REAL NOT NULL,
    last_price REAL NOT NULL,
    trade_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity REAL NOT NULL CHECK (quantity > 0),
    stop REAL,
    target REAL,
    plan_test TEXT,
    reason TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'filled', 'rejected', 'refused', 'expired')),
    reviewed_by TEXT,
    review_note TEXT,
    decided_at REAL,
    fill_price REAL,
    fee REAL
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    reason TEXT NOT NULL,
    opened_at REAL NOT NULL,
    quantity REAL NOT NULL,
    entry_price REAL NOT NULL,
    stop REAL NOT NULL,
    target REAL NOT NULL,
    cost REAL NOT NULL,
    planned_loss REAL NOT NULL,
    benchmark_entry REAL,
    proceeds REAL NOT NULL DEFAULT 0,
    closed_at REAL,
    closed_by TEXT,
    benchmark_exit REAL,
    lesson TEXT
);
CREATE TABLE IF NOT EXISTS research (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    symbol TEXT NOT NULL,
    rating TEXT NOT NULL CHECK (rating IN ('buy', 'hold', 'sell')),
    price REAL NOT NULL,
    benchmark_price REAL,
    summary TEXT NOT NULL,
    report TEXT NOT NULL
);
"""


class TradeRefused(Exception):
    """The trade breaks a rule. The message says which one."""


class PaperBroker:
    def __init__(
        self,
        config: TradingConfig,
        feed: PriceFeed,
        path: str,
        clock=time.time,
    ):
        self.config = config
        self.limits = config.limits
        self.feed = feed
        self.path = path
        self.clock = clock
        with self._transaction() as db:
            for statement in SCHEMA.split(";"):
                db.execute(statement)
            db.execute(
                "INSERT OR IGNORE INTO account VALUES (1, ?, ?, ?)",
                (config.starting_cash, self._today(), config.starting_cash),
            )

    @contextmanager
    def _transaction(self):
        """Holds the write lock, so two agents can't both spend the same cash.

        Get the prices first: fetching them in here would keep everyone waiting."""
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def _today(self) -> str:
        return datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat()

    def _quotes(self) -> dict[str, Quote]:
        """The prices there are. A symbol without one is left out."""
        quotes = {}
        for symbol in {*self.feed.symbols, self.feed.benchmark} - {None}:
            try:
                quotes[symbol] = self.feed.quote(symbol)
            except PriceUnavailable:
                pass
        return quotes

    def _benchmark_price(self, quotes: dict[str, Quote]) -> Optional[float]:
        quote = quotes.get(self.feed.benchmark)
        return quote.price if quote else None

    def _portfolio(self, db: sqlite3.Connection, quotes: dict[str, Quote]) -> dict:
        cash = db.execute("SELECT cash FROM account").fetchone()["cash"]
        positions = []
        for row in db.execute("SELECT * FROM positions ORDER BY symbol").fetchall():
            quote = quotes.get(row["symbol"])
            # Without a price now, the last one seen is the best guess of the value
            price = quote.price if quote else row["last_price"]
            db.execute(
                "UPDATE positions SET last_price = ? WHERE symbol = ?",
                (price, row["symbol"]),
            )
            positions.append(
                {
                    "symbol": row["symbol"],
                    "quantity": row["quantity"],
                    "average_cost": row["average_cost"],
                    "stop": row["stop"],
                    "target": row["target"],
                    "price": price,
                    "price_is_old": quote is None,
                    "value": row["quantity"] * price,
                    "profit": row["quantity"] * (price - row["average_cost"]),
                }
            )
        value = cash + sum(p["value"] for p in positions)

        # The first look at the account each day sets the mark for the daily loss
        account = db.execute("SELECT day, day_start_value FROM account").fetchone()
        day_start_value = account["day_start_value"]
        if account["day"] != self._today():
            day_start_value = value
            db.execute(
                "UPDATE account SET day = ?, day_start_value = ?",
                (self._today(), value),
            )

        return {
            "cash": cash,
            "positions": positions,
            "value": value,
            "profit": value - self.config.starting_cash,
            "day_change_pct": value / day_start_value - 1,
        }

    def _expire_old(self, db: sqlite3.Connection):
        oldest = self.clock() - self.limits.proposal_expiry_minutes * 60
        db.execute(
            "UPDATE proposals SET status = 'expired', decided_at = ? WHERE status = 'pending' AND created_at < ?",
            (self.clock(), oldest),
        )

    def _is_fresh(self, quote: Optional[Quote]) -> bool:
        oldest = self.clock() - self.limits.max_quote_age_minutes * 60
        return quote is not None and quote.time >= oldest

    def _fill_price(self, quotes: dict[str, Quote], symbol: str, side: str) -> float:
        """What a trade would fill at now"""
        market = self.feed.status()
        if not market.open:
            raise TradeRefused(f"{market.description}.")
        quote = quotes.get(symbol)
        if quote is None:
            raise TradeRefused(f"There is no price for {symbol} right now.")
        if not self._is_fresh(quote):
            raise TradeRefused(
                f"The latest price for {symbol} is {(self.clock() - quote.time) / 60:.0f} minutes old, and the limit is {self.limits.max_quote_age_minutes:g}."
            )
        slip = self.config.slippage_pct
        return quote.price * (1 + slip if side == "buy" else 1 - slip)

    def _check_sell(self, db, quotes, symbol: str, quantity: float) -> float:
        """Raise TradeRefused if the sale can't be done, else return its price"""
        held = db.execute(
            "SELECT quantity FROM positions WHERE symbol = ?", (symbol,)
        ).fetchone()
        available = held["quantity"] if held else 0
        if quantity > available:
            raise TradeRefused(
                f"You hold {available:g} {symbol}, so you can't sell {quantity:g}. Short selling is not allowed."
            )
        return self._fill_price(quotes, symbol, "sell")

    def _check_buy(
        self, db, quotes, symbol: str, stop: float, target: float
    ) -> tuple[float, int, float]:
        """Raise TradeRefused if the buy breaks a rule. Else return its price, the
        most shares that the limits allow, and what each would lose at the stop."""
        limits = self.limits
        if os.path.exists(STOP_FILE):
            raise TradeRefused(
                f"Buying is switched off. It stays off until the file {STOP_FILE} is deleted."
            )
        price = self._fill_price(quotes, symbol, "buy")
        now, market = self.clock(), self.feed.status()
        if market.opened_at is not None:
            if now < market.opened_at + limits.no_buying_after_open_minutes * 60:
                raise TradeRefused(
                    f"There is no buying in the first {limits.no_buying_after_open_minutes:g} minutes after the market opens."
                )
            if now > market.closes_at - limits.no_buying_before_close_minutes * 60:
                raise TradeRefused(
                    f"There is no buying in the last {limits.no_buying_before_close_minutes:g} minutes before the market closes."
                )

        portfolio = self._portfolio(db, quotes)
        value = portfolio["value"]
        if any(p["symbol"] == symbol for p in portfolio["positions"]):
            raise TradeRefused(
                f"You already hold {symbol}. Each position keeps the plan it was bought with, so sell it before you buy again."
            )
        if portfolio["day_change_pct"] <= -limits.max_daily_loss_pct:
            raise TradeRefused(
                f"The portfolio is down {-portfolio['day_change_pct']:.1%} today. Buying is stopped at a loss of {limits.max_daily_loss_pct:.1%} until tomorrow (UTC)."
            )
        midnight = datetime.fromisoformat(self._today()).replace(tzinfo=timezone.utc)
        today = db.execute(
            "SELECT COUNT(*) AS buys, COALESCE(SUM(planned_loss), 0) AS risk FROM trades WHERE opened_at >= ?",
            (midnight.timestamp(),),
        ).fetchone()
        if today["buys"] >= limits.max_buys_per_day:
            raise TradeRefused(
                f"There were {today['buys']} buys today, and the limit is {limits.max_buys_per_day}."
            )

        if not 0 < stop < price:
            raise TradeRefused(
                f"The stop must be below the price, which is {price:,.2f} now. It is {stop:,.2f}."
            )
        if not price < target < math.inf:
            raise TradeRefused(
                f"The target must be above the price, which is {price:,.2f} now. It is {target:,.2f}."
            )
        # Both ways are paid for: the buy now, and the sale at the stop or target
        paid = price * (1 + self.config.fee_pct)
        kept = (1 - self.config.slippage_pct) * (1 - self.config.fee_pct)
        risk, reward = paid - stop * kept, target * kept - paid
        if reward < risk * limits.min_reward_risk:
            raise TradeRefused(
                f"After costs, this stands to gain {reward:,.2f} a share at the target and lose {risk:,.2f} at the stop. That is {reward / risk:.2f} to 1, and the least allowed is {limits.min_reward_risk:g} to 1."
            )

        invested = sum(p["value"] for p in portfolio["positions"])
        caps = {
            f"the limit of {limits.max_loss_per_trade_pct:.1%} of the portfolio lost at the stop": value
            * limits.max_loss_per_trade_pct
            / risk,
            f"the limit of {limits.max_daily_loss_pct:.1%} on the planned losses of a day's buys": (
                value * limits.max_daily_loss_pct - today["risk"]
            )
            / risk,
            f"the limit of {limits.max_position_pct:.1%} of the portfolio in one stock": value
            * limits.max_position_pct
            / price,
            f"the limit of {limits.max_invested_pct:.1%} of the portfolio invested": (
                value * limits.max_invested_pct - invested
            )
            / price,
            "the cash in the account": portfolio["cash"] / paid,
        }
        reason, most = min(caps.items(), key=lambda cap: cap[1])
        shares = math.floor(most + 1e-9)
        if shares < 1:
            raise TradeRefused(f"Not even one share fits within {reason}.")
        return price, shares, risk

    def _check_research(self, db, symbol: str):
        if not self.limits.research_max_age_minutes:
            return
        oldest = self.clock() - self.limits.research_max_age_minutes * 60
        latest = db.execute(
            "SELECT rating FROM research WHERE symbol = ? AND created_at >= ? ORDER BY id DESC LIMIT 1",
            (symbol, oldest),
        ).fetchone()
        if latest is None:
            raise TradeRefused(
                f"{symbol} has no research from the last {self.limits.research_max_age_minutes:g} minutes. Ask for it first."
            )
        if latest["rating"] != "buy":
            raise TradeRefused(
                f"The latest research rates {symbol} a {latest['rating']}, not a buy."
            )

    def portfolio(self) -> dict:
        quotes = self._quotes()
        with self._transaction() as db:
            return self._portfolio(db, quotes)

    def proposals(self, status: Optional[str] = None, limit: int = 20) -> list[dict]:
        """The newest proposals first"""
        with self._transaction() as db:
            self._expire_old(db)
            rows = db.execute(
                "SELECT * FROM proposals WHERE ? IS NULL OR status = ? ORDER BY id DESC LIMIT ?",
                (status, status, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def propose(
        self,
        symbol: str,
        side: str,
        reason: str,
        proposed_by: str,
        quantity: Optional[float] = None,
        stop: Optional[float] = None,
        target: Optional[float] = None,
    ) -> dict:
        """Put a trade up for review.

        A buy needs a stop and a target. Without a quantity, a buy is as large as the
        limits allow and a sale closes the position."""
        symbol = symbol.strip().upper()
        side = side.strip().lower()
        if symbol not in self.feed.symbols:
            raise TradeRefused(
                f"{symbol} can't be traded. Choose from {', '.join(self.feed.symbols)}."
            )
        if side not in ("buy", "sell"):
            raise TradeRefused("The side must be buy or sell.")
        if quantity is not None and not 0 < quantity < math.inf:
            raise TradeRefused("The quantity must be more than zero.")
        if not reason.strip():
            raise TradeRefused("A proposal needs a reason.")
        if side == "buy" and (stop is None or target is None):
            raise TradeRefused("A buy needs a stop and a target.")
        if side == "buy" and quantity is not None and quantity != int(quantity):
            raise TradeRefused("Only whole shares can be bought.")

        quotes = self._quotes()
        plan_test = None
        if side == "buy" and symbol in quotes:
            plan_test = self.test_plan(symbol, stop, target)

        with self._transaction() as db:
            self._expire_old(db)
            if side == "buy":
                self._check_research(db, symbol)
                _, most, _ = self._check_buy(db, quotes, symbol, stop, target)
                if quantity is not None and quantity > most:
                    raise TradeRefused(
                        f"The limits allow at most {most} {symbol} with this stop."
                    )
                quantity = quantity or most
            else:
                stop = target = None
                if quantity is None:
                    held = db.execute(
                        "SELECT quantity FROM positions WHERE symbol = ?", (symbol,)
                    ).fetchone()
                    if held is None:
                        raise TradeRefused(f"You hold no {symbol}.")
                    quantity = held["quantity"]
                self._check_sell(db, quotes, symbol, quantity)
            duplicate = db.execute(
                "SELECT id FROM proposals WHERE status = 'pending' AND symbol = ? AND side = ?",
                (symbol, side),
            ).fetchone()
            if duplicate:
                raise TradeRefused(
                    f"Proposal {duplicate['id']} to {side} {symbol} is still waiting for a review."
                )
            proposal_id = db.execute(
                "INSERT INTO proposals (created_at, symbol, side, quantity, stop, target, plan_test, reason, proposed_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.clock(),
                    symbol,
                    side,
                    quantity,
                    stop,
                    target,
                    plan_test,
                    reason.strip(),
                    proposed_by,
                ),
            ).lastrowid
            return dict(
                db.execute(
                    "SELECT * FROM proposals WHERE id = ?", (proposal_id,)
                ).fetchone()
            )

    def test_plan(self, symbol: str, stop: float, target: float) -> str:
        """How the plan would have done on the stock's past daily moves"""
        try:
            price = self.feed.quote(symbol).price
            bars = self.feed.daily(symbol)
        except PriceUnavailable as e:
            return f"The plan could not be tested. {e}"
        costs = self.config.fee_pct + self.config.slippage_pct
        result = try_plan(bars, price, stop, target, costs)
        if result is None:
            return "The plan could not be tested: it needs a stop below the price, a target above it, and 60 days of history."
        return str(result)

    def review(
        self, proposal_id: int, approve: bool, note: str, reviewed_by: str
    ) -> dict:
        """Reject a proposal, or approve it and fill it at the current price.

        The limits are checked again, because prices and holdings may have moved
        since the proposal was made. A buy that has become too large is cut down."""
        quotes = self._quotes()
        with self._transaction() as db:
            self._expire_old(db)
            row = db.execute(
                "SELECT * FROM proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
            problem = None
            if row is None:
                problem = f"There is no proposal {proposal_id}."
            elif row["status"] != "pending":
                problem = f"Proposal {proposal_id} is already {row['status']}."
            elif row["proposed_by"] == reviewed_by:
                problem = "You can't review your own proposal."

            if problem is None:
                status, price, fee, quantity = "rejected", None, None, row["quantity"]
                if approve:
                    symbol = row["symbol"]
                    try:
                        if row["side"] == "buy":
                            price, most, risk = self._check_buy(
                                db, quotes, symbol, row["stop"], row["target"]
                            )
                            quantity = min(quantity, most)
                            fee = self._buy(db, quotes, row, quantity, price, risk)
                        else:
                            price = self._check_sell(db, quotes, symbol, quantity)
                            fee = self._sell(
                                db, quotes, symbol, quantity, price, "sold by the desk"
                            )
                        status = "filled"
                    except TradeRefused as e:
                        price = None
                        status, note = "refused", str(e)
                db.execute(
                    "UPDATE proposals SET status = ?, quantity = ?, reviewed_by = ?, review_note = ?, decided_at = ?, fill_price = ?, fee = ? WHERE id = ?",
                    (
                        status,
                        quantity,
                        reviewed_by,
                        note,
                        self.clock(),
                        price,
                        fee,
                        proposal_id,
                    ),
                )
                result = dict(
                    db.execute(
                        "SELECT * FROM proposals WHERE id = ?", (proposal_id,)
                    ).fetchone()
                )
        if problem:
            raise TradeRefused(problem)
        return result

    def _buy(self, db, quotes, proposal, quantity, price: float, risk: float) -> float:
        amount = quantity * price
        fee = amount * self.config.fee_pct
        symbol, stop, target = proposal["symbol"], proposal["stop"], proposal["target"]
        trade_id = db.execute(
            "INSERT INTO trades (symbol, reason, opened_at, quantity, entry_price, stop, target, cost, planned_loss, benchmark_entry) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                symbol,
                proposal["reason"],
                self.clock(),
                quantity,
                price,
                stop,
                target,
                amount + fee,
                quantity * risk,
                self._benchmark_price(quotes),
            ),
        ).lastrowid
        db.execute(
            "INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (symbol, quantity, price, stop, target, price, trade_id),
        )
        db.execute("UPDATE account SET cash = cash - ?", (amount + fee,))
        return fee

    def _sell(self, db, quotes, symbol, quantity, price: float, why: str) -> float:
        amount = quantity * price
        fee = amount * self.config.fee_pct
        held = db.execute(
            "SELECT * FROM positions WHERE symbol = ?", (symbol,)
        ).fetchone()
        db.execute("UPDATE account SET cash = cash + ?", (amount - fee,))
        db.execute(
            "UPDATE trades SET proceeds = proceeds + ? WHERE id = ?",
            (amount - fee, held["trade_id"]),
        )
        left = held["quantity"] - quantity
        if left > 1e-9:
            db.execute(
                "UPDATE positions SET quantity = ? WHERE symbol = ?", (left, symbol)
            )
        else:
            db.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))
            db.execute(
                "UPDATE trades SET closed_at = ?, closed_by = ?, benchmark_exit = ? WHERE id = ?",
                (self.clock(), why, self._benchmark_price(quotes), held["trade_id"]),
            )
        return fee

    def close_finished(self) -> list[dict]:
        """Sell every position whose price has reached its stop or its target.

        A price that has fallen past the stop sells at that lower price, so the loss
        can be larger than planned."""
        if not self.feed.status().open:
            return []
        quotes = self._quotes()
        closed = []
        with self._transaction() as db:
            for row in db.execute("SELECT * FROM positions").fetchall():
                quote = quotes.get(row["symbol"])
                if not self._is_fresh(quote):
                    continue
                if quote.price <= row["stop"]:
                    why = "reached its stop"
                elif quote.price >= row["target"]:
                    why = "reached its target"
                else:
                    continue
                price = self._fill_price(quotes, row["symbol"], "sell")
                self._sell(db, quotes, row["symbol"], row["quantity"], price, why)
                closed.append(row["trade_id"])
        return [t for t in self.trades() if t["id"] in closed]

    def trades(self, symbol: Optional[str] = None, limit: int = 50) -> list[dict]:
        """Closed trades and their results, the latest first"""
        with self._transaction() as db:
            rows = db.execute(
                "SELECT * FROM trades WHERE closed_at IS NOT NULL AND (? IS NULL OR symbol = ?) ORDER BY closed_at DESC, id DESC LIMIT ?",
                (symbol, symbol, limit),
            ).fetchall()
        trades = []
        for row in rows:
            trade = dict(row)
            trade["profit"] = row["proceeds"] - row["cost"]
            trade["return_pct"] = trade["profit"] / row["cost"]
            trade["r"] = trade["profit"] / row["planned_loss"]
            trade["benchmark_pct"] = (
                row["benchmark_exit"] / row["benchmark_entry"] - 1
                if row["benchmark_entry"] and row["benchmark_exit"]
                else None
            )
            trades.append(trade)
        return trades

    def save_lesson(self, trade_id: int, lesson: str):
        with self._transaction() as db:
            db.execute("UPDATE trades SET lesson = ? WHERE id = ?", (lesson, trade_id))

    def save_research(self, symbol: str, rating: str, summary: str, report: str):
        price = self.feed.quote(symbol).price
        benchmark = self._benchmark_price(self._quotes())
        with self._transaction() as db:
            db.execute(
                "INSERT INTO research (created_at, symbol, rating, price, benchmark_price, summary, report) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.clock(), symbol, rating, price, benchmark, summary, report),
            )

    def research(self, symbol: Optional[str] = None, limit: int = 5) -> list[dict]:
        """The latest research first"""
        with self._transaction() as db:
            rows = db.execute(
                "SELECT * FROM research WHERE ? IS NULL OR symbol = ? ORDER BY id DESC LIMIT ?",
                (symbol, symbol, limit),
            ).fetchall()
            return [dict(row) for row in rows]


_broker: Optional[PaperBroker] = None


def get_broker() -> Optional[PaperBroker]:
    """The paper account, or None if this world does not trade"""
    global _broker
    if _broker is None:
        from src.utils.parameters import config

        trading = config.trading
        if trading is None:
            return None
        if trading.prices == "yahoo":
            feed = YahooFeed(trading.instruments, trading.benchmark)
        else:
            feed = SimulatedFeed(trading.instruments)
        _broker = PaperBroker(trading, feed, TRADING_DBS[trading.prices])
    return _broker


def reset_broker():
    """Delete the paper accounts, so that the next run starts with fresh cash"""
    global _broker
    _broker = None
    for path in TRADING_DBS.values():
        if os.path.exists(path):
            os.remove(path)
