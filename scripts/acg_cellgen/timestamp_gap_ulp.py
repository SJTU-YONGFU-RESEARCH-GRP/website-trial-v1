"""Bound sample intervals using binary64 timestamp rounding uncertainty.

Each timestamp and gap limit is assumed correctly rounded from a real value to
nearest binary64. Exact rational arithmetic prevents an additional rounding in
the comparison. This is not a physical sampling tolerance.
"""
import math
from fractions import Fraction

def interval_within_limit(start, end, limit):
    """Return whether the interval could be <= limit, or reject ambiguity in resolution."""
    if not all(isinstance(v, (int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (start,end,limit)):
        raise ValueError('timestamps and limit must be finite real numbers')
    start,end,limit=map(float,(start,end,limit))
    if start<0 or end<=start or limit<=0:
        raise ValueError('timestamps must increase and limit be positive')
    exact=lambda x:Fraction.from_float(x)
    allowance=(exact(math.ulp(start))+exact(math.ulp(end))+exact(math.ulp(limit)))/2
    bound=exact(limit)
    if allowance*2>=bound:
        raise ValueError('timestamp precision cannot resolve the requested sampling limit')
    return exact(end)-exact(start)<=bound+allowance
