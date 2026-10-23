
from pathlib import Path
import os
import psycopg
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

database_url = os.getenv("DATABASE_URL")

try:
    with psycopg.connect(database_url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                ORDER BY table_name;
            """)

            tables = cur.fetchall()

            print("Connected to Neon successfully!")
            print("\nTables in your database:")

            if tables:
                for table in tables:
                    print("-", table[0])
            else:
                print("No tables found yet.")

except Exception as error:
    print("Error:", error)
