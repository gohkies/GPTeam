from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class InstrumentConfig(BaseModel):
    symbol: str
    # These two only shape the made-up prices
    start_price: float = Field(default=100, gt=0)
    volatility: float = Field(default=0.05, gt=0, lt=1)


class RiskLimits(BaseModel):
    # What one trade may lose if it is closed at its stop, as a share of the
    # portfolio. This decides how many shares are bought.
    max_loss_per_trade_pct: float = Field(default=0.01, gt=0, le=1)
    # What a trade must stand to gain at its target, after costs, for each 1 it
    # stands to lose at its stop
    min_reward_risk: float = Field(default=1.5, ge=0)
    # Largest share of the portfolio's value that one instrument may take up
    max_position_pct: float = Field(default=0.25, gt=0, le=1)
    # Largest share of the portfolio's value that may be invested at once
    max_invested_pct: float = Field(default=0.8, gt=0, le=1)
    # Buying stops for the day once the portfolio has lost this share. The planned
    # losses of the day's buys may not add up to more than this either.
    max_daily_loss_pct: float = Field(default=0.03, gt=0, le=1)
    max_buys_per_day: int = Field(default=3, ge=0)
    # A buy needs research that rated the stock a buy at most this long ago. 0
    # turns the rule off.
    research_max_age_minutes: float = Field(default=240, ge=0)
    # A proposal that is not decided in this time can no longer be approved
    proposal_expiry_minutes: float = Field(default=30, gt=0)
    # Nothing is traded on a price older than this
    max_quote_age_minutes: float = Field(default=15, gt=0)
    # No buying this soon after the market opens or before it closes
    no_buying_after_open_minutes: float = Field(default=15, ge=0)
    no_buying_before_close_minutes: float = Field(default=30, ge=0)


class TradingConfig(BaseModel):
    # yahoo: real US stock prices. simulated: made-up prices, at any hour.
    prices: Literal["yahoo", "simulated"] = "yahoo"
    starting_cash: float = Field(default=100_000, gt=0)
    # Charged on every simulated trade, as a fraction of its value
    fee_pct: float = Field(default=0.001, ge=0, lt=1)
    # How much worse than the quoted price a simulated trade fills
    slippage_pct: float = Field(default=0.0005, ge=0, lt=1)
    # What each trade's result is compared with. Only used with real prices.
    benchmark: Optional[str] = "SPY"
    instruments: list[InstrumentConfig] = Field(min_length=1)
    limits: RiskLimits = RiskLimits()

    @model_validator(mode="after")
    def symbols_are_unique(self):
        for instrument in self.instruments:
            instrument.symbol = instrument.symbol.strip().upper()
        symbols = [i.symbol for i in self.instruments]
        if len(set(symbols)) != len(symbols):
            raise ValueError("Each trading instrument needs its own symbol")
        if self.benchmark:
            self.benchmark = self.benchmark.strip().upper()
        return self
