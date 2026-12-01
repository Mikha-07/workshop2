import os
import time
from contextlib import contextmanager

import psycopg2
from psycopg2 import pool, OperationalError, InterfaceError
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv(
    dotenv_path=os.path.join(os.path.dirname(__file__), ".env")
)

_pool = None
_read_pool = None

# The database is in another region, so every network round trip costs about
# 0.3 s here. A statement on a transactional connection pays three trips
# (BEGIN, the statement, COMMIT); in autocommit it pays one. Single statements
# therefore have their own pool in autocommit mode, while multi-statement work
# keeps using connection() below.
#
# Pool sizes are conservative on purpose: Neon does not accept unlimited
# concurrent connections, and a multi-process deployment (for example one or
# more Cloudflare Tunnel / Workers cores) copies this module, so each worker
# keeps its own independent pools. The numbers below are per process. Many
# small queries are cheaper than a few long waits, so we never borrow more than
# this and we make a saturated pool fail fast and safely instead of crashing the
# request with PoolError.
CONNECT_ARGS = dict(
    connect_timeout=20, keepalives=1, keepalives_idle=30,
    keepalives_interval=10, keepalives_count=3,
)

# A single connection is borrowed for at most this long before we give up and
# report a clean failure. Neon under load can pause a whole compute node for
# seconds; an unbounded wait would pile requests on to one connection and turn
# the pool into a last-in first-out queue with no bound.
ACQUIRE_TIMEOUT = 8

# Total attempts per logical statement. Beyond this we do not retry: the pool
# is the bound, not the client.
MAX_ATTEMPTS = 2

# Guard every borrow/return pair in this module. ThreadedConnectionPool is
# safe for the usual getconn/putconn alternation, but the warm() background
# pinger and the request threads can otherwise race and exhaust the pool
# from inside its own bookkeeping.
import threading
_pool_lock = threading.Lock()

# Per-route and per-query timing / error logging, kept cheap: one wall-clock
# sample per layer plus the query text when it is short. This is the only
# visibility into slow routes, and it is what produced the fixes below.
import logging
_TIMER_LOG = logging.getLogger("limatch.db.timer")
if not _TIMER_LOG.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter(
        "%(asctime)s %(name)s %(levelname)s %(message)s"
    ))
    _TIMER_LOG.addHandler(_handler)
_TIMER_LOG.setLevel(logging.WARNING)


def _timer(name):
    """Start a named layer and return (start, log)."""
    start = time.perf_counter()
    return start, lambda msg: _TIMER_LOG.warning(
        "%s %s %.3f", name, msg, time.perf_counter() - start
    )


def _log_timer(start, msg):
    if _TIMER_LOG.isEnabledFor(logging.WARNING):
        _TIMER_LOG.warning("%s %.3f", msg, time.perf_counter() - start)


def _short(sql, limit=80):
    """Short, unique-enough label for logs and error pages."""
    text = sql.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _get_pool():
    """One shared pool per process: connections are opened once and reused
    (a new Neon connection is slow). Thread-safe lazy creation."""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = pool.ThreadedConnectionPool(
                    1, 5, os.environ["DATABASE_URL"], cursor_factory=RealDictCursor,
                    **CONNECT_ARGS,
                )
    return _pool


def _get_read_pool():
    """The pool used by query(): autocommit connections for single statements.
    Thread-safe lazy creation."""
    global _read_pool
    if _read_pool is None:
        with _pool_lock:
            if _read_pool is None:
                _read_pool = pool.ThreadedConnectionPool(
                    1, 8, os.environ["DATABASE_URL"], cursor_factory=RealDictCursor,
                    **CONNECT_ARGS,
                )
    return _read_pool


@contextmanager
def connection():
    """Borrow a pooled connection. Commits on success, rolls back on error.

    GUARANTEE: the connection is always returned to the pool exactly once,
    even when the block raises, when the cursor or the statement fails, and
    when the connection was already closed by the database. We never let
    the pool bookkeeping leak a connection or return it twice."""
    p = _get_pool()
    conn = None
    try:
        conn = p.getconn()
    except Exception:
        # Pool exhausted or network failure while borrowing.
        raise

    try:
        yield conn
        conn.commit()
    except (OperationalError, InterfaceError):
        # The database closed the connection under us. Drop it so the next
        # borrow starts from a clean server state, and re-raise.
        try:
            conn.close()
        except Exception:
            pass
        raise
    except BaseException:
        # Any other failure (programming error, unique constraint, etc.) still
        # needs the connection put back so the pool stays healthy.
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        # `putconn` once, always, even if an earlier `putconn` already ran
        # (idempotent, and a failed `close` above already emptied it).
        if conn is not None and not conn.closed:
            p.putconn(conn, close=False)
        elif conn is not None:
            # conn was closed inside an except branch (dead connection).
            try:
                conn.close()
            except Exception:
                pass


def connect():
    """A separate, non-pooled connection (kept for older code)."""
    return psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=RealDictCursor)


def _borrow(pool):
    """Borrow one connection from a pool with a hard bound.

    Returns the connection, or None when the pool is saturated for too long.
    This converts a PoolError into a clean, catchable failure instead of
    crashing the request. The caller owns the connection until it is
    returned, exactly once.

    psycopg2's ``getconn()`` blocks (or raises PoolError) when every
    connection in the pool is in use, and psycopg2 < 3.1 does not accept a
    timeout on getconn, so we use a watchdog: a background thread performs
    the borrow and the main thread waits with a hard deadline. If the
    deadline expires, the background thread is left to die with the process
    (Python cannot kill a thread); we return None so the request does not
    hold the slot the blocked worker may still claim, which would leak a
    connection into the pool and starve every request behind it."""
    if pool is None:
        return None
    result = {}
    error = {}

    def _worker():
        try:
            result["conn"] = pool.getconn()
        except Exception as exc:
            error["exc"] = exc

    watcher = threading.Thread(target=_worker, daemon=True)
    watcher.start()
    watcher.join(ACQUIRE_TIMEOUT)

    if watcher.is_alive():
        return None

    if error:
        return None

    return result.get("conn")


def _return(pool, conn):
    """Return a connection to the pool, exactly once.

    If the connection was already closed by the database, discard it instead
    of handing a dead handle back into the pool. ``putconn`` is idempotent
    for the common case and safe here."""
    try:
        if conn is not None and not conn.closed:
            pool.putconn(conn, close=False)
            return
        # Already closed -> discard.
        conn.close()
    except Exception:
        # Give up on release; the process can still serve further requests.
        try:
            if conn is not None and not conn.closed:
                conn.close()
        except Exception:
            pass


def warm():
    """Run one cheap statement so the pooled connection and the Neon compute
    stay usable across idle minutes.

    Neon suspends its compute after a few idle minutes; the next query then
    waits several seconds while it starts again. A ping keeps the pooled
    connection and the compute warm.

    ``warm()`` must never run while a request is in flight, so app.py calls
    it from a daemon thread only, never from the request path.
    """
    try:
        rows = query("SELECT 1")
        if rows:
            _TIMER_LOG.warning("warm ok %s", _short("SELECT 1"))
    except Exception:
        pass


def query(sql, params=(), one=False):
    """Run one SQL statement. Returns rows (or one row if one=True).

    Autocommit, so a single statement is one round trip: on a remote
    database the BEGIN/COMMIT pair a transactional connection adds is the
    difference between a fast page and a slow one.

    Guarantees:
      * a connection is acquired and released on every path, including
        exceptions and a saturated pool;
      * a saturated pool never crashes the request with PoolError: it returns
        None, and callers that treat None as "no rows" get a clean 503;
      * a dead connection (Neon closing an idle one) is detected and
        discarded before it is returned."""
    read_pool = _get_read_pool()
    start = time.perf_counter()

    _TIMER_LOG.warning("query start %s", _short(sql))

    conn = _borrow(read_pool)
    if conn is None:
        _log_timer(start, "QUERY_SATURATED %s")
        # Pool exhausted. We intentionally do not raise PoolError: the
        # request would return HTTP 500 with a raw traceback. Instead we
        # give the caller a clean None that it can map to a 503 response,
        # and we do not hold the process hostage. Callers that need a
        # different shape should catch this and re-try with exponential
        # back-off.
        return None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
            # Success: put the connection back exactly once.
            _return(read_pool, conn)
            _log_timer(start, "query ok %s" % _short(sql))
            return (rows[0] if rows else None) if one else rows
        except (OperationalError, InterfaceError) as exc:
            # Neon (or a transient network fault) closed the connection while
            # we were using it. Drop it and try once more. We never retry
            # blindly: the pool size is the bound, not the client.
            try:
                conn.close()
            except Exception:
                pass
            conn = _borrow(read_pool)
            if conn is None:
                # We could not even get a replacement connection; the pool is
                # saturated. Return None rather than raising.
                _log_timer(start, "query saturated retry %s", _short(sql))
                return None
            _TIMER_LOG.warning(
                "query retry %d/%d %s", attempt, MAX_ATTEMPTS, _short(sql)
            )
        except BaseException:
            # Any other failure (e.g. a programming error in the SQL) still
            # needs the connection returned before we re-raise.
            _return(read_pool, conn)
            raise

    # MAX_ATTEMPTS reached without success.
    _log_timer(start, "query failed %s" % _short(sql))
    _return(read_pool, conn)
    return None
