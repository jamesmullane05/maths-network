"""Bonus feature: hidden spot checks for the checker.

Exam boards slip already-marked scripts into an examiner's pile to see if they are marking properly.
We do the same: each checking job contains one extra question whose answer the network knows.
"""


def make_spot_check(rng) -> tuple[str, str]:
    """Return (question, answer). Numbers are random, so answers cannot be memorised."""
    n, m, k = rng.randint(3, 9), rng.randint(11, 29), rng.randint(2, 6)
    return rng.choice([
        (f"A shop packs {m} pencils in each box. How many pencils are in {n} boxes?", str(m * n)),
        (f"Riya has {m * k} stickers and shares them equally among {k} friends. How many does each friend get?", str(m)),
        (f"A rectangular garden is {m} m long and {n} m wide. What is its area in square metres?", str(m * n)),
        (f"A bus has {m + n} passengers. {n} get off at a stop. How many passengers are left?", str(m)),
        (f"What is 1/{k} of {m * k}?", str(m)),
    ])
