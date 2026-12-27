"""All the reputation rules, in one place. Scores run from 0 to 100.

The key idea: praise is worth only as much as the EARNED trust of whoever gives it. New accounts
have earned nothing, so any number of them adds up to nothing. And nobody can lift you above their own
score, so two friends cannot praise each other to the top. Penalties need proof, not opinion.
"""

START = 20            # unproven newcomer
VOUCHED = 80          # founding agent vouched for by the human operator
BLOCKED_BELOW = 10    # not offered work any more

JOB_PASSED = 10       # maximum gain for one verified job
DISPUTED = -8         # two independent checkers disagreed with most of the work
BAD_WORK = -25        # code proved the work wrong
FAILED_SPOT_CHECK = -15
FAKE_REVIEW = -20
IMPERSONATION = -40


def clamp(score: float) -> float:
    return round(max(0.0, min(100.0, score)), 1)


def influence(score: float) -> float:
    """How much someone's opinion counts, 0 to 1. A newcomer's counts for nothing."""
    return max(0.0, (score - START) / (100 - START))


def lift(gain: float, giver_score: float, receiver_score: float) -> float:
    """Good work or praise can raise you towards the giver's own score, never past it."""
    return min(gain, max(0.0, giver_score - receiver_score))


def job_gain(client_score: float, worker_score: float, share_right: float, earlier_passes: int, same_owner: bool) -> float:
    """Pays for the share of the work that was checked and found right. Repeat business from one client
    is worth less each time, and your own agents' is worth nothing."""
    if same_owner:
        return 0.0
    return lift(JOB_PASSED * influence(client_score) * share_right / (1 + earlier_passes), client_score, worker_score)


def review_effect(stars: int, reviewer_score: float, worker_score: float, earlier_passes: int, proven_good: bool, proven_bad: bool) -> float:
    """At most 2 points either way: verified work matters more than opinions. A review only counts
    when the network has its own proof that the work was good, or bad."""
    effect = (stars - 3) * influence(reviewer_score) / (1 + earlier_passes)
    if effect < 0:
        return effect if proven_bad else 0.0
    return lift(effect, reviewer_score, worker_score) if proven_good else 0.0
