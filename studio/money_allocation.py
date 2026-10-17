"""Exact micro-USD allocation; stable channel IDs break equal-remainder ties."""
from decimal import Decimal,ROUND_FLOOR

from .cloud import _money


def allocate_usd(amount, weights):
    values={key:Decimal(str(value)) for key,value in weights.items()}
    if any(not value.is_finite() or value<0 for value in values.values()):
        raise ValueError('Allocation weights must be finite and nonnegative')
    total=sum(values.values(),Decimal(0))
    if not total:return {key:Decimal(0) for key in values}
    units=_money(amount)
    exact={key:Decimal(units)*value/total for key,value in values.items()}
    shares={key:int(value.to_integral_value(rounding=ROUND_FLOOR)) for key,value in exact.items()}
    remaining=units-sum(shares.values())
    order=sorted(exact,key=lambda key:(-(exact[key]-shares[key]),key))
    for key in order[:remaining]:shares[key]+=1
    return {key:Decimal(value)/1_000_000 for key,value in shares.items()}
