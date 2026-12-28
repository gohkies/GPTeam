"""A paper-trading account. It holds pretend money and never contacts a broker.

The agents only ever propose and review trades. The limits are enforced here, in
code, so no message or model reply can get a trade past them.
"""

import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

from .config import TradingConfig
from .prices import PriceFeed

TRADING_DB = "paper_trading.db"


class TradeRefused(Exception):
    """The trade breaks a rule. The message says which one."""


class PaperBroker:
    def __init__(
        self,
        config: TradingConfig,
        feed: PriceFeed,
        path: str = TRADING_DB,
        clock=time.time,
    ):
        self.config = config
        self.limits = config.limits
        self.feed = feed
        self.path = path
        self.clock = clock
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK (id = 1), cash REAL NOT NULL, day TEXT NOT NULL, day_start_value REAL NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS positions (symbol TEXT PRIMARY KEY, quantity REAL NOT NULL, average_cost REAL NOT NULL)"
            )
            db.execute("""CREATE TABLE IF NOT EXISTS proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
                    quantity REAL NOT NULL CHECK (quantity > 0),
                    reason TEXT NOT NULL,
                    proposed_by TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'filled', 'rejected', 'refused', 'expired')),
                    reviewed_by TEXT,
                    review_note TEXT,
                    decided_at REAL,
                    fill_price REAL,
                    fee REAL
                )""")
            db.execute(
                "INSERT OR IGNORE INTO account VALUES (1, ?, ?, ?)",
                (config.starting_cash, self._today(), config.starting_cash),
            )

    @contextmanager
    def _transaction(self):
        """Holds the write lock, so two agents can't both spend the same cash"""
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

    def _portfolio(self, db: sqlite3.Connection) -> dict:
        cash = db.execute("SELECT cash FROM account").fetchone()["cash"]
        positions = []
        for row in db.execute("SELECT * FROM positions ORDER BY symbol"):
            price = self.feed.price(row["symbol"])
            positions.append(
                {
                    "symbol": row["symbol"],
                    "quantity": row["quantity"],
                    "average_cost": row["average_cost"],
                    "price": price,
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

    def _fill_price(self, symbol: str, side: str) -> float:
        slip = self.config.slippage_pct
        return self.feed.price(symbol) * (1 + slip if side == "buy" else 1 - slip)

    def _check(self, db, symbol: str, side: str, quantity: float) -> float:
        """Raise TradeRefused if the trade breaks a limit, else return its price"""
        portfolio = self._portfolio(db)
        held = {p["symbol"]: p for p in portfolio["positions"]}.get(symbol)
        price = self._fill_price(symbol, side)
        cost = quantity * price

        if side == "sell":
            available = held["quantity"] if held else 0
            if quantity > available:
                raise TradeRefused(
                    f"You hold {available:g} {symbol}, so you can't sell {quantity:g}. Short selling is not allowed."
                )
            return price

        if portfolio["day_change_pct"] <= -self.limits.max_daily_loss_pct:
            raise TradeRefused(
                f"The portfolio is down {-portfolio['day_change_pct']:.1%} today. Buying is stopped at a loss of {self.limits.max_daily_loss_pct:.1%} until tomorrow (UTC)."
            )
        if cost * (1 + self.config.fee_pct) > portfolio["cash"]:
            raise TradeRefused(
                f"This costs {cost:,.2f} plus fees, and there is {portfolio['cash']:,.2f} in cash."
            )

        value = portfolio["value"]
        position = cost + (held["value"] if held else 0)
        if position > value * self.limits.max_position_pct:
            raise TradeRefused(
                f"This would put {position / value:.1%} of the portfolio in {symbol}. The limit is {self.limits.max_position_pct:.1%}."
            )
        invested = cost + sum(p["value"] for p in portfolio["positions"])
        if invested > value * self.limits.max_invested_pct:
            raise TradeRefused(
                f"This would leave {invested / value:.1%} of the portfolio invested. The limit is {self.limits.max_invested_pct:.1%}."
            )
        return price

    def portfolio(self) -> dict:
        with self._transaction() as db:
            return self._portfolio(db)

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
        self, symbol: str, side: str, quantity: float, reason: str, proposed_by: str
    ) -> int:
        symbol = symbol.strip().upper()
        side = side.strip().lower()
        if symbol not in self.feed.symbols:
            raise TradeRefused(
                f"{symbol} can't be traded. Choose from {', '.join(self.feed.symbols)}."
            )
        if side not in ("buy", "sell"):
            raise TradeRefused("The side must be buy or sell.")
        if not 0 < quantity < float("inf"):
            raise TradeRefused("The quantity must be more than zero.")
        if not reason.strip():
            raise TradeRefused("A proposal needs a reason.")

        with self._transaction() as db:
            self._expire_old(db)
            self._check(db, symbol, side, quantity)
            duplicate = db.execute(
                "SELECT id FROM proposals WHERE status = 'pending' AND symbol = ? AND side = ?",
                (symbol, side),
            ).fetchone()
            if duplicate:
                raise TradeRefused(
                    f"Proposal {duplicate['id']} to {side} {symbol} is still waiting for a review."
                )
            return db.execute(
                "INSERT INTO proposals (created_at, symbol, side, quantity, reason, proposed_by) VALUES (?, ?, ?, ?, ?, ?)",
                (self.clock(), symbol, side, quantity, reason.strip(), proposed_by),
            ).lastrowid

    def review(
        self, proposal_id: int, approve: bool, note: str, reviewed_by: str
    ) -> dict:
        """Reject a proposal, or approve it and fill it at the current price.

        The limits are checked again, because prices and holdings may have moved
        since the proposal was made."""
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
                status, price, fee = "rejected", None, None
                if approve:
                    try:
                        price = self._check(
                            db, row["symbol"], row["side"], row["quantity"]
                        )
                        fee = self._fill(db, row, price)
                        status = "filled"
                    except TradeRefused as e:
                        status, note = "refused", str(e)
                db.execute(
                    "UPDATE proposals SET status = ?, reviewed_by = ?, review_note = ?, decided_at = ?, fill_price = ?, fee = ? WHERE id = ?",
                    (status, reviewed_by, note, self.clock(), price, fee, proposal_id),
                )
                result = dict(
                    db.execute(
                        "SELECT * FROM proposals WHERE id = ?", (proposal_id,)
                    ).fetchone()
                )
        if problem:
            raise TradeRefused(problem)
        return result

    def _fill(self, db, trade: sqlite3.Row, price: float) -> float:
        quantity, symbol = trade["quantity"], trade["symbol"]
        amount = quantity * price
        fee = amount * self.config.fee_pct
        held = db.execute(
            "SELECT * FROM positions WHERE symbol = ?", (symbol,)
        ).fetchone()

        if trade["side"] == "buy":
            old = held["quantity"] if held else 0
            old_cost = old * held["average_cost"] if held else 0
            total = old + quantity
            db.execute(
                "INSERT OR REPLACE INTO positions VALUES (?, ?, ?)",
                (symbol, total, (old_cost + amount) / total),
            )
            db.execute("UPDATE account SET cash = cash - ?", (amount + fee,))
        else:
            left = held["quantity"] - quantity
            if left <= 1e-9:
                db.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))
            else:
                db.execute(
                    "UPDATE positions SET quantity = ? WHERE symbol = ?", (left, symbol)
                )
            db.execute("UPDATE account SET cash = cash + ?", (amount - fee,))
        return fee


_broker: Optional[PaperBroker] = None


def get_broker() -> Optional[PaperBroker]:
    """The paper account, or None if this world does not trade"""
    global _broker
    if _broker is None:
        from src.utils.parameters import config

        from .prices import SimulatedFeed

        if config.trading is None:
            return None
        _broker = PaperBroker(config.trading, SimulatedFeed(config.trading.instruments))
    return _broker


def reset_broker():
    """Delete the paper account, so that the next run starts with fresh cash"""
    global _broker
    _broker = None
    if os.path.exists(TRADING_DB):
        os.remove(TRADING_DB)
