"""Measure persistent match-cache behaviour for one synthetic-safe ID pair.

The script prints only IDs, scores and timings - never profile/CV contents.
Run after applying migrations/2026-12-08_match_cache.sql to the target database.
"""

import argparse
import statistics
import sys
import time

import MODULE3
import matching


def timed(call):
    start = time.perf_counter()
    result = call()
    return result, (time.perf_counter() - start) * 1000.0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Benchmark one student's saved match against one vacancy."
    )
    parser.add_argument("--student-id", type=int, required=True)
    parser.add_argument("--vacancy-id", type=int, required=True)
    parser.add_argument("--repeat", type=int, default=5,
                        help="number of warm cache-hit measurements (default: 5)")
    args = parser.parse_args(argv)
    if args.repeat < 1 or args.repeat > 50:
        parser.error("--repeat must be between 1 and 50")

    student = matching.load_student(args.student_id)
    if not student:
        print("No student profile with that ID.", file=sys.stderr)
        return 1
    vacancies = matching.load_vacancies(
        [args.vacancy_id], published_only=False
    )
    if not vacancies:
        print("No available vacancy with that ID.", file=sys.stderr)
        return 1
    vacancy = vacancies[0]

    # Run the cache first: a hit should not instantiate SentenceTransformer.
    first, first_ms = timed(
        lambda: MODULE3.cached_compute_match(student, vacancy)
    )
    # An uncached score provides a rough scoring-only comparison. It is run
    # after the cache measurement so it cannot hide a cold BGE load on a hit.
    baseline, baseline_ms = timed(
        lambda: MODULE3.compute_match(student, vacancy)
    )

    warm_times = []
    warm_hits = 0
    for _ in range(args.repeat):
        result, elapsed = timed(
            lambda: MODULE3.cached_compute_match(student, vacancy)
        )
        warm_times.append(elapsed)
        warm_hits += bool(result.get("cache_hit"))

    print("Student ID: %d | Vacancy ID: %d" % (
        args.student_id, args.vacancy_id
    ))
    print("Match score: %.1f" % first["total_score"])
    print("First cached call: %.1f ms (%s)" % (
        first_ms, "cache hit" if first.get("cache_hit") else "cache miss"
    ))
    print("Uncached scoring call: %.1f ms" % baseline_ms)
    print("Warm cache calls: %d/%d hits" % (warm_hits, args.repeat))
    print("Warm cache median: %.1f ms" % statistics.median(warm_times))
    print("Warm cache mean: %.1f ms" % statistics.mean(warm_times))
    print("Note: this isolates matching/cache work, not full page rendering.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
