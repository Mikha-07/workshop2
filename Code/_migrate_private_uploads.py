"""Move private documents out of static/ and rewrite the stored paths.

static/ is served by Flask, so static/private/ was never private: any browser
could fetch /static/private/cvs/<name>.pdf. This moves every stored document to
private_uploads/ (outside the served tree) and points the database at the new
location.

It is safe to run twice: an existing file in private_uploads/ is never
overwritten, and a row already pointing at private_uploads/ is left alone.
Nothing is deleted from disk except the now-empty static/private/ directory.

Run:  py _migrate_private_uploads.py            (report only, changes nothing)
      py _migrate_private_uploads.py --apply    (move files and update rows)
"""
import os
import shutil
import sys

from db import query
from uploads import CV_PRIVATE_DIR, LOGO_PRIVATE_DIR, PRIVATE_ROOT, SSM_PRIVATE_DIR

BASE = os.path.dirname(os.path.abspath(__file__))
APPLY = "--apply" in sys.argv

LEGACY_ROOT = os.path.join(BASE, "static", "private")
PUBLIC_ROOT = os.path.join(BASE, "static", "uploads")

TARGETS = {
    "cvs": CV_PRIVATE_DIR,
    "ssm": SSM_PRIVATE_DIR,
    "logos": LOGO_PRIVATE_DIR,
}


def move_file(src, kind):
    """Copy one file into private_uploads/<kind>/, keeping its name."""
    if not os.path.isfile(src):
        return None
    dest_dir = TARGETS[kind]
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(src))
    if os.path.exists(dest):
        return "private_uploads/%s/%s" % (kind, os.path.basename(dest))
    if APPLY:
        shutil.copy2(src, dest)
    return "private_uploads/%s/%s" % (kind, os.path.basename(dest))


def find_in_new(kind, basename):
    candidate = os.path.join(TARGETS[kind], basename)
    if os.path.isfile(candidate):
        return "private_uploads/%s/%s" % (kind, basename)
    return None


print("Mode:", "APPLY" if APPLY else "REPORT ONLY (pass --apply to change)")

# ---- 1. files on disk -------------------------------------------------
moved = []

for kind in TARGETS:
    for root in (os.path.join(LEGACY_ROOT, kind), os.path.join(PUBLIC_ROOT, kind)):
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            src = os.path.join(root, name)
            if not os.path.isfile(src):
                continue
            new = move_file(src, kind)
            moved.append((os.path.relpath(src, BASE), new))

print("\nFiles copied into private_uploads/: %d" % len(moved))
for src, dest in moved:
    print("  %-58s -> %s" % (src, dest))

# ---- 2. student_cv rows ----------------------------------------------
print("\n== student_cv ==")
rows = query("SELECT cv_id, student_id, file_path FROM student_cv ORDER BY cv_id")
missing = []

for row in rows:
    path = row["file_path"] or ""
    normalised = path.replace("\\", "/")
    base = os.path.basename(normalised)

    if normalised.startswith("private_uploads/"):
        full = os.path.join(BASE, *normalised.split("/"))
        if os.path.isfile(full):
            continue
        found = find_in_new("cvs", base)
        if found and APPLY:
            query("UPDATE student_cv SET file_path=%s WHERE cv_id=%s", (found, row["cv_id"]))
        missing.append((row["cv_id"], row["student_id"], path))
        continue

    found = find_in_new("cvs", base)
    if found:
        print("  cv_id=%s -> %s" % (row["cv_id"], found))
        if APPLY:
            query("UPDATE student_cv SET file_path=%s WHERE cv_id=%s", (found, row["cv_id"]))
    else:
        missing.append((row["cv_id"], row["student_id"], path))

print("Rows whose file is not on disk: %d" % len(missing))
for cv_id, student_id, path in missing:
    print("  cv_id=%s student_id=%s path=%s" % (cv_id, student_id, path))

# ---- 3. company documents --------------------------------------------
print("\n== company ==")
for row in query("SELECT company_id, ssm_doc_path, logo_path FROM company ORDER BY company_id"):
    updates = {}

    for column, kind in (("ssm_doc_path", "ssm"), ("logo_path", "logos")):
        path = row[column]
        if not path:
            continue
        normalised = path.replace("\\", "/")
        if normalised.startswith("private_uploads/"):
            if os.path.isfile(os.path.join(BASE, *normalised.split("/"))):
                continue
        found = find_in_new(kind, os.path.basename(normalised))
        if found:
            updates[column] = found
        else:
            print("  company_id=%s %s missing: %s" % (row["company_id"], column, path))

    for column, value in updates.items():
        print("  company_id=%s %s -> %s" % (row["company_id"], column, value))
        if APPLY:
            query("UPDATE company SET %s=%%s WHERE company_id=%%s" % column,
                  (value, row["company_id"]))

# ---- 4. remove the empty legacy folder -------------------------------
if APPLY and os.path.isdir(LEGACY_ROOT):
    leftovers = [f for _d, _s, fs in os.walk(LEGACY_ROOT) for f in fs]
    if leftovers:
        print("\nstatic/private/ still holds %d file(s); left in place." % len(leftovers))
    else:
        shutil.rmtree(LEGACY_ROOT)
        print("\nRemoved the empty static/private/ directory.")

print("\nDone.", "" if APPLY else "Re-run with --apply to write the changes.")
