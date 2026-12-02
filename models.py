from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


@dataclass
class Candle:
    time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class Zone:
    low: float
    high: float
    start_idx: int
    kind: str

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2.0


@dataclass
class Signal:
    side: str
    signal_idx: int
    entry_idx: int
    entry: float
    stop: float
    target: float
    rr: float
    score: int
    liquidity_level: float
    sweep_extreme: float
    fvg: Optional[Zone]
    order_block: Optional[Zone]
    reason: str
    displacement_ratio: float = 0.0
    premium_discount_ok: bool = False
    equal_liquidity: bool = False
    retrace_bars: int = 0
    quality_factors: Tuple[str, ...] = field(default_factory=tuple)
    historical_hit_rate: Optional[float] = None
    historical_sample: int = 0
    probability_scope: str = ""
    timeframe: str = "M15"
    context_text: str = ""
    regime: str = ""
    mtf_alignment: int = 0
    symbol: str = ""

    @property
    def grade(self) -> str:
        """Human-readable quality class. Score is a confluence score, not a probability."""
        if self.score >= 90:
            return "A+"
        if self.score >= 80:
            return "A"
        if self.score >= 70:
            return "B"
        if self.score >= 60:
            return "C"
        if self.score >= 50:
            return "WATCH"
        return "LOW"

    @property
    def quality_pct(self) -> int:
        return max(0, min(100, int(round(self.score))))

    @property
    def probability_text(self) -> str:
        if self.historical_hit_rate is None or self.historical_sample <= 0:
            return "н/д"
        return f"{self.historical_hit_rate:.0f}% (n={self.historical_sample})"


@dataclass
class MTFAnalysis:
    biases: Dict[str, str]
    consensus: str
    alignment: int
    regime: str
    volatility_ratio: float
    execution_tf: str
    context_text: str


@dataclass
class TradePlan:
    symbol: str
    side: str
    volume: float
    price: float
    stop: float
    target: float
    risk_amount: float
    estimated_margin: float
    quality: int
    historical_hit_rate: Optional[float]
    signal_key: str
    mode: str


@dataclass
class TradeResult:
    accepted: bool
    order: Optional[int]
    status: str
    message: str
    plan: Optional[TradePlan] = None
