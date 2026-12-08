"""Convert the externally calculated TUAH Index star band to match points.

LI-Match never calculates TUAH. Students report the total calculated by the
university's TUAH system. The official star bands are used as a discrete
matching contribution: 0 stars=0, 1=20, 2=40, 3=60, 4=80, 5=100.

Source of the bands: UTeM HEPA, *Menjuarai Khidmat Insani, Mengundang
Kesejahteraan* (2023), "Indeks TUAH", printed pages 14-15 -
https://hep.utem.edu.my/wp-content/uploads/Tuah-2023_SF-2.pdf

The bands below are the only part of the Index LI-Match uses. The handbook
also prints the six indicators (E1-E6) that build the total and the competency
levels for the total; LI-Match does not reproduce either, because the student's
total is calculated outside the system. ``BANDS`` and ``worked_examples()``
are what the pages render, so the explanation a person reads cannot drift from
the mapping the engine applies (a unit test checks both against
``star_rating``).
"""

import math


# The published star tiers. "min"/"max" are the whole-point ranges the
# handbook prints; any value above 400 is five stars, not only 401 and up.
BANDS = (
    {"stars": 0, "range": "below 81", "min": None, "max": 80, "contribution": 0},
    {"stars": 1, "range": "81 \u2013 100", "min": 81, "max": 100, "contribution": 20},
    {"stars": 2, "range": "101 \u2013 200", "min": 101, "max": 200, "contribution": 40},
    {"stars": 3, "range": "201 \u2013 300", "min": 201, "max": 300, "contribution": 60},
    {"stars": 4, "range": "301 \u2013 400", "min": 301, "max": 400, "contribution": 80},
    {"stars": 5, "range": "above 400", "min": 401, "max": None, "contribution": 100},
)

# Reported totals used by the worked examples on the pages: one below the
# first star, one in the middle, one in the upper bands.
EXAMPLE_TOTALS = (60, 185, 350)

# What the official weights would do with the same contribution. These are
# the "Balanced" and "TUAH Index" presets from options.PRIORITIES; a test
# asserts they still match, so the example cannot quote a stale weight.
BALANCED_WEIGHT = 0.25
TUAH_FIRST_WEIGHT = 0.45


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


def band_for(reported_score):
    """The BANDS entry a reported total falls in, or None when missing."""
    stars = star_rating(reported_score)
    if stars is None:
        return None
    return next(band for band in BANDS if band["stars"] == stars)


def worked_examples():
    """The three examples the pages print, computed by these same functions.

    Each one carries the reported total, its star band, the matching
    contribution, and what that contribution is worth to an overall score when
    the factor is weighted 25% (the Balanced preset) or 45% (the TUAH Index
    preset). The points are just contribution x weight, which is how
    MODULE3.combine adds a part to the total, so nothing here is invented: the
    totals are illustrations, the arithmetic is the engine's.
    """
    examples = []
    for reported in EXAMPLE_TOTALS:
        stars = star_rating(reported)
        contribution = matching_score(reported)
        examples.append({
            "reported": reported,
            "band": band_for(reported),
            "stars": stars,
            "contribution": contribution,
            "balanced_points": round(contribution * BALANCED_WEIGHT, 1),
            "tuah_first_points": round(contribution * TUAH_FIRST_WEIGHT, 1),
        })
    return examples
