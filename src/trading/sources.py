"""News and company results, for the research on real stocks.

Reading the results from the SEC's data is based on trader-analyst in
day-trader-skill (see THIRD_PARTY_NOTICES.md)."""

import asyncio
import os
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from xml.etree import ElementTree

import httpx

NEWS_URL = "https://feeds.finance.yahoo.com/rss/2.0/headline"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

NEWS_DAYS = 7
MAX_NEWS = 12

# Companies report the same figure under different names
FIGURES = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "RevenuesNetOfInterestExpense",
        "SalesRevenueNet",
    ),
    "net income": ("NetIncomeLoss", "ProfitLoss"),
    "diluted earnings per share": (
        "EarningsPerShareDiluted",
        "EarningsPerShareBasicAndDiluted",
    ),
}


class SourceUnavailable(Exception):
    """The information could not be read. The message says why."""


async def _get(
    url: str, headers: dict, params: Optional[dict] = None
) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=30, headers=headers) as client:
            response = await client.get(url, params=params)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"{type(e).__name__}: {e}")
    if response.status_code != 200:
        raise SourceUnavailable(f"HTTP {response.status_code}")
    return response


def read_news(xml: str, now: float) -> list[str]:
    """The headlines of the last week, newest first, each with its date"""
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise SourceUnavailable("the news feed has an unexpected format")
    try:
        items = ElementTree.fromstring(xml).iter("item")
    except ElementTree.ParseError as e:
        raise SourceUnavailable(f"the news feed can't be read: {e}")

    oldest = datetime.fromtimestamp(now, timezone.utc) - timedelta(days=NEWS_DAYS)
    news = []
    for item in items:
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
        except ValueError:
            continue
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        if published < oldest:
            continue
        title = " ".join((item.findtext("title") or "").split())
        summary = " ".join((item.findtext("description") or "").split())
        news.append((published, f"{published:%Y-%m-%d}: {title}. {summary[:300]}"))
    return [text for _, text in sorted(news, reverse=True)[:MAX_NEWS]]


async def get_news(symbol: str) -> list[str]:
    response = await _get(
        NEWS_URL,
        {"User-Agent": "Mozilla/5.0"},
        {"s": symbol.replace(".", "-"), "region": "US", "lang": "en-US"},
    )
    return read_news(response.text, time.time())


def _quarters(facts: list[dict]) -> dict[date, float]:
    """Three-month figures by the day the quarter ended. The latest filing wins.

    Companies don't report the fourth quarter by itself, so it is the year minus the
    other three. For earnings per share, that is slightly off."""
    quarters: dict[date, float] = {}
    years: list[tuple[date, date, float]] = []
    for fact in sorted(facts, key=lambda f: f["filed"]):
        if "start" not in fact or fact["form"].split("/")[0] not in ("10-Q", "10-K"):
            continue
        start, end = date.fromisoformat(fact["start"]), date.fromisoformat(fact["end"])
        days = (end - start).days
        if 80 <= days <= 100:
            quarters[end] = fact["val"]
        elif 350 <= days <= 380:
            years.append((start, end, fact["val"]))
    for start, end, value in years:
        others = [v for day, v in quarters.items() if start < day < end]
        if end not in quarters and len(others) == 3:
            quarters[end] = value - sum(others)
    return quarters


def read_results(company: dict, quarters: int = 5) -> str:
    """The latest quarters, each compared with the same quarter a year before"""
    lines = []
    for name, labels in FIGURES.items():
        figures: dict[date, float] = {}
        for label in labels:
            units = company["facts"].get("us-gaap", {}).get(label, {}).get("units", {})
            for day, value in _quarters(next(iter(units.values()), [])).items():
                figures.setdefault(day, value)
        parts = []
        for day in sorted(figures, reverse=True)[:quarters]:
            value = figures[day]
            text = (
                f"{value:,.2f}" if abs(value) < 1000 else f"{value / 1e6:,.0f} million"
            )
            before = next(
                (v for d, v in figures.items() if abs((day - d).days - 365) <= 10), None
            )
            if before:
                text += f" ({(value - before) / abs(before):+.1%} on the year)"
            parts.append(f"quarter to {day}: {text}")
        if parts:
            lines.append(f"{name}: " + "; ".join(parts))
    if not lines:
        raise SourceUnavailable("the SEC has no quarterly results for it")
    return (
        f"{company['entityName']}, from its SEC filings. Fourth quarters are worked out as the year minus the other three, so their earnings per share are approximate.\n"
        + "\n".join(lines)
    )


async def get_results(symbol: str) -> str:
    # The SEC refuses programs that don't say who runs them
    contact = os.getenv("SEC_USER_AGENT")
    if not contact:
        raise SourceUnavailable("SEC_USER_AGENT is not set in .env")
    headers = {"User-Agent": contact}
    tickers = (await _get(TICKERS_URL, headers)).json()
    ticker = symbol.replace(".", "-")
    cik = next((c["cik_str"] for c in tickers.values() if c["ticker"] == ticker), None)
    if cik is None:
        raise SourceUnavailable(f"the SEC lists no company as {symbol}")
    company = (await _get(FACTS_URL.format(cik=cik), headers)).json()
    # Some companies' files take a moment to go through
    return await asyncio.to_thread(read_results, company)
