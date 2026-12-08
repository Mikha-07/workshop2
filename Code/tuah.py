"""Convert the externally calculated TUAH Index star band to match points.

LI-Match never calculates TUAH. Students report the total calculated by the
university's TUAH system. The official star bands are used as a discrete
matching contribution: 0 stars=0, 1=20, 2=40, 3=60, 4=80, 5=100.
"""

import math


def star_rating(reported_score):
    """Return the official 0-5 star band for a non-negative TUAH total.

    Published bands: 81-100 (1), 101-200 (2), 201-300 (3),
    301-400 (4), and above 400 (5). Scores below 81 have no star.
    """
    if reported_score is None:
        return None
    value = float(reported_score)
    if not math.isfinite(value) or value < 0:
        raise ValueError("TUAH score must be a finite non-negative number")
    if value < 81:
        return 0
    if value <= 100:
        return 1
    if value <= 200:
        return 2
    if value <= 300:
        return 3
    if value <= 400:
        return 4
    return 5


def matching_score(reported_score):
    """Return the star-based 0-100 matching contribution, or None if missing."""
    stars = star_rating(reported_score)
    return None if stars is None else float(stars * 20)
