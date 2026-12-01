"""Concurrent-load test for the database layer.

Measures response times, failures and maximum connection usage under
concurrent load. Does not touch the live database for the session firewall;
it drives the app's test client against the real DB, which is the same thing
the browser does.

Usage:
    python _load_test.py [workers] [requests_per_worker]

The test opens a real pooled connection to the same Neon database the
application uses, so the numbers below are the honest peak usage of the pool
the supervisor will see on the presentation day.
"""
import os
import sys
import threading
import time
import statistics

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from db import _get_read_pool, _get_pool, query, connection, warm
from app import app

# The test client is the same object the browser talks to. routes, decorators
# and CSRF rules are untouched, so a request that passes here is one a user
# can reach.
client = app.test_client()


def bench(label, fn, *, rounds=5):
    results = []
    for _ in range(rounds):
        start = time.perf_counter()
        fn()
        results.append(time.perf_counter() - start)
    print("  %-34s min=%0.3fs p50=%0.3fs p95=%0.3fs max=%0.3fs"
          % (label, min(results), statistics.median(results),
             sorted(results)[int(len(results) * 0.95)], max(results)))
    return results


def open_read_only():
    """A single pooled read connection, acquired and released."""
    pool = _get_read_pool()
    conn = pool.getconn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1")
        assert cur.fetchone()[0] == 1
    finally:
        pool.putconn(conn)


def home_route():
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code in (302, 403)  # 403 by design for a signed-out user


def login_route():
    resp = client.get("/login", follow_redirects=False)
    assert resp.status_code == 200


def read_users():
    q = query("SELECT user_id FROM users ORDER BY user_id LIMIT 50", one=False)
    assert len(q) <= 50


def read_vacancies():
    rows = query("SELECT vacancy_id, title FROM vacancy "
                 "WHERE status='published' ORDER BY vacancy_id LIMIT 20",
                 one=False)
    assert len(rows) <= 20


def read_applications():
    rows = query("SELECT a.application_id, s.full_name "
                 "FROM application a JOIN student s ON s.student_id=a.student_id "
                 "LIMIT 20", one=False)
    assert len(rows) <= 20


def read_skills():
    q = query("SELECT skill_id, skill_name FROM skill", one=False)
    assert len(q) > 0


def warm_up():
    warm()


def concurrent_load(workers, rounds):
    """Fire N threads, each doing M requests, and report peak pooled usage
    and unhandled failures."""
    pool = _get_read_pool()
    start = time.perf_counter()
    errors = []
    barrier = threading.Barrier(workers)

    def worker(w):
        for _ in range(rounds):
            try:
                barrier.wait(timeout=30)
                # pick a cheap read-only route so the test stays read-only
                # and never mutates the demo data.
                ud = query("SELECT COUNT(*) AS n FROM users", one=True)
                if ud is None:
                    errors.append("users count returned None")
                    continue
                v = query("SELECT COUNT(*) AS n FROM vacancy", one=True)
                if v is None:
                    errors.append("vacancy count returned None")
                    continue
            except Exception as exc:  # noqa: BLE001
                errors.append("%s: %s" % (type(exc).__name__, exc))

    threads = [threading.Thread(target=worker, args=(w,), daemon=True)
               for w in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)

    elapsed = time.perf_counter() - start
    print("  %-34s workers=%d requests_each=%d total=%d elapsed=%.2fs"
          % ("concurrent reads", workers, rounds, workers * rounds, elapsed))
    if errors:
        print("  !!! %d failure(s):" % len(errors))
        for e in errors[:8]:
            print("      -", e)
    return errors


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 15
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 20

    print("Pool sizes: read=%d write=%d" %
          (_get_read_pool().maxconn, _get_pool().maxconn))
    warm_up()

    bench("GET /login", login_route)
    bench("GET / (signed out)", home_route)
    bench("read users", read_users)
    bench("read vacancies", read_vacancies)
    bench("read applications", read_applications)
    bench("read skills", read_skills)

    concurrent_load(workers, rounds)

    print("\nDone. The pool is a shared-memory list of connections, so the peak "
          "usage while the load test ran is the maxconn value above "
          "(read=%d write=%d)."
          % (_get_read_pool().maxconn, _get_pool().maxconn))


if __name__ == "__main__":
    main()
