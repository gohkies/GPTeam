"""Where prices come from. Only made-up prices exist so far."""

import hashlib
import math
import time
from typing import Protocol

from .config import InstrumentConfig


class PriceFeed(Protocol):
    description: str
    symbols: list[str]

    def price(self, symbol: str) -> float:
        """The latest price"""

    def history(self, symbol: str, bars: int) -> list[float]:
        """Closing prices of the last `bars` minutes, oldest first"""


class SimulatedFeed:
    """Made-up prices that wander around a starting price.

    A price depends only on the symbol and the minute, so every process sees the
    same market without sharing any state. The movement is noise: a strategy that
    does well here says nothing about how it would do in a real market.
    """

    description = "SIMULATED prices, not a real market"

    # (length of the swing in minutes, share of the volatility)
    WAVES = ((1, 0.08), (7, 0.17), (45, 0.3), (360, 0.45), (2880, 1.0))

    def __init__(self, instruments: list[InstrumentConfig], clock=time.time):
        self.instruments = {i.symbol: i for i in instruments}
        self.symbols = list(self.instruments)
        self.clock = clock

    @staticmethod
    def _random(key: str) -> float:
        """A fixed random number from -1 to 1 for the key"""
        digest = hashlib.sha256(key.encode()).digest()
        return int.from_bytes(digest[:8], "big") / 2**63 - 1

    def _price_at(self, symbol: str, minute: int) -> float:
        instrument = self.instruments[symbol]
        move = 0.0
        for period, share in self.WAVES:
            index, offset = divmod(minute, period)
            fraction = offset / period
            smooth = fraction * fraction * (3 - 2 * fraction)
            start = self._random(f"{symbol}:{period}:{index}")
            end = self._random(f"{symbol}:{period}:{index + 1}")
            move += share * (start + (end - start) * smooth)
        price = instrument.start_price * math.exp(instrument.volatility * move)
        return round(price, 4)

    def price(self, symbol: str) -> float:
        return self.history(symbol, 1)[-1]

    def history(self, symbol: str, bars: int) -> list[float]:
        now = int(self.clock() // 60)
        return [self._price_at(symbol, m) for m in range(now - bars + 1, now + 1)]
