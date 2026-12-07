"""Exact binary64 interval checks with explicit round-to-nearest uncertainty.

An accepted comparison means that it could hold for real operands represented
by the rounded floats. These bounds are numerical, not physical tolerance.
"""
import math
from fractions import Fraction

def _operands(start, end, limit):
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (start, end, limit)):
        raise ValueError('timestamps and limit must be finite real numbers')
    start, end, limit = map(float, (start, end, limit))
    if start < 0 or end <= start or limit <= 0:
        raise ValueError('timestamps must increase and limit be positive')
    exact = Fraction.from_float
    uncertainty = (exact(math.ulp(start)) + exact(math.ulp(end)) + exact(math.ulp(limit))) / 2
    bound = exact(limit)
    if uncertainty * 2 >= bound:
        raise ValueError('timestamp precision cannot resolve the requested interval')
    return exact(end) - exact(start), bound, uncertainty

def interval_within_limit(start, end, limit):
    """Whether the interval could be no greater than the given limit."""
    duration, bound, uncertainty = _operands(start, end, limit)
    return duration <= bound + uncertainty

def interval_at_least_minimum(start, end, minimum):
    """Whether the interval could be at least the requested minimum duration."""
    duration, bound, uncertainty = _operands(start, end, minimum)
    return duration + uncertainty >= bound
