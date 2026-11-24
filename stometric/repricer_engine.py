"""Locally installed WB repricer rules."""
from .repricer_dependency import rule


def __getattr__(name):
    if name not in ('calculate',):
        raise AttributeError(name)
    return rule(name)
