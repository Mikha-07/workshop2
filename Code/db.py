"""PostgreSQL access layer for the LI-Match AI portal.

Two pools per process:

  * a read pool in autocommit mode, used by ``query()`` for single statements;
  * a write pool in transactional mode, used by ``connection()`` for work that
    must commit or roll back as a unit.

The database is in another region, so every network round trip costs about
0.3 s. A statement on a transactional connection pays three trips (BEGIN, the
statement, COMMIT); in autocommit it pays one. Single statements therefore have
their own pool, and multi-statement work keeps using ``connection()``.

Concurrency contract
--------------------
Each pool is guarded by a counting semaphore with exactly ``maxconn`` permits,
so the number of connections borrowed at any instant can never exceed the pool
size. Waiting for a permit is *bounded* (``DB_ACQUIRE_TIMEOUT``, default 10 s):
a request that arrives while every connection is busy waits for one to be
released instead of being rejected on the spot. Only when the deadline really
expires is ``DatabaseUnavailable`` raised, which the Flask layer turns into a
503 page. There is no unbounded retrying anywhere, and no connection is ever
abandoned: a permit is acquired before a connection is taken and released
exactly once when it is given back.
"""

import logging
import os
import threading
import time
from contextlib import contextmanager

import psycopg2
from psycopg2 import pool, OperationalError, InterfaceError
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv(
    dotenv_path=os.path.join(os.path.dirname(__file__), ".env")
)

# Pool sizes are conservative on purpose: Neon does not accept unlimited
# concurrent connections, and a multi-process deployment (for example one or
# more Cloudflare Tunnel / Workers cores) copies this module, so each worker
# keeps its own independent pools. The numbers below are per process.
CONNECT_ARGS = dict(
    connect_timeout=20, keepalives=1, keepalives_idle=30,
    keepalives_interval=10, keepalives_count=3,
)


def _env_number(name, default, cast=float):
    """A numeric environment override, with the default when unset or silly."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = cast(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


# How long a request may wait for a free connection before it is refused with a
# 503. A busy page issues a dozen or more single statements, so a request that
# loses the race for a connection once must not fail on the spot: it queues.
# The deadline is generous because rejecting a person who is three statements
# from a finished page is the worst outcome; it is still bounded, so a worker
# thread can never wait indefinitely. Override with DB_ACQUIRE_TIMEOUT.
ACQUIRE_TIMEOUT = _env_number("DB_ACQUIRE_TIMEOUT", 30.0)
READ_MAXCONN = _env_number("DB_READ_MAXCONN", 8, int)
WRITE_MAXCONN = _env_number("DB_WRITE_MAXCONN", 5, int)

# psycopg2 keeps at most `minconn` connections *idle*: its putconn() closes any
# connection returned while the idle list is already that long. With minconn=1
# that silently turns the pool into a connection factory - every borrow past the
# first dials a brand new server connection, and the dial happens inside
# getconn()'s lock, so every other borrower waits behind it. Measured before
# this fix: 20 one-line statements caused 14 dials and 25.6 s of dialing, while
# the statements themselves took 0.3 s each. Sizing minconn to maxconn keeps the
# whole pool reusable, so steady load never pays a dial.
READ_MINCONN = _env_number("DB_READ_MINCONN", READ_MAXCONN, int)
WRITE_MINCONN = _env_number("DB_WRITE_MINCONN", 2, int)

# Total attempts per logical statement. A second attempt only happens after the
# database closed the connection under us (a stale Neon handle); it is not a
# retry loop, because the pool size is the bound, not the client.
MAX_ATTEMPTS = 2

# A pooled connection that has sat idle this long is pinged before it is used.
# Neon closes idle connections, and psycopg2 only notices when a statement
# fails: on a transactional connection that failure lands in the middle of a
# multi-statement write, which cannot be retried safely (the test suite saw the
# CV review save die with "server closed the connection unexpectedly"). One
# cheap SELECT 1 on a possibly-stale handle is much less work than a failed
# save, and fresh or recently-used handles are not pinged at all.
STALE_AFTER = _env_number("DB_STALE_AFTER", 20.0)


class DatabaseUnavailable(RuntimeError):
    """The pool stayed saturated for longer than ``ACQUIRE_TIMEOUT``.

    Raised instead of ``psycopg2.pool.PoolError`` so the web layer can answer
    with a controlled 503 instead of a 500 and a raw traceback. ``waited`` is
    how long the request waited before giving up, in seconds.
    """

    def __init__(self, message, waited=None):
        super().__init__(message)
        self.waited = waited


# ---------------------------------------------------------------------------
# Logging: one line per slow statement or failed acquisition. This is the only
# visibility into slow routes, and it is what produced the fixes below.
# ---------------------------------------------------------------------------
_TIMER_LOG = logging.getLogger("limatch.db.timer")
if not _TIMER_LOG.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter(
        "%(asctime)s %(name)s %(levelname)s %(message)s"
    ))
    _TIMER_LOG.addHandler(_handler)
_TIMER_LOG.setLevel(logging.WARNING)


def _log_timer(start, msg):
    if _TIMER_LOG.isEnabledFor(logging.WARNING):
        _TIMER_LOG.warning("%s %.3f", msg, time.perf_counter() - start)


def _short(sql, limit=80):
    """Short, unique-enough label for logs and error messages."""
    text = " ".join(str(sql).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


# ---------------------------------------------------------------------------
# Bounded pool
# ---------------------------------------------------------------------------
class _BoundedPool:
    """A ``ThreadedConnectionPool`` with a bounded, semaphore-guarded borrow.

    ``ThreadedConnectionPool.getconn()`` blocks (or raises ``PoolError``) when
    every connection is in use, and this psycopg2 build does not accept a
    timeout there. The earlier attempt wrapped the call in a daemon thread and
    gave up after a deadline, which was unsafe: the abandoned thread could
    acquire a connection *after* the caller had already returned, and nobody
    would ever have returned that connection to the pool, permanently costing
    the pool a slot.

    The semaphore removes that hazard completely. A permit is taken *before*
    ``getconn()`` is called, so a borrow can only proceed while a connection is
    genuinely available, and the wait is bounded by the permit timeout. Every
    acquisition is recorded by connection identity, so the matching release
    happens exactly once and a double release can never inflate the permit
    count.
    """

    def __init__(self, name, minconn, maxconn):
        self.name = name
        self.maxconn = maxconn
        # minconn is how many connections stay open when idle (see the note at
        # READ_MINCONN), and it must never exceed maxconn.
        self.minconn = max(1, min(int(minconn), maxconn))
        self._inner = None
        self._init_lock = threading.Lock()
        self._slots = threading.Semaphore(maxconn)
        self._state_lock = threading.Lock()
        self._borrowed = set()  # id(conn) currently holding a permit
        self._last_used = {}    # id(conn) -> time it was last given back
        self._stats = {
            "acquired": 0, "timed_out": 0, "errors": 0,
            "waited_total": 0.0, "max_wait": 0.0, "peak_in_use": 0,
        }

    # -- creation ---------------------------------------------------------
    def _ensure(self):
        """Create the underlying pool once per process.

        One retry covers a dial that the server drops during the handshake
        (seen with Neon: "server closed the connection unexpectedly" from
        ``psycopg2.connect`` itself). Nothing has run on a connection that
        never opened, so retrying is safe, and only one retry is made.
        """
        if self._inner is not None:
            return self._inner
        with self._init_lock:
            if self._inner is None:
                for attempt in (1, 2):
                    try:
                        self._inner = pool.ThreadedConnectionPool(
                            self.minconn, self.maxconn,
                            os.environ["DATABASE_URL"],
                            cursor_factory=RealDictCursor, **CONNECT_ARGS,
                        )
                        break
                    except OperationalError as exc:
                        if attempt == 2:
                            raise
                        _TIMER_LOG.warning(
                            "pool '%s' could not dial (%s); retrying once",
                            self.name, exc,
                        )
                        time.sleep(1.0)
        return self._inner

    # -- borrow / return ---------------------------------------------------
    def acquire(self, timeout=None):
        """Take a connection, waiting at most ``timeout`` seconds for one.

        Returns the connection. Raises ``DatabaseUnavailable`` when the wait
        really expired (the saturation case) or when the driver could not give
        a connection at all. The caller owns the connection until it calls
        ``release()``.
        """
        timeout = ACQUIRE_TIMEOUT if timeout is None else timeout
        inner = self._ensure()

        started = time.perf_counter()
        got_slot = self._slots.acquire(timeout=timeout)
        waited = time.perf_counter() - started

        if not got_slot:
            self._record_wait(waited, timed_out=True)
            raise DatabaseUnavailable(
                "database pool '%s' is saturated: waited %.1fs for one of %d "
                "connections" % (self.name, waited, self.maxconn),
                waited=waited,
            )

        try:
            conn = inner.getconn()
            conn = self._fresh(conn)
        except Exception as exc:  # PoolError, connection failure, ...
            self._slots.release()
            self._record_wait(waited, error=True)
            raise DatabaseUnavailable(
                "could not open a connection on pool '%s': %s"
                % (self.name, exc),
                waited=waited,
            ) from exc

        with self._state_lock:
            self._borrowed.add(id(conn))
            in_use = len(self._borrowed)
            self._stats["peak_in_use"] = max(self._stats["peak_in_use"], in_use)
        self._record_wait(waited)
        return conn

    def release(self, conn):
        """Give a connection back, exactly once, whatever state it is in."""
        if conn is None:
            return

        with self._state_lock:
            if id(conn) not in self._borrowed:
                # Already released (or never borrowed from here): do nothing,
                # so the permit count can never be inflated.
                return
            self._borrowed.discard(id(conn))

        dead = True
        try:
            dead = bool(conn.closed)
        except Exception:
            dead = True

        with self._state_lock:
            if dead:
                self._last_used.pop(id(conn), None)
            else:
                self._last_used[id(conn)] = time.time()

        try:
            if self._inner is not None:
                # close=True drops a dead handle instead of pooling it, so the
                # next borrow starts from a clean server state.
                self._inner.putconn(conn, close=dead)
            if dead:
                try:
                    conn.close()
                except Exception:
                    pass
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
        finally:
            self._slots.release()

    # -- stale-handle handling ---------------------------------------------
    def _fresh(self, conn):
        """Replace a pooled handle the server may have closed while it sat idle.

        A handle used within ``STALE_AFTER`` seconds is returned untouched, so
        steady traffic pays nothing. Only a long-idle handle is pinged, and if
        the server has already dropped it, a new connection takes its place on
        the same permit.
        """
        with self._state_lock:
            last = self._last_used.get(id(conn))
        if last is None or (time.time() - last) < STALE_AFTER:
            return conn
        if self._ping(conn):
            return conn

        _TIMER_LOG.warning("discarding a stale pooled connection (%s)", self.name)
        try:
            conn.close()
        except Exception:
            pass
        self._inner.putconn(conn, close=True)
        with self._state_lock:
            self._last_used.pop(id(conn), None)
        return self._inner.getconn()

    @staticmethod
    def _ping(conn):
        """True when the server still answers on this connection."""
        try:
            if conn.closed:
                return False
            previous = conn.autocommit
            conn.autocommit = True  # ping outside any transaction
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            finally:
                conn.autocommit = previous
            return True
        except Exception:
            return False

    # -- compatibility with the plain pool interface ------------------------
    def getconn(self):
        """Plain-pool spelling of ``acquire()`` (kept for older scripts)."""
        return self.acquire()

    def putconn(self, conn, close=False):
        """Plain-pool spelling of ``release()`` (kept for older scripts)."""
        self.release(conn)

    def closeall(self):
        with self._init_lock:
            if self._inner is not None:
                self._inner.closeall()
                self._inner = None

    # -- statistics --------------------------------------------------------
    def _record_wait(self, waited, timed_out=False, error=False):
        with self._state_lock:
            self._stats["waited_total"] += waited
            if waited > self._stats["max_wait"]:
                self._stats["max_wait"] = waited
            if timed_out:
                self._stats["timed_out"] += 1
            elif error:
                self._stats["errors"] += 1
            else:
                self._stats["acquired"] += 1

    def in_use(self):
        with self._state_lock:
            return len(self._borrowed)

    def snapshot(self):
        """A copy of the counters, for logging and the load test."""
        with self._state_lock:
            data = dict(self._stats)
            data["in_use"] = len(self._borrowed)
        data.update(pool=self.name, minconn=self.minconn, maxconn=self.maxconn,
                    available=self.maxconn - data["in_use"])
        waited = data["acquired"] + data["timed_out"] + data["errors"]
        data["avg_wait"] = (data["waited_total"] / waited) if waited else 0.0
        return data


_read_pool = None
_write_pool = None
_pools_lock = threading.Lock()


def _get_pool():
    """The transactional pool used by ``connection()``. One per process."""
    global _write_pool
    if _write_pool is None:
        with _pools_lock:
            if _write_pool is None:
                _write_pool = _BoundedPool("write", WRITE_MINCONN, WRITE_MAXCONN)
    return _write_pool


def _get_read_pool():
    """The autocommit pool used by ``query()``. One per process."""
    global _read_pool
    if _read_pool is None:
        with _pools_lock:
            if _read_pool is None:
                _read_pool = _BoundedPool("read", READ_MINCONN, READ_MAXCONN)
    return _read_pool


def pool_stats():
    """Counters for both pools, for the load test and the logs."""
    return {"read": _get_read_pool().snapshot(),
            "write": _get_pool().snapshot()}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
@contextmanager
def connection():
    """Borrow a pooled connection. Commits on success, rolls back on error.

    GUARANTEE: the connection is always returned to the pool exactly once,
    even when the block raises, when the cursor or the statement fails, and
    when the database already closed the connection. Raises
    ``DatabaseUnavailable`` when the pool stays saturated past the deadline.
    """
    p = _get_pool()
    conn = p.acquire()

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
        # Any other failure (programming error, unique constraint, ...) still
        # needs the connection put back so the pool stays healthy.
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        p.release(conn)


def connect():
    """A separate, non-pooled connection (kept for older code)."""
    return psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=RealDictCursor)


def _borrow(pool_obj):
    """Borrow from a pool with a bounded wait (thin alias for ``acquire``)."""
    return pool_obj.acquire()


def _return(pool_obj, conn):
    """Return a connection, exactly once (thin alias for ``release``)."""
    pool_obj.release(conn)


# Advisory-lock namespace for "which CV is this student's active one". Any
# constant works as long as nothing else in the database uses it.
ACTIVE_CV_LOCK = 7301


def lock_active_cv(cur, student_id):
    """Serialise "this upload becomes the student's active CV".

    Making an upload active is two statements: clear the old flag, then insert
    the new row with the flag set. Two uploads arriving together (a double
    click, a retried request, two open tabs) could both clear and both insert,
    which left the student with two CVs marked "in use" - the employer's
    evidence page then quoted the wrong file.

    A transaction-scoped advisory lock on the student makes the pair run one
    after the other. It is released when the transaction ends, and it costs
    nothing at all when nobody else is uploading for the same student.
    PostgreSQL only, which is what this application uses.
    """
    cur.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                (ACTIVE_CV_LOCK, int(student_id)))


def warm():
    """Run one cheap statement so the pooled connection and the Neon compute
    stay usable across idle minutes.

    Neon suspends its compute after a few idle minutes; the next query then
    waits several seconds while it starts again. A ping keeps the pooled
    connection and the compute warm. Never called from the request path: the
    keep-alive thread in app.py is the only caller.
    """
    try:
        query("SELECT 1")
    except DatabaseUnavailable as exc:
        _TIMER_LOG.warning("warm skipped: %s", exc)
    except Exception as exc:  # noqa: BLE001 - a ping must never break a request
        _TIMER_LOG.warning("warm failed: %s: %s", type(exc).__name__, exc)


def _request_memo():
    """Per-request store for identical GET statements, or None.

    A page sometimes issues the same statement twice (the skill catalogue
    version, for example). The database is in another region, so every repeat is
    another round trip of about 0.3 s. Inside one GET the answer is reused.

    Writes and POSTs never use it: they may change what the same statement
    returns, and a stale read after a write is exactly the bug this must not
    cause. Outside a request (a worker, a script, a test) it returns None, so
    nothing is kept between calls.
    """
    try:
        from flask import g, has_request_context, request
    except Exception:  # Flask is not importable here: no memo, no harm
        return None

    if not has_request_context() or request.method != "GET":
        return None

    memo = getattr(g, "db_statement_memo", None)
    if memo is None:
        memo = {}
        g.db_statement_memo = memo
    return memo


def _memo_key(sql, params):
    """A hashable key for one statement, or None when it cannot be built."""
    try:
        return "%s|%r" % (sql, params)
    except Exception:  # an object with a broken repr: just do not cache it
        return None


def query(sql, params=(), one=False, fresh=False):
    """Run one SQL statement. Returns rows (or one row when ``one=True``).

    ``fresh=True`` skips the per-request memo. Use it after a write inside the
    same GET, because the memo would otherwise answer with the row the
    statement returned *before* that write: the CV review page stored a new
    extraction and then re-read the identical statement, which the memo had
    already answered with None, so a first visit showed an empty review.

    Autocommit, so a single statement is one round trip: on a remote database
    the BEGIN/COMMIT pair a transactional connection adds is the difference
    between a fast page and a slow one.

    Guarantees:
      * the borrow waits (bounded) for a free connection instead of failing as
        soon as the pool is busy;
      * ``DatabaseUnavailable`` is raised only when that wait genuinely
        expires, so the web layer can answer 503 rather than 500;
      * a connection is released on every path, including exceptions, and a
        dead connection (Neon closing an idle one) is discarded rather than
        returned to the pool;
      * the result is always a list of rows, or one row, or ``None`` for
        ``one=True`` when nothing matched. ``None`` never means "the database
        failed" - a failure raises.
    """
    memo = None if fresh else _request_memo()
    key = _memo_key(sql, params) if memo is not None else None

    if key is not None and key in memo:
        rows = memo[key]
        return (dict(rows[0]) if rows else None) if one else [dict(row) for row in rows]

    read_pool = _get_read_pool()
    start = time.perf_counter()

    conn = read_pool.acquire()

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
            read_pool.release(conn)
            if key is not None:
                memo[key] = rows
            elapsed = time.perf_counter() - start
            if elapsed > 0.5:
                _log_timer(start, "query ok %s" % _short(sql))
            return (rows[0] if rows else None) if one else rows
        except (OperationalError, InterfaceError) as exc:
            # Neon (or a transient network fault) closed the connection while
            # we were using it. Discard it, then try once more.
            read_pool.release(conn)
            conn = None
            if attempt >= MAX_ATTEMPTS:
                _log_timer(start, "QUERY_FAILED %s" % _short(sql))
                _TIMER_LOG.error("query failed after %d attempt(s): %s: %s",
                                 attempt, type(exc).__name__, _short(sql))
                raise DatabaseUnavailable(
                    "database connection failed while running %r: %s"
                    % (_short(sql), exc)
                ) from exc
            _TIMER_LOG.warning("query retry %d/%d after %s: %s",
                               attempt, MAX_ATTEMPTS, type(exc).__name__,
                               _short(sql))
            try:
                conn = read_pool.acquire()
            except DatabaseUnavailable:
                _log_timer(start, "QUERY_FAILED %s" % _short(sql))
                raise
        except BaseException:
            # Any other failure (a programming error in the SQL, a bad
            # parameter) still needs the connection returned before the error
            # reaches the caller.
            read_pool.release(conn)
            raise

    # Unreachable: the loop either returns or raises.
    raise DatabaseUnavailable("could not run %r" % _short(sql))
