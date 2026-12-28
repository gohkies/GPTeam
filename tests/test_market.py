"""Market hours, real prices, news and company results, all without the internet"""

from datetime import date, datetime, timezone

import httpx
import pytest

from src.trading.analysis import average_true_range, describe, rsi, try_plan
from src.trading.config import InstrumentConfig
from src.trading.market import NEW_YORK, holidays, session, us_market_status
from src.trading.prices import Bar, PriceUnavailable, YahooFeed
from src.trading.sources import SourceUnavailable, read_news, read_results


def new_york(*when) -> float:
    return NEW_YORK.localize(datetime(*when)).timestamp()


def test_holidays_match_the_exchange():
    # From https://www.nyse.com/markets/hours-calendars
    published = {
        2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
        2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
    }
    for year, days in published.items():
        assert {f"{d:%m-%d}" for d in holidays(year)} == set(days.split())


def test_opening_hours():
    # Summer and winter time
    assert (
        session(date(2026, 7, 1))[0]
        == datetime(2026, 7, 1, 13, 30, tzinfo=timezone.utc).timestamp()
    )
    assert (
        session(date(2026, 12, 1))[0]
        == datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc).timestamp()
    )
    # Short days
    assert session(date(2026, 11, 27))[1] == new_york(2026, 11, 27, 13)
    assert session(date(2026, 12, 24))[1] == new_york(2026, 12, 24, 13)

    assert us_market_status(new_york(2026, 12, 23, 15, 59)).open
    evening = us_market_status(new_york(2026, 12, 24, 13))
    assert not evening.open and "Monday 28 December" in evening.description
    early = us_market_status(new_york(2026, 12, 28, 9, 29))
    assert early.next_open == new_york(2026, 12, 28, 9, 30)


NOW = new_york(2026, 12, 23, 11)


def chart(**meta):
    days = [new_york(2026, 12, d, 9, 30) for d in (18, 21, 22)] + [NOW - 5]
    columns = {
        "open": [100, None, 104, 106],
        "high": [103, None, 107, 109],
        "low": [99, None, 103, 105],
        "close": [102, None, 106, 108],
    }
    meta = {
        "currency": "USD",
        "regularMarketPrice": 108.5,
        "regularMarketTime": NOW - 5,
        **meta,
    }
    result = {"meta": meta, "timestamp": days, "indicators": {"quote": [columns]}}
    return {"chart": {"result": [result], "error": None}}


def yahoo(answer, clock=lambda: NOW):
    requests = []

    def handle(request):
        requests.append(request)
        return answer(request)

    transport = httpx.MockTransport(handle)
    feed = YahooFeed([InstrumentConfig(symbol="BRK.B")], "SPY", clock, transport)
    return feed, requests


def test_yahoo_prices_leave_out_gaps_and_the_unfinished_day():
    now = [NOW]
    feed, requests = yahoo(lambda r: httpx.Response(200, json=chart()), lambda: now[0])
    assert feed.quote("BRK.B") == (108.5, NOW - 5)
    assert [bar.close for bar in feed.daily("BRK.B")] == [102, 106]
    assert len(requests) == 1
    assert requests[0].url.path == "/v8/finance/chart/BRK-B"

    now[0] = new_york(2026, 12, 23, 16)
    assert [bar.close for bar in feed.daily("BRK.B")] == [102, 106, 108]
    assert len(requests) == 2


@pytest.mark.parametrize(
    "answer, problem",
    [
        (httpx.Response(429), "HTTP 429"),
        (httpx.Response(404, json={"chart": {"result": None}}), "HTTP 404"),
        (httpx.Response(200, text="<html>"), "can't be read"),
        (httpx.Response(200, json={"chart": {"result": None}}), "can't be read"),
        (httpx.Response(200, json=chart(regularMarketPrice=None)), "can't be read"),
        (httpx.Response(200, json=chart(regularMarketPrice=0)), "is 0"),
        (httpx.Response(200, json=chart(currency="GBp")), "in GBp"),
    ],
)
def test_yahoo_problems_mean_no_price(answer, problem):
    feed, requests = yahoo(lambda r: answer)
    for _ in range(3):
        with pytest.raises(PriceUnavailable, match=problem):
            feed.quote("BRK.B")
    # It tries both addresses at most, then leaves the service alone for a while
    assert len(requests) <= 2


def test_yahoo_uses_the_second_address_when_the_first_is_down():
    def answer(request):
        if request.url.host.startswith("query2"):
            raise httpx.ConnectError("down")
        return httpx.Response(200, json=chart())

    assert yahoo(answer)[0].quote("BRK.B").price == 108.5


def bars(closes):
    return [Bar(i, c, c + 1, c - 1, c) for i, c in enumerate(closes)]


def test_indicators():
    assert rsi(list(range(1, 40))) == 100
    assert rsi([5.0] * 40) == 50
    assert rsi([1, 2] * 20) == pytest.approx(50, abs=5)
    assert average_true_range(bars([10.0] * 30)) == 2
    # A gap counts as part of the day's range
    assert average_true_range(bars([10.0, 20.0] * 15)) == 11


def test_describe_works_with_a_short_history():
    feed, _ = yahoo(lambda r: httpx.Response(200, json=chart()))
    assert "only 2 days of history" in describe(feed, "BRK.B")


def test_plans_are_tried_on_past_moves():
    rising = [
        Bar(i, *(100 * 1.01**i * m for m in (0.99, 1.0, 0.99, 1.0))) for i in range(80)
    ]
    result = try_plan(rising, 100, 95, 105)
    assert (result.target, result.stop) == (1, 0)
    assert (result.past_target, result.past_stop) == (1, 0)
    assert result.average_r == pytest.approx(1)
    assert result.breakeven == pytest.approx(0.5)

    # Every day touches both levels, so every trade counts as stopped
    wild = [Bar(i, 100, 120, 80, 100) for i in range(80)]
    result = try_plan(wild, 100, 90, 110)
    assert (result.target, result.stop, result.average_r) == (0, 1, -1)

    # A day that opens far below the stop loses more than planned
    gaps = [
        Bar(i, 100 * 0.8**i, 100 * 0.8**i, 100 * 0.8**i, 100 * 0.8**i)
        for i in range(80)
    ]
    assert try_plan(gaps, 100, 90, 110).average_r == pytest.approx(-2)

    # Costs make the result worse
    costly = try_plan(rising, 100, 95, 105, cost_pct=0.01)
    assert costly.average_r < 1 and costly.breakeven > 0.5

    assert try_plan(rising[:50], 100, 95, 105) is None
    assert try_plan(rising, 100, 101, 105) is None


def test_news_is_recent_and_newest_first():
    def item(day, title):
        return f"<item><title>{title}</title><description>More &amp; more</description><pubDate>{day} Dec 2026 12:00:00 +0000</pubDate></item>"

    feed = f"<rss><channel>{item('01', 'Old')}{item('20', 'First')}{item('22', 'Second')}<item><title>No date</title></item></channel></rss>"
    assert read_news(feed, NOW) == [
        "2026-12-22: Second. More & more",
        "2026-12-20: First. More & more",
    ]
    for bad in ("not xml", '<!DOCTYPE x [<!ENTITY a "b">]><rss/>'):
        with pytest.raises(SourceUnavailable):
            read_news(bad, NOW)


def test_results_find_the_fourth_quarter_and_the_year_before():
    def fact(start, end, value, form="10-Q", filed="2026-11-01"):
        return dict(start=start, end=end, val=value, form=form, filed=filed)

    revenue = [
        fact("2025-01-01", "2025-03-31", 100e6),
        fact("2025-04-01", "2025-06-30", 110e6),
        fact("2025-01-01", "2025-06-30", 210e6),
        fact("2025-07-01", "2025-09-30", 120e6),
        fact("2025-01-01", "2025-12-31", 460e6, "10-K"),
        fact("2026-01-01", "2026-03-31", 1, filed="2026-04-01"),
        fact("2026-01-01", "2026-03-31", 150e6, filed="2026-10-01"),
    ]
    facts = {"us-gaap": {"Revenues": {"units": {"USD": revenue}}}}
    text = read_results({"entityName": "Example Inc.", "facts": facts})
    assert "quarter to 2026-03-31: 150 million (+50.0% on the year)" in text
    assert "quarter to 2025-12-31: 130 million" in text
    assert "210 million" not in text

    with pytest.raises(SourceUnavailable):
        read_results({"entityName": "Example Fund", "facts": {}})
