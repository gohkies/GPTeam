"""Numbers worked out from daily prices, so that no agent has to do the maths."""

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np

from .prices import Bar, PriceFeed, PriceUnavailable

MIN_BARS = 60


def rsi(closes: list[float], length: int = 14) -> Optional[float]:
    """Wilder's relative strength index"""
    if len(closes) <= length:
        return None
    moves = np.diff(closes)
    gains, losses = np.clip(moves, 0, None), np.clip(-moves, 0, None)
    gain, loss = gains[:length].mean(), losses[:length].mean()
    for up, down in zip(gains[length:], losses[length:]):
        gain = (gain * (length - 1) + up) / length
        loss = (loss * (length - 1) + down) / length
    if gain + loss == 0:
        return 50.0
    return float(100 * gain / (gain + loss))


def average_true_range(bars: list[Bar], length: int = 14) -> Optional[float]:
    """The average daily swing, gaps included, smoothed the way Wilder did"""
    if len(bars) <= length:
        return None
    ranges = [
        max(bar.high, before.close) - min(bar.low, before.close)
        for before, bar in zip(bars, bars[1:])
    ]
    average = sum(ranges[:length]) / length
    for value in ranges[length:]:
        average = (average * (length - 1) + value) / length
    return average


def describe(feed: PriceFeed, symbol: str) -> str:
    """One stock's price and recent history, in words and numbers"""
    price = feed.quote(symbol).price
    bars = feed.daily(symbol)
    if len(bars) < 21:
        return f"{symbol}: {price:,.2f} | only {len(bars)} days of history"
    closes = [bar.close for bar in bars]

    def change(series: list[float], latest: float, days: int) -> Optional[float]:
        return latest / series[-days] - 1 if len(series) >= days else None

    parts = [f"{symbol}: {price:,.2f}"]
    for label, days in (("since last close", 1), ("5 days", 5), ("20 days", 20)):
        parts.append(f"{label} {change(closes, price, days):+.2%}")
    if (longer := change(closes, price, 60)) is not None:
        parts.append(f"60 days {longer:+.2%}")
    if feed.benchmark and feed.benchmark != symbol:
        try:
            market = [bar.close for bar in feed.daily(feed.benchmark)]
            latest = feed.quote(feed.benchmark).price
            if len(market) >= 20:
                parts.append(
                    f"{feed.benchmark} 20 days {latest / market[-20] - 1:+.2%}"
                )
        except PriceUnavailable:
            parts.append(f"{feed.benchmark} not available for comparison")
    for days in (20, 50, 200):
        if len(closes) >= days:
            parts.append(f"{days}-day average {sum(closes[-days:]) / days:,.2f}")
    recent = bars[-20:]
    parts.append(
        f"20-day range {min(b.low for b in recent):,.2f} to {max(b.high for b in recent):,.2f}"
    )
    parts.append(f"RSI(14) {rsi(closes):.0f}")
    swing = average_true_range(bars)
    parts.append(f"typical daily swing (ATR 14) {swing:,.2f} or {swing / price:.1%}")
    daily = np.diff(np.log(closes[-61:]))
    parts.append(f"yearly volatility {daily.std() * math.sqrt(252):.0%}")
    return " | ".join(parts)


@dataclass
class PlanTest:
    """How often a plan would have reached its target or its stop"""

    sessions: int
    history: int
    breakeven: float
    # Shares of the replays, and the average result in multiples of the risk
    target: float
    stop: float
    average_r: float
    # The same plan started on each past day
    past_starts: int
    past_target: float
    past_stop: float
    past_average_r: float

    def __str__(self) -> str:
        return (
            f"Tested over {self.sessions} trading days, after costs. In 10,000 replays of the last {self.history} days' moves, the target came first in {self.target:.0%} and the stop in {self.stop:.0%}, with an average result of {self.average_r:+.2f} times the risk. "
            f"Started on each of {self.past_starts} past days, it was {self.past_target:.0%} and {self.past_stop:.0%}, averaging {self.past_average_r:+.2f}. "
            f"Ignoring trades that reach neither, it breaks even when the target comes first in {self.breakeven:.0%}. "
            "These use one stock's recent past, whose trend may not last, so they are a check on the plan and not a forecast."
        )


def try_plan(
    bars: list[Bar],
    price: float,
    stop: float,
    target: float,
    cost_pct: float = 0.0,
    sessions: int = 10,
    replays: int = 10_000,
) -> Optional[PlanTest]:
    """Try a plan to buy at `price` on past daily moves, or None without enough of them.

    A day that touches both the stop and the target counts as the stop, and a day
    that opens beyond the stop sells at the open. `cost_pct` is what one buy or
    sale costs. Based on trader-timemachine in day-trader-skill (see
    THIRD_PARTY_NOTICES.md), changed to daily moves, costs and gaps."""
    if len(bars) < MIN_BARS or not 0 < stop < price < target:
        return None
    days = np.array([[b.open, b.high, b.low, b.close] for b in bars])
    # Each day as multiples of the close before it
    moves = days[1:] / days[:-1, 3:]

    paid = price * (1 + cost_pct)
    risk = paid - stop * (1 - cost_pct)
    reward = target * (1 - cost_pct) - paid

    def run(picks: np.ndarray) -> tuple[float, float, float]:
        """picks[i] are the days that trade i goes through, in order"""
        path = moves[picks]
        closes = price * np.cumprod(path[:, :, 3], axis=1)
        before = np.hstack([np.full((len(picks), 1), price), closes[:, :-1]])
        opens, highs, lows = (before * path[:, :, i] for i in range(3))
        never = picks.shape[1]
        first_stop = np.where(
            (lows <= stop).any(axis=1), (lows <= stop).argmax(axis=1), never
        )
        first_target = np.where(
            (highs >= target).any(axis=1), (highs >= target).argmax(axis=1), never
        )
        stopped = (first_stop <= first_target) & (first_stop < never)
        reached = (first_target < first_stop) & (first_target < never)
        row = np.arange(len(picks))
        stop_open = opens[row, np.minimum(first_stop, never - 1)]
        sold = np.where(
            stopped,
            np.minimum(stop, stop_open),
            np.where(reached, target, closes[:, -1]),
        )
        results = (sold * (1 - cost_pct) - paid) / risk
        return float(reached.mean()), float(stopped.mean()), float(results.mean())

    # A fixed seed, so that everyone who checks the plan sees the same numbers
    random = np.random.default_rng(19)
    replayed = run(random.integers(0, len(moves), (replays, sessions)))
    starts = np.arange(len(moves) - sessions + 1)
    past = run(starts[:, None] + np.arange(sessions))
    return PlanTest(
        sessions=sessions,
        history=len(moves),
        breakeven=risk / (risk + reward) if reward > 0 else 1.0,
        target=replayed[0],
        stop=replayed[1],
        average_r=replayed[2],
        past_starts=len(starts),
        past_target=past[0],
        past_stop=past[1],
        past_average_r=past[2],
    )
