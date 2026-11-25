import os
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
CONNECT_ARGS = dict(
    connect_timeout=20, keepalives=1, keepalives_idle=30,
    keepalives_interval=10, keepalives_count=3,
)


def _get_pool():
    """One shared pool: connections are opened once and reused (a new Neon connection is slow)."""
    global _pool
    if _pool is None:
        _pool = pool.ThreadedConnectionPool(
            1, 5, os.environ["DATABASE_URL"], cursor_factory=RealDictCursor,
            **CONNECT_ARGS)
    return _pool


def _get_read_pool():
    """The pool used by query(): autocommit connections for single statements."""
    global _read_pool
    if _read_pool is None:
        _read_pool = pool.ThreadedConnectionPool(
            1, 8, os.environ["DATABASE_URL"], cursor_factory=RealDictCursor,
            **CONNECT_ARGS)
    return _read_pool


@contextmanager
def connection():
    """Borrow a pooled connection. Commits on success, rolls back on error."""
    p = _get_pool()
    conn = p.getconn()
    try:
        yield conn
        conn.commit()
    except (OperationalError, InterfaceError):
        try:
            conn.close()          # dead connection: throw it away
        except Exception:
            pass
        raise
    except BaseException:
        conn.rollback()
        raise
    finally:
        p.putconn(conn, close=bool(conn.closed))


def connect():
    """A separate, non-pooled connection (kept for older code)."""
    return psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=RealDictCursor)


def query(sql, params=(), one=False):
    """Run one SQL statement. Returns rows (or one row if one=True).

    Autocommit, so a single statement is one round trip: on a remote database
    the BEGIN/COMMIT pair a transactional connection adds is the difference
    between a fast page and a slow one.
    """
    p = _get_read_pool()

    for attempt in (1, 2):
        conn = p.getconn()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
            p.putconn(conn, close=bool(conn.closed))
            return (rows[0] if rows else None) if one else rows
        except (OperationalError, InterfaceError):
            try:
                conn.close()      # Neon may have closed an idle connection
            except Exception:
                pass
            p.putconn(conn, close=True)
            if attempt == 2:
                raise
        except BaseException:
            p.putconn(conn, close=bool(conn.closed))
            raise


def warm():
    """Run one cheap statement, so the database connection stays usable.

    Neon suspends its compute after a few idle minutes; the next query then
    waits several seconds while it starts again. A ping every few minutes
    keeps both the pooled connection and the compute warm.
    """
    try:
        query("SELECT 1")
    except Exception:
        pass
