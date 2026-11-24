"""Load only offline rules assembled by the operator of this installation."""
from importlib import import_module
from fastapi import HTTPException


def rule(name):
    try:
        rules = import_module('stometric._repricer_rules')
    except ModuleNotFoundError as error:
        if error.name != 'stometric._repricer_rules':
            raise
        raise HTTPException(503, 'Для расчёта репрайсера установите правила по инструкции docs/REPRICER.md.') from None
    return getattr(rules, name)
