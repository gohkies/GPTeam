"""Where prices come from."""

import hashlib
import math
import threading
import time
from typing import NamedTuple, Optional, Protocol

import httpx

from .config import InstrumentConfig
from .market import (
    ALWAYS_OPEN,
    MarketStatus,
    new_york_date,
    session,
    us_market_status,
)


class PriceUnavailable(Exception):
    """There is no price. The message says why."""


class Quote(NamedTuple):
    price: float
    # When the price was made, as a Unix time
    time: float


class Bar(NamedTuple):
    """One day of trading"""

    time: float
    open: float
    high: float
    low: float
    close: float


class PriceFeed(Protocol):
    description: str
    symbols: list[str]
    # What trades are compared with
    benchmark: Optional[str]
    # Whether the symbols are real companies, with news and filings
    real: bool

    def quote(self, symbol: str) -> Quote:
        """The latest price"""

    def daily(self, symbol: str) -> list[Bar]:
        """About a year of finished trading days, oldest first"""

    def status(self) -> MarketStatus:
        """Whether the market is open now"""


class SimulatedFeed:
    """Made-up prices that wander around a starting price.

    A price depends only on the symbol and the minute, so every process sees the
    same market without sharing any state. The movement is noise: a strategy that
    does well here says nothing about how it would do in a real market.
    """

    description = "SIMULATED prices, not a real market"
    benchmark = None
    real = False

    # (length of the swing in minutes, share of the volatility)
    WAVES = ((1, 0.08), (7, 0.17), (45, 0.3), (360, 0.45), (2880, 1.0))
    DAY = 24 * 60
    DAYS = 120

    def __init__(self, instruments: list[InstrumentConfig], clock=time.time):
        self.instruments = {i.symbol: i for i in instruments}
        self.symbols = list(self.instruments)
        self.clock = clock
        self._daily: dict[str, tuple[int, list[Bar]]] = {}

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

    def quote(self, symbol: str) -> Quote:
        now = self.clock()
        return Quote(self._price_at(symbol, int(now // 60)), now)

    def daily(self, symbol: str) -> list[Bar]:
        today = int(self.clock() // 60) // self.DAY
        cached = self._daily.get(symbol)
        if cached and cached[0] == today:
            return cached[1]
        bars = []
        for day in range(today - self.DAYS, today):
            # A sample every half hour is close enough for the highs and lows
            start = day * self.DAY
            prices = [
                self._price_at(symbol, m) for m in range(start, start + self.DAY, 30)
            ]
            bars.append(
                Bar(start * 60, prices[0], max(prices), min(prices), prices[-1])
            )
        self._daily[symbol] = (today, bars)
        return bars

    def status(self) -> MarketStatus:
        return ALWAYS_OPEN


class YahooFeed:
    """Real US stock prices from Yahoo's free chart service.

    The service is unofficial: it can lag, refuse requests or change without
    notice. When it fails, there is no price, and nothing is traded."""

    description = "REAL US stock prices from Yahoo, which can lag"
    real = True

    HOSTS = ("query2.finance.yahoo.com", "query1.finance.yahoo.com")
    # How long to go on using an answer, and to wait after a failure
    CACHE_SECONDS = 60
    RETRY_SECONDS = 60

    def __init__(
        self,
        instruments: list[InstrumentConfig],
        benchmark: Optional[str] = None,
        clock=time.time,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.symbols = [i.symbol for i in instruments]
        self.benchmark = benchmark
        self.clock = clock
        self._client = httpx.Client(
            timeout=5, headers={"User-Agent": "Mozilla/5.0"}, transport=transport
        )
        self._lock = threading.Lock()
        # symbol: (when to ask again, the answer or the problem)
        self._cache: dict[str, tuple[float, tuple | PriceUnavailable]] = {}

    def _fetch(self, symbol: str) -> tuple[Quote, list[Bar]]:
        problem = "no answer"
        for host in self.HOSTS:
            try:
                response = self._client.get(
                    f"https://{host}/v8/finance/chart/{symbol.replace('.', '-')}",
                    params={"range": "1y", "interval": "1d"},
                )
            except httpx.HTTPError as e:
                problem = f"{type(e).__name__}: {e}"
                continue
            if response.status_code == 200:
                return self._read(symbol, response)
            problem = f"HTTP {response.status_code}"
            if response.status_code == 404:
                break
        raise PriceUnavailable(f"Yahoo has no price for {symbol} ({problem}).")

    def _read(self, symbol: str, response: httpx.Response) -> tuple[Quote, list[Bar]]:
        try:
            result = response.json()["chart"]["result"][0]
            meta = result["meta"]
            quote = Quote(
                float(meta["regularMarketPrice"]), float(meta["regularMarketTime"])
            )
            columns = result["indicators"]["quote"][0]
            rows = zip(
                result["timestamp"],
                *(columns[name] for name in ("open", "high", "low", "close")),
            )
            bars = [Bar(*map(float, row)) for row in rows if None not in row]
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise PriceUnavailable(
                f"Yahoo's answer for {symbol} can't be read ({type(e).__name__}: {e})."
            )
        if meta.get("currency") != "USD":
            raise PriceUnavailable(
                f"{symbol} is priced in {meta.get('currency')}, and the account is in USD."
            )
        if not (math.isfinite(quote.price) and quote.price > 0):
            raise PriceUnavailable(f"Yahoo's price for {symbol} is {quote.price}.")
        return quote, bars

    def _get(self, symbol: str) -> tuple[Quote, list[Bar]]:
        with self._lock:
            expires, answer = self._cache.get(symbol, (0, None))
            if self.clock() >= expires:
                try:
                    answer = self._fetch(symbol)
                    expires = self.clock() + self.CACHE_SECONDS
                except PriceUnavailable as e:
                    print(f"{e} Trying again in {self.RETRY_SECONDS} seconds.")
                    answer = e
                    expires = self.clock() + self.RETRY_SECONDS
                self._cache[symbol] = (expires, answer)
        if isinstance(answer, PriceUnavailable):
            raise PriceUnavailable(str(answer))
        return answer

    def quote(self, symbol: str) -> Quote:
        return self._get(symbol)[0]

    def daily(self, symbol: str) -> list[Bar]:
        now = self.clock()
        today = new_york_date(now)
        hours = session(today)
        finished = hours is None or now >= hours[1]
        # Yahoo's last bar is the current day, which is still changing
        return [
            bar
            for bar in self._get(symbol)[1]
            if new_york_date(bar.time) < today
            or (finished and new_york_date(bar.time) == today)
        ]

    def status(self) -> MarketStatus:
        return us_market_status(self.clock())
