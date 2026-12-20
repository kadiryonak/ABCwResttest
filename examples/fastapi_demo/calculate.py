from src.instrumentation import instrument_branches
from .rules import calculate_bonus


@instrument_branches
def calculate(x):
    result = 0
    if x == 50:
        result = 100
    if x == 75:
        result = 200
    if x > 90:
        result = 300
        if x == 95:
            result = 400

    for offset in range(x % 4):
        if x == 30 + offset:
            result += 500

    remaining = x
    while remaining > 0:
        if remaining == 60:
            result += 600
        remaining -= 1

    if x > 10 and x < 20:
        result += 700

    if 30 < x < 34:
        result += 800

    match x % 5:
        case 0:
            result += 900
        case 1 if x > 80:
            result += 1000
        case _:
            result += 1100

    try:
        if x == 40:
            raise ValueError("value path")
        if x == 41:
            raise TypeError("type path")
    except ValueError:
        result += 1200
    except TypeError:
        result += 1300
    else:
        result += 1400
    finally:
        result += 1500

    return result + calculate_bonus(x)


if __name__ == "__main__":
    print(calculate(12))
    print(calculate(50))
    print(calculate(75))
    print(calculate(91))
    print(calculate(95))
    print(calculate(30))
    print(calculate(60))
