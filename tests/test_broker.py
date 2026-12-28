import threading
from datetime import datetime

import pytest

import src.trading.broker as broker_module
from src.trading.broker import PaperBroker, TradeRefused
from src.trading.config import InstrumentConfig, TradingConfig
from src.trading.market import ALWAYS_OPEN, NEW_YORK, us_market_status
from src.trading.prices import Bar, PriceUnavailable, Quote, SimulatedFeed
from src.trading.research import track_record

DAY = 24 * 60 * 60


class FixedFeed:
    description = "test prices"
    benchmark = "SPY"
    real = False

    def __init__(self, clock, **prices):
        self.clock = clock
        self.prices = {"SPY": 500.0, **prices}
        self.symbols = list(prices)
        self.age = 0
        self.us_hours = False

    def quote(self, symbol):
        if symbol not in self.prices:
            raise PriceUnavailable(f"No price for {symbol}.")
        return Quote(self.prices[symbol], self.clock() - self.age)

    def daily(self, symbol):
        return [Bar(0, 100, 101, 99, 100)] * 80

    def status(self):
        return us_market_status(self.clock()) if self.us_hours else ALWAYS_OPEN


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def feed(clock):
    return FixedFeed(clock, AAA=100.0, BBB=50.0)


@pytest.fixture
def broker(tmp_path, monkeypatch, feed, clock):
    monkeypatch.setattr(broker_module, "STOP_FILE", str(tmp_path / "STOP_TRADING"))
    config = TradingConfig(
        starting_cash=10_000,
        fee_pct=0.01,
        slippage_pct=0,
        instruments=[InstrumentConfig(symbol="AAA"), InstrumentConfig(symbol="BBB")],
        limits={
            "max_loss_per_trade_pct": 0.05,
            "min_reward_risk": 1,
            "max_position_pct": 0.5,
            "max_invested_pct": 0.8,
            "max_daily_loss_pct": 0.1,
            "research_max_age_minutes": 0,
        },
    )
    return PaperBroker(config, feed, str(tmp_path / "account.db"), clock)


def propose_buy(broker, symbol="AAA", quantity=None, stop=None, target=None):
    price = broker.feed.prices[symbol]
    return broker.propose(
        symbol,
        "buy",
        "test",
        "Theo",
        quantity=quantity,
        stop=price * 0.9 if stop is None else stop,
        target=price * 1.3 if target is None else target,
    )


def buy(broker, *args, **plan):
    return broker.review(propose_buy(broker, *args, **plan)["id"], True, "ok", "Iris")


def sell(broker, symbol="AAA", quantity=None):
    proposal = broker.propose(symbol, "sell", "test", "Theo", quantity=quantity)
    return broker.review(proposal["id"], True, "ok", "Iris")


def test_buy_then_sell_accounts_for_fees(broker, feed):
    assert buy(broker, quantity=10)["status"] == "filled"
    account = broker.portfolio()
    assert account["cash"] == pytest.approx(10_000 - 1_000 - 10)
    assert account["value"] == pytest.approx(9_990)

    feed.prices["AAA"] = 120
    sell(broker)
    account = broker.portfolio()
    assert account["positions"] == []
    assert account["cash"] == pytest.approx(8_990 + 1_200 - 12)


def test_slippage_is_always_against_you(broker):
    broker.config.slippage_pct = 0.01
    assert buy(broker, quantity=10)["fill_price"] == pytest.approx(101)
    assert sell(broker, quantity=5)["fill_price"] == pytest.approx(99)


def test_size_comes_from_the_loss_at_the_stop(broker):
    # 101 paid and 89.10 kept a share, so 11.90 lost. 5% of 10,000 is 500.
    assert propose_buy(broker, stop=90)["quantity"] == 42
    # A tighter stop allows more shares, up to half the account in one stock
    assert propose_buy(broker, "BBB", stop=49, target=60)["quantity"] == 100


def test_more_than_the_limits_allow_is_refused(broker):
    with pytest.raises(TradeRefused, match="at most 42 AAA"):
        propose_buy(broker, quantity=43)


def test_a_proposal_alone_trades_nothing(broker):
    propose_buy(broker)
    assert broker.portfolio()["cash"] == 10_000


def test_rejected_proposal_trades_nothing_and_stays_rejected(broker):
    proposal = propose_buy(broker)["id"]
    assert broker.review(proposal, False, "no", "Iris")["status"] == "rejected"
    with pytest.raises(TradeRefused, match="already rejected"):
        broker.review(proposal, True, "yes", "Iris")
    assert broker.portfolio()["positions"] == []


def test_nobody_approves_their_own_proposal(broker):
    with pytest.raises(TradeRefused, match="your own"):
        broker.review(propose_buy(broker)["id"], True, "ok", "Theo")


@pytest.mark.parametrize(
    "order, message",
    [
        ({"symbol": "ZZZ"}, "can't be traded"),
        ({"side": "hold"}, "buy or sell"),
        ({"quantity": 0}, "more than zero"),
        ({"quantity": -5}, "more than zero"),
        ({"quantity": float("nan")}, "more than zero"),
        ({"quantity": float("inf")}, "more than zero"),
        ({"quantity": 1.5}, "whole shares"),
        ({"reason": " "}, "needs a reason"),
        ({"stop": None}, "needs a stop and a target"),
        ({"target": None}, "needs a stop and a target"),
        ({"stop": 100}, "stop must be below"),
        ({"stop": -1}, "stop must be below"),
        ({"stop": float("nan")}, "stop must be below"),
        ({"target": 99}, "target must be above"),
        ({"target": float("nan")}, "target must be above"),
        ({"target": float("inf")}, "target must be above"),
        # 10 up and 10 down looks even, but the fees make it worse than that
        ({"target": 110}, "0.66 to 1"),
        ({"side": "sell", "quantity": 1}, "Short selling"),
        ({"side": "sell"}, "You hold no AAA"),
    ],
)
def test_bad_proposals_are_refused(broker, order, message):
    good = {"symbol": "AAA", "side": "buy", "reason": "test", "stop": 90, "target": 130}
    with pytest.raises(TradeRefused, match=message):
        broker.propose(**{**good, **order}, proposed_by="Theo")
    assert broker.proposals() == []


def test_total_invested_is_limited(broker):
    buy(broker, stop=98)
    assert broker.portfolio()["positions"][0]["value"] == 5_000
    # 80% of 9,950 is 7,960, which leaves 2,960 for BBB
    assert propose_buy(broker, "BBB", stop=49, target=60)["quantity"] == 59


def test_a_position_keeps_its_plan(broker):
    buy(broker, quantity=1)
    with pytest.raises(TradeRefused, match="already hold"):
        propose_buy(broker)


def test_limits_are_checked_again_on_approval(broker, feed):
    first, second = propose_buy(broker)["id"], propose_buy(broker, "BBB")["id"]

    # Further from the stop, each share risks more, so fewer are bought
    feed.prices["AAA"] = 105
    result = broker.review(first, True, "ok", "Iris")
    assert (result["status"], result["quantity"]) == ("filled", 29)

    feed.prices["BBB"] = 70
    result = broker.review(second, True, "ok", "Iris")
    assert result["status"] == "refused"
    assert "target must be above" in result["review_note"]


def test_daily_loss_stops_buying_but_not_selling(broker, feed, clock):
    buy(broker, quantity=42)
    feed.prices["AAA"] = 70
    with pytest.raises(TradeRefused, match="Buying is stopped"):
        propose_buy(broker, "BBB")
    assert sell(broker)["status"] == "filled"

    clock.now += DAY
    assert buy(broker, "BBB")["status"] == "filled"


def test_planned_losses_and_buys_add_up_over_the_day(broker, clock):
    broker.limits.max_daily_loss_pct = 0.06
    buy(broker)
    sell(broker)
    # The first buy risked about 500 of the 600 allowed
    assert buy(broker)["quantity"] == 7
    sell(broker)
    with pytest.raises(TradeRefused, match="planned losses"):
        propose_buy(broker)

    broker.limits.max_buys_per_day = 2
    with pytest.raises(TradeRefused, match="2 buys today"):
        propose_buy(broker)
    clock.now += DAY
    assert buy(broker)["status"] == "filled"


def test_the_stop_file_blocks_buying_only(broker):
    buy(broker, quantity=1)
    with open(broker_module.STOP_FILE, "w"):
        pass
    with pytest.raises(TradeRefused, match="switched off"):
        propose_buy(broker, "BBB")
    assert sell(broker)["status"] == "filled"


def test_nothing_trades_on_a_missing_or_old_price(broker, feed):
    buy(broker, quantity=10)
    feed.age = 16 * 60
    feed.prices["AAA"] = 50
    with pytest.raises(TradeRefused, match="16 minutes old"):
        propose_buy(broker, "BBB")
    assert broker.close_finished() == []
    broker.portfolio()

    del feed.prices["AAA"]
    with pytest.raises(TradeRefused, match="no price for AAA"):
        broker.propose("AAA", "sell", "test", "Theo")
    position = broker.portfolio()["positions"][0]
    assert position["price_is_old"] and position["price"] == 50


def test_market_hours(broker, feed, clock):
    feed.us_hours = True

    def at(hour, minute, day=14):
        when = NEW_YORK.localize(datetime(2027, 1, day, hour, minute))
        clock.now = when.timestamp()

    at(9, 40)
    with pytest.raises(TradeRefused, match="first 15 minutes"):
        propose_buy(broker)
    at(9, 45)
    assert buy(broker)["status"] == "filled"
    at(15, 31)
    with pytest.raises(TradeRefused, match="last 30 minutes"):
        propose_buy(broker, "BBB")
    # Selling is fine until the close
    assert sell(broker, quantity=1)["status"] == "filled"

    at(16, 0)
    feed.prices["AAA"] = 50
    with pytest.raises(TradeRefused, match="closed until Friday 15 January"):
        broker.propose("AAA", "sell", "test", "Theo")
    assert broker.close_finished() == []
    at(9, 30, day=15)
    assert len(broker.close_finished()) == 1


def test_a_buy_needs_recent_research_that_says_buy(broker, clock):
    broker.limits.research_max_age_minutes = 60
    with pytest.raises(TradeRefused, match="no research"):
        propose_buy(broker)
    broker.save_research("AAA", "hold", "mixed", "report")
    with pytest.raises(TradeRefused, match="a hold, not a buy"):
        propose_buy(broker)
    broker.save_research("AAA", "buy", "good", "report")
    broker.save_research("BBB", "sell", "bad", "report")
    assert propose_buy(broker)["status"] == "pending"

    clock.now += 61 * 60
    with pytest.raises(TradeRefused, match="no research"):
        propose_buy(broker)


@pytest.mark.parametrize(
    "price, sold_at, why",
    [(90, 90, "stop"), (80, 80, "stop"), (130, 130, "target"), (91, None, None)],
)
def test_stops_and_targets_close_positions(broker, feed, price, sold_at, why):
    buy(broker, quantity=10)
    feed.prices["AAA"] = price
    closed = broker.close_finished()
    if sold_at is None:
        assert closed == []
        return
    assert why in closed[0]["closed_by"]
    # A price that jumped past the stop loses more than planned
    assert closed[0]["profit"] == pytest.approx(10 * (sold_at * 0.99 - 101))
    assert broker.portfolio()["positions"] == []
    assert broker.close_finished() == []


def test_results_are_kept_and_compared_with_the_market(broker, feed, clock):
    broker.save_research("AAA", "buy", "it was calm", "report")
    buy(broker, quantity=10)
    clock.now += 3 * DAY
    feed.prices.update(AAA=120, SPY=510)
    sell(broker, quantity=4)
    assert broker.trades() == []
    feed.prices["AAA"] = 110
    sell(broker)

    trade = broker.trades()[0]
    profit = (4 * 120 + 6 * 110) * 0.99 - 1010
    assert trade["profit"] == pytest.approx(profit)
    assert trade["r"] == pytest.approx(profit / 119)
    assert trade["benchmark_pct"] == pytest.approx(0.02)
    broker.save_lesson(trade["id"], "Patience paid.")

    record = track_record(broker, "AAA")
    assert "3 days ago rated AAA a buy at 100.00. It has moved +10.0%" in record
    assert "SPY +2.0%" in record and "SPY moved +2.0%" in record
    assert "Patience paid." in record and "too few to tell" in record
    assert "Patience paid." in track_record(broker, "BBB")


def test_old_proposals_expire(broker, clock):
    proposal = propose_buy(broker)["id"]
    clock.now += 31 * 60
    with pytest.raises(TradeRefused, match="already expired"):
        broker.review(proposal, True, "ok", "Iris")


def test_one_pending_proposal_per_symbol_and_side(broker):
    propose_buy(broker)
    with pytest.raises(TradeRefused, match="still waiting"):
        propose_buy(broker)


def test_a_proposal_fills_once_when_approved_twice_at_once(broker):
    proposal = propose_buy(broker, quantity=10)["id"]
    outcomes = []

    def approve():
        try:
            outcomes.append(broker.review(proposal, True, "ok", "Iris")["status"])
        except TradeRefused:
            outcomes.append("too late")

    threads = [threading.Thread(target=approve) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(outcomes) == ["filled"] + ["too late"] * 4
    assert broker.portfolio()["positions"][0]["quantity"] == 10


def test_account_survives_a_restart(broker, feed, clock):
    buy(broker)
    reopened = PaperBroker(broker.config, feed, broker.path, clock)
    assert reopened.portfolio() == broker.portfolio()


def test_simulated_prices_agree_between_processes_and_move(clock):
    instruments = [InstrumentConfig(symbol="abc", start_price=100, volatility=0.05)]
    TradingConfig(instruments=instruments)  # makes the symbol upper case
    first, second = SimulatedFeed(instruments, clock), SimulatedFeed(instruments, clock)
    prices = []
    for _ in range(500):
        clock.now += 60
        assert first.quote("ABC") == second.quote("ABC")
        prices.append(first.quote("ABC").price)
    assert len(set(prices)) > 400
    assert all(85 < price < 118 for price in prices)

    bars = first.daily("ABC")
    assert bars == second.daily("ABC") and len(bars) == 120
    assert all(b.low <= min(b.open, b.close) for b in bars)
    assert all(b.high >= max(b.open, b.close) for b in bars)
