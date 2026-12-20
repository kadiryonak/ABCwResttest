"""Calculation rules called by the REST endpoint's main operation."""

from src.instrumentation import instrument_branches


@instrument_branches
def calculate_bonus(x):
    if x > 60:
        if x == 64:
            return 1600
    return 0
