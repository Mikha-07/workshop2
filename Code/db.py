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


def _get_pool():
    """One shared pool: connections are opened once and reused (a new Neon connection is slow)."""
    global _pool
    if _pool is None:
        _pool = pool.ThreadedConnectionPool(
            1, 5, os.environ["DATABASE_URL"], cursor_factory=RealDictCursor,
            connect_timeout=20, keepalives=1, keepalives_idle=30,
            keepalives_interval=10, keepalives_count=3)
    return _pool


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
    """Run one SQL statement. Returns rows (or one row if one=True)."""
    for attempt in (1, 2):
        try:
            with connection() as conn, conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
            return (rows[0] if rows else None) if one else rows
        except (OperationalError, InterfaceError):
            if attempt == 2:      # Neon may have closed an idle connection: retry once
                raise