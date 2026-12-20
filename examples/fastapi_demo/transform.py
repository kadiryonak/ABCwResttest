"""A second operation with its own nested branch targets."""

from src.instrumentation import instrument_branches


@instrument_branches
def transform(x):
    if x < 25:
        if x == 17:
            return x * 10
        return x + 1
    if x >= 80:
        return x - 10
    return x
