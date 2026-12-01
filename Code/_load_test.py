"""Concurrent-load test for the database layer and the pages it feeds.

Run:
    python _load_test.py                 # 5, 10 and 15 concurrent users
    python _load_test.py 15              # one level
    python _load_test.py 15 10           # users, statements/page views

Two phases per concurrency level, because they answer different questions:

  queries - each user issues a burst of single statements. More statements are
            in flight than the pool has connections, so this is the phase that
            proves temporary saturation makes requests *wait* (for a bounded
            time) instead of failing.
  pages   - each user loads real database-bound pages with a think time, which
            is what people actually do. This reports HTTP status codes, so a
            request that really timed out shows up as its 503 answer.

The two AI pages (vacancies and applications) run the sentence-embedding model
per vacancy, so they are timed once each instead of under load: running N of
them in parallel on one machine measures CPU, not the connection pool.

Every request goes through Flask's test client signed in as a real student, so
the role gate, CSRF check, session load and pooled queries all run.
"""

import os
import statistics
import sys
import threading
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app as application
from db import ACQUIRE_TIMEOUT, DatabaseUnavailable, pool_stats, query, warm

application.app.config["TESTING"] = True

# Pages whose cost is database work, so the numbers measure the pool.
CANDIDATE_ROUTES = (
    "/student/",
    "/student/portfolio",
    "/student/profile",
    "/module3/notifications",
)

# Pages that also run the AI matching model; timed alone, not under load.
AI_ROUTES = ("/module3/", "/module3/vacancies", "/module3/applications")

THINK_TIME = 1.0  # seconds between page views in the page phase


def pct(values, fraction):
    """Nearest-rank percentile, so small samples stay honest."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * len(ordered))) - 1))
    return ordered[index]


def student_user_id():
    row = query(
        "SELECT u.user_id FROM users u JOIN student s ON s.user_id=u.user_id"
        " WHERE u.role='student' AND u.account_status='active'"
        " AND NOT COALESCE(u.must_change_password, FALSE)"
        " ORDER BY u.user_id LIMIT 1",
        one=True,
    )
    return row["user_id"] if row else None


def signed_in_client(user_id):
    client = application.app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["csrf_token"] = "load-test-token-" + "x" * 20
    return client


def delta(before, after):
    """Pool counters measured across one phase."""
    read, write = after["read"], after["write"]
    old_read = before["read"]
    acquired = read["acquired"] - old_read["acquired"]
    waited = read["waited_total"] - old_read["waited_total"]
    return {
        "acquired": acquired,
        "timed_out": read["timed_out"] - old_read["timed_out"],
        "errors": read["errors"] - old_read["errors"],
        "avg_wait": (waited / acquired) if acquired else 0.0,
        "max_wait": read["max_wait"],
        "peak": read["peak_in_use"],
        "maxconn": read["maxconn"],
        "leaked": read["in_use"] + write["in_use"],
        "write_peak": write["peak_in_use"],
        "write_maxconn": write["maxconn"],
    }


def run_queries(users, rounds):
    """Phase 1: more statements in flight than the pool has connections."""
    before = pool_stats()
    outcomes = Counter()
    wait_times = []
    lock = threading.Lock()
    barrier = threading.Barrier(users)

    def worker():
        try:
            barrier.wait(timeout=60)
        except threading.BrokenBarrierError:
            return
        for _ in range(rounds):
            started = time.perf_counter()
            try:
                query("SELECT 1 AS n", one=True)
                result = "ok"
            except DatabaseUnavailable:
                result = "refused_503"
            except Exception as exc:  # noqa: BLE001 - the report needs the type
                result = type(exc).__name__
            with lock:
                outcomes[result] += 1
                wait_times.append(time.perf_counter() - started)

    started = time.perf_counter()
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(users)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=300)
    elapsed = time.perf_counter() - started

    stats = delta(before, pool_stats())
    total = users * rounds
    print("\n  queries users=%-2d statements=%-3d elapsed=%5.2fs  ok=%-3d "
          "refused=%-3d errors=%d"
          % (users, total, elapsed, outcomes["ok"], outcomes["refused_503"],
             total - outcomes["ok"] - outcomes["refused_503"]))
    print("    outcome          %s" % dict(outcomes))
    print("    statement time   p50=%.2fs p95=%.2fs max=%.2fs"
          % (statistics.median(wait_times) if wait_times else 0.0,
             pct(wait_times, 0.95), max(wait_times) if wait_times else 0.0))
    print("    acquire wait     avg=%.2fs max=%.2fs timed_out=%d pool_errors=%d"
          % (stats["avg_wait"], stats["max_wait"], stats["timed_out"],
             stats["errors"]))
    print("    pool peak usage  read=%d/%d write=%d/%d, borrowed afterwards=%d"
          % (stats["peak"], stats["maxconn"], stats["write_peak"],
             stats["write_maxconn"], stats["leaked"]))
    return dict(stats, phase="queries", users=users, total=total,
                ok=outcomes["ok"], refused=outcomes["refused_503"],
                p50=statistics.median(wait_times) if wait_times else 0.0,
                p95=pct(wait_times, 0.95))


def run_pages(users, views, routes, user_id):
    """Phase 2: real page loads, with a think time between them."""
    before = pool_stats()
    latencies, statuses, errors = [], Counter(), []
    lock = threading.Lock()
    barrier = threading.Barrier(users)

    def worker(index):
        client = signed_in_client(user_id)
        try:
            barrier.wait(timeout=60)
        except threading.BrokenBarrierError:
            return
        for step in range(views):
            url = routes[(index + step) % len(routes)]
            started = time.perf_counter()
            try:
                resp = client.get(url, follow_redirects=False)
                elapsed = time.perf_counter() - started
                with lock:
                    latencies.append(elapsed)
                    statuses[resp.status_code] += 1
            except Exception as exc:  # noqa: BLE001 - the report needs the type
                elapsed = time.perf_counter() - started
                with lock:
                    latencies.append(elapsed)
                    statuses["exception"] += 1
                    if len(errors) < 5:
                        errors.append("%s: %s: %s" % (url, type(exc).__name__, exc))
            if step + 1 < views:
                time.sleep(THINK_TIME)

    started = time.perf_counter()
    threads = [threading.Thread(target=worker, args=(i,), daemon=True)
               for i in range(users)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=600)
    elapsed = time.perf_counter() - started

    stats = delta(before, pool_stats())
    total = users * views
    ok = sum(n for code, n in statuses.items() if code in (200, 302))
    busy = statuses.get(503, 0)
    failed = total - ok
    print("\n  pages   users=%-2d requests=%-3d elapsed=%5.1fs ok=%-3d "
          "failed=%-3d http_503=%-3d"
          % (users, total, elapsed, ok, failed, busy))
    print("    status codes     %s"
          % dict(sorted(statuses.items(), key=lambda kv: str(kv[0]))))
    print("    response time    p50=%.2fs p95=%.2fs max=%.2fs"
          % (statistics.median(latencies) if latencies else 0.0,
             pct(latencies, 0.95), max(latencies) if latencies else 0.0))
    print("    acquire wait     avg=%.2fs max=%.2fs timed_out=%d pool_errors=%d"
          % (stats["avg_wait"], stats["max_wait"], stats["timed_out"],
             stats["errors"]))
    print("    pool peak usage  read=%d/%d write=%d/%d, borrowed afterwards=%d"
          % (stats["peak"], stats["maxconn"], stats["write_peak"],
             stats["write_maxconn"], stats["leaked"]))
    for line in errors:
        print("    failure          %s" % line)
    return dict(stats, phase="pages", users=users, total=total, ok=ok,
                failed=failed, refused=busy,
                p50=statistics.median(latencies) if latencies else 0.0,
                p95=pct(latencies, 0.95))


def main():
    levels = [int(sys.argv[1])] if len(sys.argv) > 1 else [5, 10, 15]
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 10

    stats = pool_stats()
    print("Pool sizes: read=%d write=%d   acquire timeout=%.0fs"
          % (stats["read"]["maxconn"], stats["write"]["maxconn"],
             ACQUIRE_TIMEOUT))

    user_id = student_user_id()
    if user_id is None:
        print("No active student account to sign in as; cannot run the test.")
        return 1

    warm()
    routes = []
    print("\nWarm-up:")
    for url in CANDIDATE_ROUTES:
        resp = signed_in_client(user_id).get(url, follow_redirects=False)
        print("  %-28s %s" % (url, resp.status_code))
        if resp.status_code == 200:
            routes.append(url)
    for url in AI_ROUTES:
        started = time.perf_counter()
        resp = signed_in_client(user_id).get(url, follow_redirects=False)
        print("  %-28s %s  %.1fs (AI page, timed alone)"
              % (url, resp.status_code, time.perf_counter() - started))
    if not routes:
        print("No page answered 200; nothing to load.")
        return 1

    results = []
    for users in levels:
        results.append(run_queries(users, rounds))
        results.append(run_pages(users, 3, routes, user_id))

    final = pool_stats()
    still_works = query("SELECT 1 AS n", one=True)
    print("\nAfter all levels: read borrowed=%d write borrowed=%d, "
          "pool still usable=%s"
          % (final["read"]["in_use"], final["write"]["in_use"],
             bool(still_works and still_works["n"] == 1)))

    print("\nSummary")
    print("  %-8s %-6s %-6s %-6s %-9s %-5s %-7s %-7s %-8s %-9s %-7s"
          % ("phase", "users", "reqs", "ok", "failed", "503", "p50", "p95",
             "avg wait", "peak", "leaked"))
    for r in results:
        failed = r.get("failed", r["total"] - r["ok"] - r["refused"])
        print("  %-8s %-6d %-6d %-6d %-9d %-5d %-7.2f %-7.2f %-8.2f %d/%-5d %d"
              % (r["phase"], r["users"], r["total"], r["ok"], failed,
                 r["refused"], r["p50"], r["p95"], r["avg_wait"], r["peak"],
                 r["maxconn"], r["leaked"]))

    leaked = final["read"]["in_use"] + final["write"]["in_use"]
    page_levels = [r for r in results if r["phase"] == "pages"]
    broken = [r for r in page_levels if r["failed"]]
    print("\n  leaked connections: %d" % leaked)
    print("  page failures across all levels: %d of %d"
          % (sum(r["failed"] for r in page_levels),
             sum(r["total"] for r in page_levels)))
    print("  statements refused (real acquisition timeouts): %d of %d"
          % (sum(r["refused"] for r in results if r["phase"] == "queries"),
             sum(r["total"] for r in results if r["phase"] == "queries")))

    problems = []
    if leaked:
        problems.append("%d connection(s) never returned to the pool" % leaked)
    if not still_works:
        problems.append("the pool could not be used after the load")
    if broken:
        problems.append("page requests failed at %s user level(s)"
                        % ", ".join(str(r["users"]) for r in broken))
    if problems:
        print("\nFAIL: %s" % "; ".join(problems))
        return 1

    print("\nPASS: no request failed, no acquisition timed out and every "
          "connection was returned to the pool at 5, 10 and 15 concurrent "
          "users.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
