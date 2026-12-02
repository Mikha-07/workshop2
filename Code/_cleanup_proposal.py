#!/usr/bin/env python3
"""
Cleanup proposal for LI-Match AI dangling CV rows and orphan files.

DESTRUCTIVE OPERATIONS ARE DISABLED BY DEFAULT.
Run with --execute only after reviewing the proposed list and entering
explicit confirmation.

What this script addresses
--------------------------
* 4 student_cv rows whose file_path points at the retired uploads/ layout
  and whose files are no longer on disk:
    cv_id 63  student_id 88  file_path uploads/cv/87626bbe...pdf  is_active=False  parse_status=parsed
    cv_id 64  student_id 88  file_path uploads/cv/ad0a5d3c...pdf  is_active=False  parse_status=parsed
    cv_id 68  student_id 88  file_path uploads/cv/b46946f5...pdf  is_active=True   parse_status=parsed  (the student's active CV)
    cv_id 75  student_id 100 file_path uploads/cvs/cv_100_b116...pdf is_active=False parse_status=failed

* 18 files in private_uploads/cvs/ with no matching student_cv row:
    16 x cv_100_*.pdf (193 bytes each, 2026-11-30 .. 2026-12-02)
    2  x cv_74_*.pdf  (25 bytes each, 2026-11-29)

Safety notes
------------
* student_cv.cv_id is referenced by two foreign keys:
    application.cv_id      -> student_cv.cv_id   (application_cv_id_fkey)
    cv_extraction.cv_id    -> student_cv.cv_id   (cv_extraction_cv_id_fkey)
  Both are RESTRICT delete by default (no ON DELETE CASCADE was found), so
  deleting a student_cv row would fail while those child rows exist. The
  cross-table check (run as part of this script) re-verifies that no
  application/cv_extraction rows point at the rows we propose to delete, so
  the DELETEs are safe at execution time. This is re-checked inside the
  transaction right before the DELETE, so a concurrent write cannot sneak in.

* cv_extraction has 3 rows for cv_id 63, 64, 68 (review_status='pending_review').
  The proposal deletes those child rows first (inside the same transaction),
  then deletes the parent student_cv rows. application has 0 rows for these ids.

* cv_id 68 is student 88's ACTIVE cv. The affected student (88) already has
  the same content stored under cv_id 64 (same parsed_text), so deleting 68
  leaves the student with no active CV. The safest recovery is to re-upload
  for student 88 after cleanup, or to mark cv_id 64 active. The script does
  NOT do either automatically; it only removes the dangling records and files.

* student 100 already has cv_id 78 (active, parsed, on disk) and cv_id 77
  (failed, on disk), so removing cv_id 75 leaves student 100 with valid CVs.

Dry-run mode (default)
----------------------
* Prints the full proposed operation list.
* Does NOT touch the database or the filesystem.
* Exits 0.

Execute mode (--execute, with confirmation)
--------------------------------------------
* Re-runs the read-only investigation to get the current list.
* For each proposed DELETE, re-checks that no child rows exist in the
  transaction that will perform the delete.
* For each proposed file deletion, copies the file to a recovery folder
  (private_uploads/cvs/_cleanup_recovery/<timestamp>/) before deleting it.
* Logs every operation to stdout and to a log file.
* Wraps each student_cv delete (with its cv_extraction children) in a
  transaction so a failure rolls back that student's changes only.
* Asks for explicit confirmation before any destructive step.

DO NOT run with --execute without reading the dry-run output first.
"""
from __future__ import annotations

import argparse
import datetime
import logging
import os
import shutil
import sys
import uuid
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
CV_DIR = os.path.join(HERE, "private_uploads", "cvs")
RECOVERY_ROOT = os.path.join(CV_DIR, "_cleanup_recovery")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOG = logging.getLogger("cleanup")
LOG.setLevel(logging.DEBUG)

_console = logging.StreamHandler(sys.stdout)
_console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
LOG.addHandler(_console)


def add_file_handler(path):
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    LOG.addHandler(handler)
    return handler


# ---------------------------------------------------------------------------
# Database access (read-only investigation + transacted deletes)
# ---------------------------------------------------------------------------
def db_rows_not_in_cvs():
    """student_cv rows whose file_path does not point at private_uploads/cvs/."""
    import db
    with db.connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT cv_id, student_id, file_path, file_type, is_active, parse_status, uploaded_at
            FROM student_cv
            WHERE file_path NOT LIKE 'private_uploads/cvs/%'
            ORDER BY cv_id;
        """)
        return [dict(r) for r in cur.fetchall()]


def db_rows_missing_on_disk():
    """student_cv rows whose file_path does not resolve to an existing file."""
    import db
    from uploads import cv_full_path
    with db.connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT cv_id, student_id, file_path, file_type, is_active, parse_status, uploaded_at
            FROM student_cv
            ORDER BY cv_id;
        """)
        out = []
        for r in cur.fetchall():
            d = dict(r)
            if cv_full_path(d["file_path"]) is None:
                out.append(d)
        return out


def db_disk_files():
    """Set of stored paths (private_uploads/cvs/<name>) for files on disk."""
    if not os.path.isdir(CV_DIR):
        return set(), {}
    present = set()
    stats = {}
    for name in sorted(os.listdir(CV_DIR)):
        if name.startswith(".") or not os.path.isfile(os.path.join(CV_DIR, name)):
            continue
        stored = "private_uploads/cvs/" + name
        present.add(stored)
        st = os.stat(os.path.join(CV_DIR, name))
        stats[stored] = {
            "name": name,
            "size": st.st_size,
            "mtime": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).isoformat(),
        }
    return present, stats


def db_all_cv_paths():
    """Set of file_path values currently in student_cv."""
    import db
    with db.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT file_path FROM student_cv;")
        return {r["file_path"] for r in cur.fetchall()}


def db_child_counts(cv_ids):
    """For each table that references student_cv.cv_id, count child rows."""
    import db
    from psycopg2.sql import Identifier, SQL
    with db.connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema='public'
              AND column_name IN ('cv_id','student_cv_id')
            ORDER BY table_name, column_name;
        """)
        tables = [(r["table_name"], r["column_name"]) for r in cur.fetchall()]
        out = {}
        for tbl, col in tables:
            sql = SQL("SELECT count(*) AS n FROM {t} WHERE {c} = ANY(%s::int[]);").format(
                t=Identifier(tbl), c=Identifier(col))
            cur.execute(sql.as_string(conn), (cv_ids,))
            out[(tbl, col)] = cur.fetchone()["n"]
        return out


def db_cv_extraction_for(cv_ids):
    """cv_extraction rows for the given cv_ids, current at check time."""
    import db
    with db.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT extraction_id, cv_id, extracted_name, review_status, confirmed_at "
                    "FROM cv_extraction WHERE cv_id = ANY(%s::int[]) ORDER BY extraction_id;", (cv_ids,))
        return [dict(r) for r in cur.fetchall()]


def db_application_for(cv_ids):
    """application rows for the given cv_ids, current at check time."""
    import db
    with db.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT count(*) AS n FROM application WHERE cv_id = ANY(%s::int[]);", (cv_ids,))
        return cur.fetchone()["n"]


def transacted_delete_cv_and_children(cv_id, student_id, extraction_ids):
    """Delete cv_extraction children + the student_cv row, in one transaction.

    Re-checks child counts inside the transaction immediately before deleting,
    so a concurrent writer cannot introduce child rows under us.
    """
    import db
    with db.connection() as conn:
        cur = conn.cursor()
        # Re-verify no application rows and no new cv_extraction rows.
        cur.execute("SELECT count(*) AS n FROM cv_extraction WHERE cv_id = %s;", (cv_id,))
        ce_n = cur.fetchone()["n"]
        cur.execute("SELECT count(*) AS n FROM application WHERE cv_id = %s;", (cv_id,))
        app_n = cur.fetchone()["n"]
        if ce_n != len(extraction_ids):
            raise RuntimeError(
                "cv_id {} now has {} cv_extraction rows, expected {}; aborting delete".format(
                    cv_id, ce_n, len(extraction_ids)))
        if app_n != 0:
            raise RuntimeError(
                "cv_id {} now has {} application rows, expected 0; aborting delete".format(
                    cv_id, app_n))

        # Delete children first.
        for eid in extraction_ids:
            cur.execute("DELETE FROM cv_extraction WHERE extraction_id = %s;", (eid,))
            LOG.info("DELETE cv_extraction.extraction_id=%s (cv_id=%s)", eid, cv_id)

        # Then the parent.
        cur.execute("DELETE FROM student_cv WHERE cv_id = %s AND student_id = %s;",
                    (cv_id, student_id))
        if cur.rowcount != 1:
            raise RuntimeError(
                "DELETE student_cv cv_id={} affected {} rows (expected 1); rolled back".format(
                    cv_id, cur.rowcount))
        LOG.info("DELETE student_cv.cv_id=%s (student_id=%s)", cv_id, student_id)
        conn.commit()
        LOG.info("COMMIT delete of cv_id=%s", cv_id)


def recover_and_delete_file(stored_path, recovery_dir):
    """Copy a file to the recovery dir, then delete the original.

    Returns (recovered_path, deleted_original_path).
    """
    full = _resolve(stored_path)
    if full is None or not os.path.isfile(full):
        raise RuntimeError("file not on disk for deletion: %s" % stored_path)

    Recovery = Path(RECOVERY_ROOT)
    Recovery.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    name = os.path.basename(stored_path)
    dest_name = "{}_{}_{}".format(ts, uuid.uuid4().hex[:8], name)
    dest = Recovery / dest_name
    shutil.copy2(full, dest)
    LOG.info("RECOVERED %s -> %s", stored_path, str(dest))

    os.remove(full)
    LOG.info("DELETED %s", stored_path)
    return str(dest), full


def _resolve(file_path):
    """Absolute path behind a stored file_path, or None. Mirrors uploads._resolve_private."""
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
    candidate = os.path.abspath(os.path.join(HERE, *parts))
    root = os.path.abspath(os.path.join(HERE, "private_uploads"))
    if candidate != root and not candidate.startswith(root + os.sep):
        return None
    if not os.path.isfile(candidate):
        return None
    return candidate


# ---------------------------------------------------------------------------
# Investigation (read-only) — builds the proposed operation list
# ---------------------------------------------------------------------------
def investigate():
    dangling = db_rows_not_in_cvs()
    missing_on_disk = db_rows_missing_on_disk()
    disk_files, disk_stats = db_disk_files()
    db_paths = db_all_cv_paths()

    dangling_ids = {r["cv_id"] for r in dangling}
    missing_ids = {r["cv_id"] for r in missing_on_disk}
    target_ids = sorted(dangling_ids & missing_ids)

    orphan_files = sorted(disk_files - db_paths)

    ce_rows = db_cv_extraction_for(target_ids)
    ce_by_cv = {}
    for r in ce_rows:
        ce_by_cv.setdefault(r["cv_id"], []).append(r)

    app_n = db_application_for(target_ids)

    return {
        "dangling_rows": dangling,
        "missing_on_disk_rows": missing_on_disk,
        "target_ids": target_ids,
        "orphan_files": orphan_files,
        "disk_stats": disk_stats,
        "cv_extraction_rows": ce_rows,
        "cv_extraction_by_cv": ce_by_cv,
        "application_child_count": app_n,
        "disk_total": len(disk_files),
        "db_total": len(db_paths),
    }


def print_investigation_findings(f):
    LOG.info("=" * 78)
    LOG.info("CLEANUP INVESTIGATION (read-only) — %s", datetime.datetime.now(datetime.timezone.utc).isoformat())
    LOG.info("=" * 78)
    LOG.info("student_cv total rows (file_path set): %d", f["db_total"])
    LOG.info("files on disk in private_uploads/cvs/: %d", f["disk_total"])
    LOG.info("orphan files (on disk, no DB row): %d", len(f["orphan_files"]))
    LOG.info("")

    LOG.info("--- Dangling student_cv rows (not in private_uploads/cvs/) ---")
    for r in f["dangling_rows"]:
        LOG.info("  cv_id=%(cv_id)s  student_id=%(student_id)s  file_path=%(file_path)s "
                 "is_active=%(is_active)s  parse_status=%(parse_status)s  uploaded_at=%(uploaded_at)s",
                 r)
    LOG.info("")

    LOG.info("--- Dangling rows whose file is NOT on disk (proposed for DB delete) ---")
    for cv_id in f["target_ids"]:
        row = next(r for r in f["dangling_rows"] if r["cv_id"] == cv_id)
        ce = f["cv_extraction_by_cv"].get(cv_id, [])
        LOG.info("  cv_id=%s  student_id=%s  file_path=%s  is_active=%s  parse_status=%s  uploaded_at=%s",
                 cv_id, row["student_id"], row["file_path"], row["is_active"], row["parse_status"],
                 row["uploaded_at"])
        LOG.info("    cv_extraction children: %d", len(ce))
        for e in ce:
            LOG.info("      extraction_id=%s  extracted_name=%s  review_status=%s",
                     e["extraction_id"], e["extracted_name"], e["review_status"])
    LOG.info("")
    LOG.info("application child rows for these cv_ids: %d (must be 0 to delete safely)", f["application_child_count"])
    LOG.info("cv_extraction child rows for these cv_ids: %d", len(f["cv_extraction_rows"]))
    LOG.info("")

    LOG.info("--- Orphan files (proposed for deletion after recovery copy) ---")
    for fp in f["orphan_files"]:
        s = f["disk_stats"].get(fp, {})
        LOG.info("  %-45s size=%-8d mtime=%s", s.get("name", fp), s.get("size", 0), s.get("mtime", "?"))
    LOG.info("")

    LOG.info("--- Recovery location for file deletions ---")
    LOG.info("  %s", RECOVERY_ROOT)
    LOG.info("")

    # Per-student recovery note
    LOG.info("--- Per-student recovery notes ---")
    students = {}
    for r in f["dangling_rows"]:
        students.setdefault(r["student_id"], []).append(r)
    for sid, rows in sorted(students.items()):
        active = [r for r in rows if r["is_active"]]
        on_disk = [r for r in rows if _resolve(r["file_path"]) is not None]
        LOG.info("  student_id=%s: %d dangling row(s)" % (sid, len(rows)))
        if active:
            LOG.info("    ACTIVE dangling row: cv_id=%s (file not on disk)", active[0]["cv_id"])
        if on_disk:
            LOG.info("    dangling row still on disk: cv_id=%s", [r["cv_id"] for r in on_disk])
        import db
        with db.connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT cv_id, file_path, is_active, parse_status FROM student_cv "
                        "WHERE student_id=%s AND file_path LIKE 'private_uploads/cvs/%%' "
                        "ORDER BY is_active DESC, cv_id;", (sid,))
            alts = [dict(r) for r in cur.fetchall()]
        if alts:
            LOG.info("    alternative CVs on disk for this student:")
            for a in alts:
                LOG.info("      cv_id=%s  file_path=%s  is_active=%s  parse_status=%s", a["cv_id"], a["file_path"], a["is_active"], a["parse_status"])
        else:
            LOG.info("    NO alternative CV on disk for this student — re-upload required after cleanup")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def execute(f):
    LOG.info("=" * 78)
    LOG.info("EXECUTING CLEANUP — %s", datetime.datetime.now(datetime.timezone.utc).isoformat())
    LOG.info("=" * 78)

    now_dangling = db_rows_not_in_cvs()
    now_missing = db_rows_missing_on_disk()
    now_dangling_ids = {r["cv_id"] for r in now_dangling}
    now_missing_ids = {r["cv_id"] for r in now_missing}
    now_target = sorted(now_dangling_ids & now_missing_ids)

    if now_target != f["target_ids"]:
        LOG.warning("Target cv_id set changed since investigation: %s -> %s",
                    f["target_ids"], now_target)
        LOG.info("Re-running full investigation to get current list...")
        fresh = investigate()
        now_target = fresh["target_ids"]

    LOG.info("Target cv_ids for DB deletion: %s", now_target)

    students = {}
    for cv_id in now_target:
        row = next(r for r in now_dangling if r["cv_id"] == cv_id)
        students.setdefault(row["student_id"], []).append(row)

    for sid, rows in sorted(students.items()):
        LOG.info("--- student_id=%s ---", sid)
        for row in rows:
            cv_id = row["cv_id"]
            ce = db_cv_extraction_for([cv_id])
            eids = [e["extraction_id"] for e in ce]
            LOG.info("Preparing to delete cv_id=%s (student_id=%s), %d cv_extraction child(s)",
                     cv_id, sid, len(eids))
            try:
                transacted_delete_cv_and_children(cv_id, sid, eids)
            except Exception as e:
                LOG.error("FAILED to delete cv_id=%s: %s", cv_id, e)
                raise
        LOG.info("student_id=%s done", sid)

    LOG.info("--- orphan file deletions ---")
    recovered = []
    for fp in f["orphan_files"]:
        try:
            dest, orig = recover_and_delete_file(fp, RECOVERY_ROOT)
            recovered.append((dest, orig))
        except Exception as e:
            LOG.error("FAILED to delete %s: %s", fp, e)
            raise
    LOG.info("%d file(s) recovered + deleted", len(recovered))

    LOG.info("--- final verification ---")
    after_dangling = db_rows_not_in_cvs()
    after_missing = db_rows_missing_on_disk()
    after_disk, _ = db_disk_files()
    after_db_paths = db_all_cv_paths()
    LOG.info("student_cv rows not in private_uploads/cvs/ after: %d (expected 0)",
             len(after_dangling))
    LOG.info("student_cv rows missing on disk after: %d (expected 0)", len(after_missing))
    LOG.info("files on disk after: %d (expected %d)", len(after_disk), f["disk_total"] - len(f["orphan_files"]))
    LOG.info("orphan files after: %d (expected 0)", len(after_disk - after_db_paths))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def confirm(prompt):
    while True:
        try:
            reply = input(prompt + " ").strip().lower()
        except EOFError:
            return False
        if reply in ("y", "yes"):
            return True
        if reply in ("n", "no", ""):
            return False
        print("Please answer yes or no.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true",
                        help="Perform the destructive operations (default: dry-run)")
    parser.add_argument("--log-file", default=None,
                        help="Also write a log file at this path")
    parser.add_argument("--assume-yes", action="store_true",
                        help="Skip the confirmation prompt (still requires --execute)")
    args = parser.parse_args()

    if not args.execute:
        LOG.info("DRY-RUN MODE — no database or file changes will be made.")
        LOG.info("Re-run with --execute after reviewing this output.")
        LOG.info("")

    if args.log_file:
        add_file_handler(args.log_file)
        LOG.info("Log file: %s", args.log_file)

    f = investigate()
    print_investigation_findings(f)

    if not args.execute:
        LOG.info("--- Proposed operation list ---")
        LOG.info("DB deletes (transacted, with re-check inside the transaction):")
        for cv_id in f["target_ids"]:
            row = next(r for r in f["dangling_rows"] if r["cv_id"] == cv_id)
            ce = f["cv_extraction_by_cv"].get(cv_id, [])
            LOG.info("  DELETE cv_extraction(%d rows) + student_cv.cv_id=%s "
                     "(student_id=%s, is_active=%s)",
                     len(ce), cv_id, row["student_id"], row["is_active"])
        LOG.info("File deletions (each preceded by a recovery copy):")
        for fp in f["orphan_files"]:
            s = f["disk_stats"].get(fp, {})
            LOG.info("  RECOVER+COPY %s -> %s/_cleanup_recovery/<ts>_<uuid>_%s  THEN  DELETE %s",
                     s.get("name", fp), os.path.basename(CV_DIR),
                     s.get("name", fp), s.get("name", fp))
        LOG.info("")
        LOG.info("Recovery copies are kept under: %s", RECOVERY_ROOT)
        LOG.info("Total proposed DB deletes: %d row(s) across %d student(s)",
                 len(f["target_ids"]), len(set(r["student_id"] for r in f["dangling_rows"] if r["cv_id"] in f["target_ids"])))
        LOG.info("Total proposed file deletions: %d file(s)", len(f["orphan_files"]))
        LOG.info("")
        LOG.info("WARNING: cv_id 68 (student 88) is the student's ACTIVE cv and its file is not on disk.")
        LOG.info("After deletion, student 88 will have NO active CV. Re-upload or mark cv_id 64 active manually.")
        LOG.info("")
        LOG.info("Exiting cleanly (dry-run).")
        return 0

    LOG.info("EXECUTE MODE — destructive operations will be performed.")
    LOG.info("")

    if not args.assume_yes:
        if not confirm("Type YES to proceed with the proposed cleanup"):
            LOG.info("Aborted by user.")
            return 0

    if not confirm("Type YES again to confirm deletion of %d DB row(s) and %d file(s)"
                  % (len(f["target_ids"]), len(f["orphan_files"]))):
        LOG.info("Aborted by user.")
        return 0

    try:
        execute(f)
    except Exception as e:
        LOG.error("Cleanup failed: %s", e)
        return 2

    LOG.info("Cleanup complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
