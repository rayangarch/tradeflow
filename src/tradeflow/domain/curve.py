"""A single-currency zero-rate discount curve.

Simplification (documented in docs/pnl_methodology.md): one curve is used both to discount and
to project floating rates (single-curve framework, pre-2008 style). Zero rates are continuously
compounded, linearly interpolated in time, and extrapolated flat.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from tradeflow.domain.daycount import year_fraction
from tradeflow.domain.enums import DayCount


@dataclass
class ZeroCurve:
    as_of: date
    tenors: list[float]  # in years
    zero_rates: list[float]  # continuously compounded, decimals (0.03 = 3%)
    day_count: DayCount = DayCount.ACT_365F

    def __post_init__(self) -> None:
        if len(self.tenors) != len(self.zero_rates) or not self.tenors:
            raise ValueError("tenors and zero_rates must be non-empty and of equal length")
        pairs = sorted(zip(self.tenors, self.zero_rates, strict=True))
        self.tenors = [p[0] for p in pairs]
        self.zero_rates = [p[1] for p in pairs]

    @classmethod
    def from_points(cls, as_of: date, points: Mapping[str | float, float]) -> ZeroCurve:
        """Build from ``{"0.25": 0.031, "1": 0.029, ...}`` (tenor in years -> zero rate)."""
        tenors = [float(t) for t in points]
        return cls(as_of=as_of, tenors=tenors, zero_rates=[float(points[t]) for t in points])

    @classmethod
    def flat(cls, as_of: date, rate: float) -> ZeroCurve:
        return cls(as_of=as_of, tenors=[1.0], zero_rates=[rate])

    def time(self, d: date) -> float:
        return year_fraction(self.as_of, d, self.day_count)

    def zero_rate(self, t: float) -> float:
        if t <= self.tenors[0]:
            return self.zero_rates[0]
        if t >= self.tenors[-1]:
            return self.zero_rates[-1]
        i = bisect.bisect_left(self.tenors, t)
        t0, t1 = self.tenors[i - 1], self.tenors[i]
        r0, r1 = self.zero_rates[i - 1], self.zero_rates[i]
        return r0 + (r1 - r0) * (t - t0) / (t1 - t0)

    def discount_factor(self, d: date) -> float:
        t = self.time(d)
        if t <= 0:
            return 1.0
        return math.exp(-self.zero_rate(t) * t)

    def forward_rate(self, start: date, end: date, day_count: DayCount | str) -> float:
        """Simply-compounded forward rate for the accrual period [start, end]."""
        tau = year_fraction(start, end, day_count)
        if tau <= 0:
            raise ValueError("forward period must have positive length")
        return (self.discount_factor(start) / self.discount_factor(end) - 1.0) / tau
