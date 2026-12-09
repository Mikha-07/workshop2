"""Regression test: MODULE3 scores TUAH through an imported tuah module.

Issue #11: ``MODULE3.compute_match`` called ``tuah.matching_score(...)`` while
MODULE3 never imported ``tuah``, so the student home page (which renders
recommendation scores) died with ``NameError: name 'tuah' is not defined``.

Run from Code/: python test_tuah_import.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import MODULE3
import tuah

PASSED, FAILED = [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))


# The module the scoring code calls into must be reachable from MODULE3 itself,
# not only from a local import inside one function.
check("MODULE3 exposes the tuah module", hasattr(MODULE3, "tuah"),
      getattr(MODULE3, "tuah", None))
check("MODULE3.tuah is the real module",
      getattr(MODULE3, "tuah", None) is tuah)

# The exact call that raised NameError.
try:
    score = MODULE3.tuah.matching_score(185)
except NameError as error:
    score = None
    check("matching_score(185) does not raise NameError", False, error)
else:
    check("matching_score(185) does not raise NameError", True)
    # README: 101-200 points is the 2-star band, worth 40.
    check("185 points maps to 40 matching points", score == 40, score)

check("a missing score is unavailable, not zero",
      tuah.matching_score(None) is None, tuah.matching_score(None))

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
