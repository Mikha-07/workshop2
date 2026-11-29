"""Print the current database state: row counts, document paths, leftovers."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from db import query

print("== counts ==")
for table in ("users", "student", "company", "committee", "vacancy", "application",
              "student_cv", "match_result", "match_config", "interview", "offer",
              "placement", "notification", "skill"):
    print("  %-16s %s" % (table, query("SELECT COUNT(*) AS n FROM " + table, one=True)["n"]))

print("\n== leftover test rows ==")
print("  audit users:",
      [r["email"] for r in query("SELECT email FROM users WHERE email LIKE %s", ("audit.%@li-match.test",))])
print("  audit vacancies:",
      [r["title"] for r in query("SELECT title FROM vacancy WHERE title LIKE %s", ("Audit %",))])

print("\n== documents in the database ==")
broken = 0
for row in query("SELECT cv_id, student_id, file_path FROM student_cv ORDER BY cv_id"):
    path = row["file_path"] or ""
    full = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        *path.replace("\\", "/").split("/"))
    ok = os.path.isfile(full)
    if not ok:
        broken += 1
        print("  MISSING cv_id=%s student_id=%s path=%s" % (row["cv_id"], row["student_id"], path))
print("  student_cv rows with a file on disk: %d of %d"
      % (query("SELECT COUNT(*) AS n FROM student_cv", one=True)["n"] - broken,
         query("SELECT COUNT(*) AS n FROM student_cv", one=True)["n"]))

for row in query("SELECT company_id, ssm_doc_path, logo_path FROM company ORDER BY company_id"):
    print("  company %s ssm=%s logo=%s" % (row["company_id"], row["ssm_doc_path"], row["logo_path"]))

print("\n== vacancies by status ==")
for row in query("SELECT status, COUNT(*) AS n FROM vacancy GROUP BY status ORDER BY status"):
    print("  %-12s %s" % (row["status"], row["n"]))

print("\n== vacancies whose end date has passed but are still open ==")
for row in query("""
    SELECT vacancy_id, title, status, end_date FROM vacancy
    WHERE end_date IS NOT NULL AND end_date < current_date AND status='published'
    ORDER BY vacancy_id
"""):
    print("  ", dict(row))

print("\n== private folder ==")
root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "private_uploads")
for dirpath, _dirs, files in os.walk(root):
    print("  %-40s %d file(s)" % (os.path.relpath(dirpath, root), len(files)))
