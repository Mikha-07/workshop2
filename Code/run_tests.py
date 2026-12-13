"""Run every LI-Match test suite in one go.

Each suite is a standalone script that creates its own throwaway accounts and
cleans up after itself, so they run one after another instead of in parallel:
the database is remote and its connection budget is small.

    cd Code
    python run_tests.py               # every suite
    python run_tests.py cv schema     # only suites whose name matches

Exit status is 0 only when every suite passed.
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PYTHON = sys.executable

# (name, command) in the order they should run: cheap and offline first.
SUITES = [
    ("schema", [PYTHON, "-u", "schema_check.py"]),
    ("schema-check", [PYTHON, "-u", "_schema_check_test.py"]),
    ("ui-links", [PYTHON, "-u", "_ui_link_check.py"]),
    ("tuah", [PYTHON, "-u", "-m", "unittest", "test_tuah"]),
    ("tuah-import", [PYTHON, "-u", "test_tuah_import.py"]),
    ("skillmatch", [PYTHON, "-u", "test_skillmatch_context.py"]),
    ("programme", [PYTHON, "-u", "test_programmematch.py"]),
    ("programme-intelligence", [PYTHON, "-u", "test_programme_intelligence.py"]),
    ("match-cache", [PYTHON, "-u", "-m", "unittest",
                     "test_match_cache", "test_committee_assignment",
                     "test_cv_evidence"]),
    ("admin-facts", [PYTHON, "-u", "_admin_facts_check.py"]),
    ("cv-intelligence", [PYTHON, "-u", "_cv_intelligence_test.py"]),
    ("cv-profile", [PYTHON, "-u", "_cv_profile_test.py"]),
    ("cv-reliability", [PYTHON, "-u", "_cv_reliability_test.py"]),
    ("student-flow", [PYTHON, "-u", "_student_flow_test.py"]),
    ("password-policy", [PYTHON, "-u", "_password_policy_test.py"]),
    ("group2", [PYTHON, "-u", "_group2_test.py"]),
    ("employer-access", [PYTHON, "-u", "_employer_access_test.py"]),
    ("interview-offer", [PYTHON, "-u", "_interview_offer_test.py"]),
    ("withdraw", [PYTHON, "-u", "_withdraw_test.py"]),
    ("pages", [PYTHON, "-u", "_page_crawl.py"]),
    ("training", [PYTHON, "-u", "-m", "unittest", "discover",
                  "-p", "test_*.py", "-s", "../training", "-t", "../training"]),
]


def main(argv):
    wanted = [name for name in argv if not name.startswith("-")]
    selected = [
        (name, command) for name, command in SUITES
        if not wanted or any(word in name for word in wanted)
    ]
    if not selected:
        print("No suite matches:", ", ".join(wanted))
        return 2

    results = []
    for name, command in selected:
        print("\n=== %s ===" % name, flush=True)
        started = time.time()
        result = subprocess.run(command, cwd=HERE)
        elapsed = time.time() - started
        ok = result.returncode == 0
        results.append((name, ok, elapsed))
        print("--- %s: %s in %.0fs ---"
              % (name, "passed" if ok else "FAILED", elapsed), flush=True)

    print("\n=== summary ===")
    for name, ok, elapsed in results:
        print("  %-24s %-7s %5.0fs" % (name, "ok" if ok else "FAIL", elapsed))
    failed = [name for name, ok, _ in results if not ok]
    print("\n%d/%d suites passed" % (len(results) - len(failed), len(results)))
    if failed:
        print("failed:", ", ".join(failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
