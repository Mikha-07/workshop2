"""Investigation-only: dangling CV rows + orphan files.
DO NOT modify the DB or files. Read-only.
"""
import os, sys, json, datetime, shutil
from pathlib import Path
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

BASE = os.path.dirname(os.path.abspath(__file__))
CV_DIR = os.path.join(BASE, "private_uploads", "cvs")

def iso(ts):
    if ts is None:
        return None
    try:
        return datetime.datetime.fromtimestamp(float(ts), tz=datetime.timezone.utc).isoformat()
    except Exception:
        return ts

def run():
    out = []
    def p(*args, **kw):
        line = "  " + " ".join(str(a) for a in args)
        out.append(line)
        print(line, **kw)

    with db.connection() as conn:
        cur = conn.cursor()

        # ---- schema ----
        cur.execute("SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_name=%s ORDER BY ordinal_position;", ('student_cv',))
        cols = [r['column_name'] for r in cur.fetchall()]
        p("student_cv columns:", cols)

        cur.execute("SELECT count(*) AS n FROM student_cv;")
        total = cur.fetchone()['n']
        p("student_cv total rows:", total)

        # ---- 1. The rows NOT pointing at private_uploads/cvs/ (the dangling ones) ----
        cur.execute("""
            SELECT cv_id, student_id, file_path, file_type, is_active, parse_status, parsed_text, uploaded_at
            FROM student_cv
            WHERE file_path NOT LIKE 'private_uploads/cvs/%'
            ORDER BY cv_id;
        """)
        dangling = [dict(r) for r in cur.fetchall()]
        p("\n=== 1. Dangling rows (NOT in private_uploads/cvs/) — %d rows ===" % len(dangling))
        for d in dangling:
            pt = d.get('parsed_text')
            pt_snip = (pt[:120] + "...[len=%d]" % len(pt)) if isinstance(pt, str) and len(pt) > 120 else pt
            p("  cv_id=%s  student_id=%s  file_path=%r  file_type=%s  is_active=%s  parse_status=%s  uploaded_at=%s  parsed_text_len=%s"
              % (d['cv_id'], d['student_id'], d['file_path'], d['file_type'], d['is_active'], d['parse_status'], iso(d['uploaded_at']), len(pt) if pt else 0))

        # ---- 2. Per-student view for affected students ----
        affected = sorted({d['student_id'] for d in dangling})
        p("\n=== 2. Affected student_ids:", affected, "===")
        for sid in affected:
            cur.execute("""
                SELECT cv_id, student_id, file_path, file_type, is_active, parse_status, uploaded_at
                FROM student_cv
                WHERE student_id=%s
                ORDER BY is_active DESC, cv_id;
            """, (sid,))
            rows = [dict(r) for r in cur.fetchall()]
            p("\n  -- student_id=%s: %d CV row(s) --" % (sid, len(rows)))
            for r in rows:
                p("    cv_id=%s  file_path=%r  is_active=%s  parse_status=%s  uploaded_at=%s"
                  % (r['cv_id'], r['file_path'], r['is_active'], r['parse_status'], iso(r['uploaded_at'])))

        # Also show student 74 (demo student) and 100, 122 for context
        for sid in (74, 100, 122):
            cur.execute("""
                SELECT cv_id, student_id, file_path, file_type, is_active, parse_status, uploaded_at
                FROM student_cv
                WHERE student_id=%s
                ORDER BY is_active DESC, cv_id;
            """, (sid,))
            rows = [dict(r) for r in cur.fetchall()]
            if rows:
                p("\n  -- student_id=%s: %d CV row(s) (context) --" % (sid, len(rows)))
                for r in rows:
                    p("    cv_id=%s  file_path=%r  is_active=%s  parse_status=%s  uploaded_at=%s"
                      % (r['cv_id'], r['file_path'], r['is_active'], r['parse_status'], iso(r['uploaded_at'])))

        # ---- 3. Cross-reference: does each DB row's file exist on disk? ----
        cur.execute("""
            SELECT cv_id, student_id, file_path, is_active, parse_status, uploaded_at
            FROM student_cv
            ORDER BY cv_id;
        """)
        all_rows = [dict(r) for r in cur.fetchall()]
        db_paths = set()
        missing_on_disk = []
        for r in all_rows:
            fp = r['file_path']
            db_paths.add(fp)
            full = _resolve(fp)
            if full is None:
                missing_on_disk.append(r)
        p("\n=== 3. DB rows whose file is NOT on disk — %d rows ===" % len(missing_on_disk))
        for r in missing_on_disk:
            p("  cv_id=%s  student_id=%s  file_path=%r  is_active=%s  parse_status=%s  uploaded_at=%s"
              % (r['cv_id'], r['student_id'], r['file_path'], r['is_active'], r['parse_status'], iso(r['uploaded_at'])))

        # ---- 4. Orphan files: files on disk with no DB row ----
        if os.path.isdir(CV_DIR):
            disk_files = set()
            file_stats = {}
            for entry in sorted(os.listdir(CV_DIR)):
                if entry.startswith('.') or not os.path.isfile(os.path.join(CV_DIR, entry)):
                    continue
                # store path as "private_uploads/cvs/<name>" to match DB convention
                stored = "private_uploads/cvs/" + entry
                disk_files.add(stored)
                st = os.stat(os.path.join(CV_DIR, entry))
                file_stats[stored] = {
                    "name": entry,
                    "size": st.st_size,
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).isoformat(),
                    "suffix": os.path.splitext(entry)[1],
                }
            p("\n=== 4. Files on disk in private_uploads/cvs/ — %d files ===" % len(disk_files))
            orphans = disk_files - db_paths
            p("  Orphans (no DB row): %d files" % len(orphans))
            p("  Referenced by DB: %d files" % len(disk_files & db_paths))
            p("\n  --- Orphan files ---")
            for fp in sorted(orphans):
                s = file_stats[fp]
                p("    %s  size=%d  mtime=%s" % (s['name'], s['size'], s['mtime']))
            p("\n  --- Files on disk that ARE referenced by DB ---")
            for fp in sorted(disk_files & db_rows_paths(all_rows)):
                s = file_stats[fp]
                p("    %s  size=%d  mtime=%s" % (s['name'], s['size'], s['mtime']))
        else:
            p("\nprivate_uploads/cvs/ does not exist")

        # ---- 5. Other tables referencing cv_id ----
        cur.execute("""
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema='public'
              AND column_name IN ('cv_id', 'student_cv_id', 'cv_row_id')
            ORDER BY table_name, column_name;
        """)
        refs = [dict(r) for r in cur.fetchall()]
        p("\n=== 5. Columns named cv_id / student_cv_id / cv_row_id in public schema ===")
        if refs:
            for r in refs:
                p("  %s.%s" % (r['table_name'], r['column_name']))
        else:
            p("  (none)")

        # ---- 6. Constraints on student_cv ----
        cur.execute("""
            SELECT tc.constraint_name, tc.table_name, tc.constraint_type,
                   kcu.column_name, ccu.table_name AS ref_table, ccu.column_name AS ref_column
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name
            LEFT JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name=tc.constraint_name
            WHERE tc.table_name='student_cv'
            ORDER BY tc.constraint_type, tc.constraint_name;
        """)
        cons = [dict(r) for r in cur.fetchall()]
        p("\n=== 6. Constraints on student_cv ===")
        for c in cons:
            p("  %s  type=%s  column=%s  ref=%s.%s" % (c['constraint_name'], c['constraint_type'], c['column_name'], c['ref_table'], c['ref_column']))

        conn.commit()

    return out, dangling, affected, missing_on_disk

def _resolve(file_path):
    """Return the absolute path a stored file_path points to, or None."""
    if not file_path:
        return None
    rel = str(file_path).replace("\\", "/").strip()
    if rel.startswith("static/private/"):
        rel = "private_uploads/" + rel[len("static/private/"):]
    if not rel.startswith("private_uploads/"):
        return None
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    if parts[:1] != ["private_uploads"]:
        return None
    candidate = os.path.abspath(os.path.join(BASE, *parts))
    root = os.path.abspath(os.path.join(BASE, "private_uploads"))
    if candidate != root and not candidate.startswith(root + os.sep):
        return None
    if not os.path.isfile(candidate):
        return None
    return candidate

def db_rows_paths(rows):
    return set(r['file_path'] for r in rows)

if __name__ == "__main__":
    out, dangling, affected, missing_on_disk = run()
    print("\n=== SUMMARY ===")
    print("Total student_cv rows:", len([l for l in out if 'student_cv total' in l]))
