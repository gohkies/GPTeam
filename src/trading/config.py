from pydantic import BaseModel, Field, model_validator


class InstrumentConfig(BaseModel):
    symbol: str
    start_price: float = Field(gt=0)
    # Rough size of the swings, as a fraction of the price
    volatility: float = Field(default=0.05, gt=0, lt=1)


class RiskLimits(BaseModel):
    # Largest share of the portfolio's value that one instrument may take up
    max_position_pct: float = Field(default=0.25, gt=0, le=1)
    # Largest share of the portfolio's value that may be invested at once
    max_invested_pct: float = Field(default=0.8, gt=0, le=1)
    # Buying stops for the day once the portfolio has lost this share
    max_daily_loss_pct: float = Field(default=0.03, gt=0, le=1)
    # A proposal that is not decided in this time can no longer be approved
    proposal_expiry_minutes: float = Field(default=30, gt=0)


class TradingConfig(BaseModel):
    starting_cash: float = Field(default=100_000, gt=0)
    # Charged on every simulated trade, as a fraction of its value
    fee_pct: float = Field(default=0.001, ge=0, lt=1)
    # How much worse than the quoted price a simulated trade fills
    slippage_pct: float = Field(default=0.0005, ge=0, lt=1)
    instruments: list[InstrumentConfig] = Field(min_length=1)
    limits: RiskLimits = RiskLimits()

    @model_validator(mode="after")
    def symbols_are_unique(self):
        for instrument in self.instruments:
            instrument.symbol = instrument.symbol.strip().upper()
        symbols = [i.symbol for i in self.instruments]
        if len(set(symbols)) != len(symbols):
            raise ValueError("Each trading instrument needs its own symbol")
        return self
