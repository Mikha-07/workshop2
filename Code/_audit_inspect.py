"""Read-only audit of the live database. Changes nothing."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()
from db import query

print("=== users columns ===")
for r in query("""
    SELECT column_name, data_type, column_default, is_nullable
    FROM information_schema.columns WHERE table_name='users' ORDER BY ordinal_position
"""):
    print(r["column_name"], r["data_type"], r["column_default"], r["is_nullable"])

print("\n=== counts ===")
for t in ["users", "student", "company", "committee", "vacancy", "application",
          "student_cv", "cv_extraction", "skill", "match_result", "match_config",
          "interview", "offer", "placement", "notification"]:
    try:
        print(t, query("SELECT COUNT(*) AS n FROM " + t, one=True)["n"])
    except Exception as e:
        print(t, "ERR", e)

print("\n=== student_cv rows ===")
for r in query("""
    SELECT cv_id, student_id, file_path, file_type, parse_status, is_active,
           length(coalesce(parsed_text,'')) AS tlen
    FROM student_cv ORDER BY cv_id
"""):
    print(dict(r))

print("\n=== company docs ===")
for r in query("SELECT company_id, company_name, ssm_doc_path, logo_path FROM company ORDER BY company_id"):
    print(dict(r))

print("\n=== committee + assignments ===")
for r in query("""
    SELECT m.committee_id, m.full_name, u.email,
           (SELECT COUNT(*) FROM student s WHERE s.committee_id=m.committee_id) AS students
    FROM committee m JOIN users u ON u.user_id=m.user_id ORDER BY m.committee_id
"""):
    print(dict(r))

print("\n=== users ===")
for r in query("""
    SELECT user_id, email, role, account_status, must_change_password,
           failed_attempts, locked_until
    FROM users ORDER BY user_id
"""):
    print(dict(r))

print("\n=== students (id, matric, committee) ===")
for r in query("SELECT student_id, matric_no, full_name, committee_id FROM student ORDER BY student_id"):
    print(dict(r))

print("\n=== vacancy date columns ===")
for r in query("""
    SELECT column_name, data_type, is_nullable FROM information_schema.columns
    WHERE table_name='vacancy' ORDER BY ordinal_position
"""):
    print(r["column_name"], r["data_type"], r["is_nullable"])
