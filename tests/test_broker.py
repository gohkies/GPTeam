import threading

import pytest

from src.trading.broker import PaperBroker, TradeRefused
from src.trading.config import InstrumentConfig, TradingConfig
from src.trading.prices import SimulatedFeed

DAY = 24 * 60 * 60


class FixedFeed:
    description = "test prices"

    def __init__(self, **prices):
        self.prices = prices
        self.symbols = list(prices)

    def price(self, symbol):
        return self.prices[symbol]


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def feed():
    return FixedFeed(AAA=100.0, BBB=50.0)


@pytest.fixture
def broker(tmp_path, feed, clock):
    config = TradingConfig(
        starting_cash=10_000,
        fee_pct=0.01,
        slippage_pct=0,
        instruments=[
            InstrumentConfig(symbol="AAA", start_price=100),
            InstrumentConfig(symbol="BBB", start_price=50),
        ],
        limits={
            "max_position_pct": 0.5,
            "max_invested_pct": 0.8,
            "max_daily_loss_pct": 0.1,
        },
    )
    return PaperBroker(config, feed, str(tmp_path / "account.db"), clock)


def trade(broker, symbol, side, quantity):
    proposal = broker.propose(symbol, side, quantity, "test", "Theo")
    return broker.review(proposal, True, "ok", "Iris")


def test_buy_then_sell_accounts_for_fees(broker, feed):
    assert trade(broker, "AAA", "buy", 10)["status"] == "filled"
    account = broker.portfolio()
    assert account["cash"] == pytest.approx(10_000 - 1_000 - 10)
    assert account["value"] == pytest.approx(9_990)

    feed.prices["AAA"] = 120
    trade(broker, "AAA", "sell", 10)
    account = broker.portfolio()
    assert account["positions"] == []
    assert account["cash"] == pytest.approx(8_990 + 1_200 - 12)


def test_average_cost_covers_both_buys(broker, feed):
    trade(broker, "AAA", "buy", 10)
    feed.prices["AAA"] = 110
    trade(broker, "AAA", "buy", 10)
    assert broker.portfolio()["positions"][0]["average_cost"] == pytest.approx(105)


def test_slippage_is_always_against_you(broker):
    broker.config.slippage_pct = 0.01
    assert trade(broker, "AAA", "buy", 10)["fill_price"] == pytest.approx(101)
    assert trade(broker, "AAA", "sell", 5)["fill_price"] == pytest.approx(99)


def test_a_proposal_alone_trades_nothing(broker):
    broker.propose("AAA", "buy", 10, "test", "Theo")
    assert broker.portfolio()["cash"] == 10_000


def test_rejected_proposal_trades_nothing_and_stays_rejected(broker):
    proposal = broker.propose("AAA", "buy", 10, "test", "Theo")
    assert broker.review(proposal, False, "no", "Iris")["status"] == "rejected"
    with pytest.raises(TradeRefused, match="already rejected"):
        broker.review(proposal, True, "yes", "Iris")
    assert broker.portfolio()["positions"] == []


def test_nobody_approves_their_own_proposal(broker):
    proposal = broker.propose("AAA", "buy", 10, "test", "Theo")
    with pytest.raises(TradeRefused, match="your own"):
        broker.review(proposal, True, "ok", "Theo")


@pytest.mark.parametrize(
    "symbol, side, quantity, message",
    [
        ("AAA", "buy", 51, "in AAA. The limit is 50.0%"),
        ("AAA", "buy", 1000, "in cash"),
        ("AAA", "sell", 1, "Short selling"),
        ("ZZZ", "buy", 1, "can't be traded"),
        ("AAA", "hold", 1, "buy or sell"),
        ("AAA", "buy", 0, "more than zero"),
        ("AAA", "buy", -5, "more than zero"),
        ("AAA", "buy", float("nan"), "more than zero"),
        ("AAA", "buy", float("inf"), "more than zero"),
    ],
)
def test_limits_refuse_proposals(broker, symbol, side, quantity, message):
    with pytest.raises(TradeRefused, match=message):
        broker.propose(symbol, side, quantity, "test", "Theo")


def test_total_invested_is_limited(broker):
    trade(broker, "AAA", "buy", 45)
    with pytest.raises(TradeRefused, match="invested"):
        broker.propose("BBB", "buy", 80, "test", "Theo")


def test_limits_are_checked_again_on_approval(broker, feed):
    proposal = broker.propose("AAA", "buy", 45, "test", "Theo")
    feed.prices["AAA"] = 130
    result = broker.review(proposal, True, "ok", "Iris")
    assert result["status"] == "refused"
    assert "limit" in result["review_note"]
    assert broker.portfolio()["cash"] == 10_000


def test_daily_loss_stops_buying_but_not_selling(broker, feed, clock):
    trade(broker, "AAA", "buy", 45)
    feed.prices["AAA"] = 70
    with pytest.raises(TradeRefused, match="Buying is stopped"):
        broker.propose("BBB", "buy", 1, "test", "Theo")
    assert trade(broker, "AAA", "sell", 5)["status"] == "filled"

    clock.now += DAY
    assert trade(broker, "BBB", "buy", 1)["status"] == "filled"


def test_old_proposals_expire(broker, clock):
    proposal = broker.propose("AAA", "buy", 10, "test", "Theo")
    clock.now += 31 * 60
    with pytest.raises(TradeRefused, match="already expired"):
        broker.review(proposal, True, "ok", "Iris")


def test_one_pending_proposal_per_symbol_and_side(broker):
    broker.propose("AAA", "buy", 10, "test", "Theo")
    with pytest.raises(TradeRefused, match="still waiting"):
        broker.propose("AAA", "buy", 10, "test", "Theo")


def test_a_proposal_fills_once_when_approved_twice_at_once(broker):
    proposal = broker.propose("AAA", "buy", 10, "test", "Theo")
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
    trade(broker, "AAA", "buy", 10)
    reopened = PaperBroker(broker.config, feed, broker.path, clock)
    assert reopened.portfolio() == broker.portfolio()


def test_simulated_prices_agree_between_processes_and_move(clock):
    instruments = [InstrumentConfig(symbol="abc", start_price=100, volatility=0.05)]
    TradingConfig(instruments=instruments)  # makes the symbol upper case
    first, second = SimulatedFeed(instruments, clock), SimulatedFeed(instruments, clock)
    history = first.history("ABC", 500)
    assert history == second.history("ABC", 500)
    assert history[-1] == first.price("ABC")
    assert len(set(history)) > 400
    assert all(85 < price < 118 for price in history)
