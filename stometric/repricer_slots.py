"""Locally installed WB repricer rules."""
from .repricer_dependency import rule


def __getattr__(name):
    if name not in ('SLOTS', 'BANDS', 'curve_min', 'orders_30', 'shares_of', 'measurement', 'due_plan', 'bands_of', 'band_for', 'quote_price'):
        raise AttributeError(name)
    return rule(name)
