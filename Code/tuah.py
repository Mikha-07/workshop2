"""Utilities for using a student-reported TUAH Index in matching.

LI-Match does not calculate the UTeM TUAH Index. Students enter the score
calculated by the university's process. This module only converts that
reported value to the match engine's 0-100 scale.
"""

import math

MATCHING_REFERENCE_SCORE = 400.0


def matching_score(reported_score, reference_score=MATCHING_REFERENCE_SCORE):
    """Return a 0-100 matching contribution, or None when no score was reported.

    The five-star TUAH band begins above 400 points. 400 is therefore used as
    the reference ceiling; higher reported scores retain their original value
    on the profile but cannot contribute more than 100 to matching.
    """
    if reported_score is None:
        return None
    value = float(reported_score)
    ceiling = float(reference_score)
    if not math.isfinite(value) or value < 0:
        raise ValueError("TUAH score must be a finite non-negative number")
    if ceiling <= 0:
        raise ValueError("reference score must be positive")
    return min(100.0, value / ceiling * 100.0)
