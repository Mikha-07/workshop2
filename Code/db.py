import os
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()


def connect():
    return psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=RealDictCursor)


def query(sql, params=(), one=False):
    """Run one SQL statement. Returns rows (or one row if one=True)."""
    conn = connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
        return (rows[0] if rows else None) if one else rows
    finally:
        conn.close()