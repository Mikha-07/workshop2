"""Reliability test for the CV upload path.

The suite in _audit_tests.py proves the upload works once. This one proves it
keeps working: repeated uploads, both supported formats, file sizes at and past
the limit, empty/corrupted/invalid/unsupported files, duplicates, concurrent
uploads, extraction, AI post-processing, database rows, temporary-file cleanup
and memory growth.

Everything goes through the real Flask route and the real database, and every
row and file this script creates is removed again before it finishes.

Run:  ./.venv/Scripts/python.exe -u _cv_reliability_test.py
"""

import gc
import io
import os
import sys
import threading
import time
import tracemalloc
import zipfile

from werkzeug.datastructures import FileStorage

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app as application
from db import query
import cvtext
import MODULE1
import uploads

application.app.config["TESTING"] = True

PASS, FAIL = [], []
CV_DIR = uploads.CV_PRIVATE_DIR
CREATED_ROWS = []


def check(name, condition, detail=""):
    if condition:
        PASS.append(name)
        print("PASS  %s" % name)
    else:
        FAIL.append((name, detail))
        print("FAIL  %s   %s" % (name, detail))
    return bool(condition)


def section(title):
    print("\n===== %s =====" % title)


def _file(name, payload):
    return FileStorage(stream=io.BytesIO(payload), filename=name,
                       content_type="application/octet-stream")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def make_docx(text):
    """A minimal but real .docx holding one paragraph per line."""
    body = "".join(
        "<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % line
        for line in text.splitlines()
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>%s</w:body></w:document>" % body
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0" encoding="UTF-8"?>'
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         "</Types>")
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


SAMPLE_TEXT = """NG WEI WEN
B152510380
Bachelor of Computer Science (Software Development)
CGPA: 3.62
Phone: 012-3456789
Kuala Lumpur

SKILLS
Python, Java, SQL, React, Git

EDUCATION
Universiti Teknikal Malaysia Melaka
Bachelor of Computer Science 2022 - 2026

EXPERIENCE
Software Engineering Intern, Acme Sdn Bhd
July 2025 - September 2025
Built REST APIs with Python and PostgreSQL.

PROJECTS
Student portal
Built with React and Flask.

CERTIFICATIONS
AWS Cloud Practitioner 2025
"""

SMALL_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
             b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
             b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
             b"trailer<</Root 1 0 R>>\n%%EOF\n")

DOCX = make_docx(SAMPLE_TEXT)


def find_real_pdf():
    base = os.path.dirname(os.path.abspath(__file__))
    for path in (r"C:\Users\Lenovo\Downloads\Danish_Razak_Test_CV.pdf",
                 os.path.join(base, "private_uploads", "cvs", "cv_D2024101.pdf")):
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                return handle.read(), path
    return None, None


PDF, PDF_SOURCE = find_real_pdf()


def csrf(client):
    with client.session_transaction() as sess:
        if "csrf_token" not in sess:
            sess["csrf_token"] = "reliability-token-" + "x" * 20
        return sess["csrf_token"]


def signed_in(user_id):
    client = application.app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["csrf_token"] = "reliability-token-" + "x" * 20
    return client


# ---------------------------------------------------------------------------
# 0. Fixture and the state to restore afterwards
# ---------------------------------------------------------------------------
section("0. Fixture")

row = query(
    "SELECT u.user_id, s.student_id FROM users u JOIN student s ON s.user_id=u.user_id"
    " WHERE u.role='student' AND u.account_status='active'"
    " AND NOT COALESCE(u.must_change_password, FALSE)"
    " ORDER BY s.student_id LIMIT 1",
    one=True,
)
if row is None:
    print("No active student account to test with.")
    sys.exit(1)

USER_ID, STUDENT_ID = row["user_id"], row["student_id"]
print("student_id=%s user_id=%s" % (STUDENT_ID, USER_ID))

before_active_row = query(
    "SELECT cv_id FROM student_cv WHERE student_id=%s AND is_active",
    (STUDENT_ID,),
)
BEFORE_ACTIVE = before_active_row[0]["cv_id"] if before_active_row else None
BEFORE_ROWS = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                    (STUDENT_ID,), one=True)["n"]
BEFORE_FILES = set(os.listdir(CV_DIR)) if os.path.isdir(CV_DIR) else set()

print("existing CVs: %s active=%s files=%s"
      % (BEFORE_ROWS, BEFORE_ACTIVE, len(BEFORE_FILES)))
check("the real test PDF is available", PDF is not None, PDF_SOURCE)


def upload(client, filename, payload, token=None):
    data = {"csrf_token": token if token is not None else csrf(client)}
    if payload is not None:
        data["cv"] = (io.BytesIO(payload), filename)
    return client.post("/student/cv", data=data,
                       content_type="multipart/form-data")


def latest_cv():
    return query(
        "SELECT cv_id, file_path, file_type, parse_status, parsed_text, is_active"
        " FROM student_cv WHERE student_id=%s ORDER BY cv_id DESC LIMIT 1",
        (STUDENT_ID,), one=True,
    )


def active_count():
    return query("SELECT COUNT(*) AS n FROM student_cv"
                 " WHERE student_id=%s AND is_active", (STUDENT_ID,), one=True)["n"]


# ---------------------------------------------------------------------------
# 1. Validation without touching the database
# ---------------------------------------------------------------------------
section("1. Format, size and content validation (uploads.store_cv)")

accept_cases = [
    ("real PDF", "cv.pdf", PDF),
    ("real DOCX", "cv.docx", DOCX),
    ("minimal one-page PDF", "cv.pdf", SMALL_PDF),
    ("uppercase .PDF extension", "CV.PDF", PDF),
]
for label, name, payload in accept_cases:
    if payload is None:
        continue
    path, error = uploads.store_cv(STUDENT_ID, _file(name, payload))
    check("accepts a %s" % label, path is not None and error is None, error)
    if path:
        uploads.discard_cv(path)

reject_cases = [
    ("no file at all", None, None, "choose a cv file"),
    ("an empty file", "cv.pdf", b"", "empty"),
    ("a PDF with a broken header", "cv.pdf", b"not a pdf at all", "does not look like"),
    ("a DOCX with a broken header", "cv.docx", b"nope", "does not look like"),
    ("plain text renamed to .pdf", "cv.pdf", b"SKILLS\nPython\n", "does not look like"),
    ("an unsupported .txt", "cv.txt", b"hello", "pdf or docx"),
    ("an unsupported .doc", "cv.doc", b"\xd0\xcf\x11\xe0", "pdf or docx"),
    ("a file with no extension", "cv", b"%PDF-1.4", "pdf or docx"),
    ("a PDF over 2 MB", "big.pdf", b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024),
     "smaller than 2 mb"),
]
for label, name, payload, expected in reject_cases:
    path, error = uploads.store_cv(
        STUDENT_ID, None if payload is None else _file(name, payload))
    check("rejects %s" % label,
          path is None and error and expected in error.lower(),
          "path=%s error=%r" % (path, error))

path, error = uploads.store_cv(STUDENT_ID, _file("near.pdf",
                                                b"%PDF-1.4\n" + b"0" * (1900 * 1024)))
check("accepts a 1.9 MB PDF (just under the limit)",
      path is not None and error is None, error)
if path:
    uploads.discard_cv(path)

# A filename that tries to escape the folder must not decide the stored name.
path, error = uploads.store_cv(STUDENT_ID, _file("../../evil.pdf", SMALL_PDF))
check("a path-traversal filename is stored safely inside private_uploads/cvs",
      bool(path) and path.startswith("private_uploads/cvs/")
      and ".." not in path, path)
if path:
    uploads.discard_cv(path)

# ---------------------------------------------------------------------------
# 2. Text extraction
# ---------------------------------------------------------------------------
section("2. Text extraction (cvtext)")

if PDF:
    stored = os.path.join(CV_DIR, "_probe.pdf")
    with open(stored, "wb") as handle:
        handle.write(PDF)
    text = cvtext.extract(stored)
    check("the real PDF yields text", bool(text), "%s chars" % len(text or ""))
    print("      real PDF: %d characters" % len(text or ""))
    os.remove(stored)

stored_docx = os.path.join(CV_DIR, "_probe.docx")
with open(stored_docx, "wb") as handle:
    handle.write(DOCX)
docx_text = cvtext.extract(stored_docx)
check("a DOCX yields text", bool(docx_text), "%s chars" % len(docx_text or ""))
check("the DOCX text is complete", bool(docx_text) and "NG WEI WEN" in docx_text
      and "AWS Cloud Practitioner" in docx_text)
os.remove(stored_docx)

corrupt = os.path.join(CV_DIR, "_corrupt.pdf")
with open(corrupt, "wb") as handle:
    handle.write(b"%PDF-1.4\n" + os.urandom(4096))
check("a corrupted PDF returns None instead of raising",
      cvtext.extract(corrupt) is None)
os.remove(corrupt)

check("a missing file returns None", cvtext.extract(
    os.path.join(CV_DIR, "does-not-exist.pdf")) is None)
check("an unsupported extension returns None",
      cvtext.extract(os.path.join(CV_DIR, "x.txt")) is None)
check("None input returns None", cvtext.extract(None) is None)

# ---------------------------------------------------------------------------
# 3. Repeated uploads through the real route
# ---------------------------------------------------------------------------
section("3. Repeated uploads (same student, same file, five times)")

client = signed_in(USER_ID)
started = time.perf_counter()
statuses = []
cv_ids = []
for attempt in range(5):
    resp = upload(client, "repeat-%d.pdf" % attempt, PDF or SMALL_PDF)
    statuses.append(resp.status_code)
    cv = latest_cv()
    if cv:
        cv_ids.append(cv["cv_id"])
        CREATED_ROWS.append(cv["cv_id"])
elapsed = time.perf_counter() - started

check("all five uploads are accepted", statuses == [302] * 5, statuses)
check("each upload creates its own row", len(set(cv_ids)) == 5, cv_ids)
check("exactly one CV is in use afterwards", active_count() == 1,
      "%s active rows" % active_count())
check("no orphaned file is left behind", len(
    set(os.listdir(CV_DIR)) - BEFORE_FILES) == 5,
    sorted(set(os.listdir(CV_DIR)) - BEFORE_FILES))
print("      five uploads took %.1fs (%.1fs each)" % (elapsed, elapsed / 5))

last = latest_cv()
check("the newest upload is the active one", last["is_active"] is True)
check("the newest upload is stored as PDF", last["file_type"] == "PDF",
      last["file_type"])
if PDF:
    check("the real PDF is marked parsed", last["parse_status"] == "parsed",
          last["parse_status"])
    check("the parsed text is stored with the row",
          bool(last["parsed_text"]) and len(last["parsed_text"]) > 500,
          "%s chars" % len(last["parsed_text"] or ""))

# ---------------------------------------------------------------------------
# 4. Duplicate uploads of the same bytes
# ---------------------------------------------------------------------------
section("4. Duplicate uploads")

resp_a = upload(client, "duplicate.pdf", PDF or SMALL_PDF)
cv_a = latest_cv()
resp_b = upload(client, "duplicate.pdf", PDF or SMALL_PDF)
cv_b = latest_cv()
for cv in (cv_a, cv_b):
    if cv:
        CREATED_ROWS.append(cv["cv_id"])
check("a duplicate upload is still accepted",
      resp_a.status_code == 302 and resp_b.status_code == 302,
      (resp_a.status_code, resp_b.status_code))
check("a duplicate creates a second row with its own file",
      cv_a and cv_b and cv_a["cv_id"] != cv_b["cv_id"]
      and cv_a["file_path"] != cv_b["file_path"])
check("a duplicate leaves exactly one active CV", active_count() == 1,
      active_count())

# ---------------------------------------------------------------------------
# 5. DOCX through the route
# ---------------------------------------------------------------------------
section("5. DOCX upload through the route")

resp = upload(client, "resume.docx", DOCX)
cv = latest_cv()
if cv:
    CREATED_ROWS.append(cv["cv_id"])
check("the DOCX upload is accepted", resp.status_code == 302, resp.status_code)
check("the DOCX row is typed DOCX", cv and cv["file_type"] == "DOCX",
      cv and cv["file_type"])
check("the DOCX is marked parsed", cv and cv["parse_status"] == "parsed",
      cv and cv["parse_status"])

# ---------------------------------------------------------------------------
# 6. AI post-processing on the extracted text
# ---------------------------------------------------------------------------
section("6. AI processing after a successful upload")

if cv and cv["parsed_text"]:
    fields = MODULE1.extract_cv(cv["parsed_text"])
    print("      extracted:", {k: fields[k] for k in
                              ("name", "matric_no", "cgpa", "programme")})
    check("the extracted name is found", bool(fields["name"]), fields["name"])
    check("the matric number is found", bool(fields["matric_no"]),
          fields["matric_no"])
    check("the CGPA is found", fields["cgpa"] is not None, fields["cgpa"])
    check("skills are matched", bool(fields["skills"]),
          "%d skills" % len(fields["skills"]))
    stored = query("SELECT COUNT(*) AS n FROM cv_extraction WHERE cv_id=%s",
                   (cv["cv_id"],), one=True)["n"]
    check("the extraction is saved for the review page", stored == 1,
          "%s rows" % stored)

# AI extraction must also survive an unreadable CV rather than raise.
try:
    empty_fields = MODULE1.extract_cv("")
    check("extraction of empty text returns empty fields, not an exception",
          isinstance(empty_fields, dict) and not empty_fields.get("name"))
except Exception as exc:
    check("extraction of empty text returns empty fields, not an exception",
          False, "%s: %s" % (type(exc).__name__, exc))

# ---------------------------------------------------------------------------
# 7. Error handling through the route
# ---------------------------------------------------------------------------
section("7. Error handling and recovery through the route")

rows_before = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                    (STUDENT_ID,), one=True)["n"]
files_before = set(os.listdir(CV_DIR))

# A file whose signature is valid is stored even when its content is damaged;
# the page then says it could not be read and the student fills it in by hand.
resp = upload(client, "corrupt.pdf", b"%PDF-1.4\n" + os.urandom(2048))
cv = latest_cv()
check("a damaged PDF is stored and flagged unreadable",
      resp.status_code == 302 and cv is not None
      and cv["parse_status"] == "failed", cv and cv["parse_status"])
if cv:
    CREATED_ROWS.append(cv["cv_id"])
rows_before = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                    (STUDENT_ID,), one=True)["n"]
files_before = set(os.listdir(CV_DIR))

refused_cases = [
    ("an unsupported .txt", "cv.txt", b"hello"),
    ("an empty upload", "empty.pdf", b""),
    ("an oversized PDF", "huge.pdf", b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024)),
    ("a file with a broken header", "fake.pdf", b"not a pdf"),
]
for label, name, payload in refused_cases:
    resp = upload(client, name, payload)
    check("uploading %s is refused with a redirect and a message" % label,
          resp.status_code == 302 and
          resp.headers.get("Location", "").endswith("/student/cv"),
          resp.status_code)

check("a refused upload writes no database row",
      query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
            (STUDENT_ID,), one=True)["n"] == rows_before)
check("a refused upload leaves no file behind",
      set(os.listdir(CV_DIR)) == files_before,
      sorted(set(os.listdir(CV_DIR)) - files_before))

resp = upload(client, "cv.pdf", PDF or SMALL_PDF, token="wrong-token")
check("a POST without the CSRF token is rejected", resp.status_code == 400,
      resp.status_code)

resp = client.post("/student/cv", data={"csrf_token": csrf(client)},
                   content_type="multipart/form-data")
check("a POST with no file is handled without an exception",
      resp.status_code == 302, resp.status_code)

resp = client.get("/student/cv")
check("the CV page still loads after every bad upload",
      resp.status_code == 200, resp.status_code)

# ---------------------------------------------------------------------------
# 8. Concurrency: four simultaneous uploads for one student
# ---------------------------------------------------------------------------
section("8. Concurrent uploads (race conditions)")

results = []
lock = threading.Lock()
barrier = threading.Barrier(4)


def worker(index):
    local = signed_in(USER_ID)
    token = csrf(local)
    try:
        barrier.wait(timeout=30)
    except threading.BrokenBarrierError:
        return
    resp = upload(local, "race-%d.pdf" % index, PDF or SMALL_PDF, token=token)
    with lock:
        results.append(resp.status_code)


threads = [threading.Thread(target=worker, args=(i,), daemon=True)
           for i in range(4)]
started = time.perf_counter()
for thread in threads:
    thread.start()
for thread in threads:
    thread.join(timeout=180)
elapsed = time.perf_counter() - started

race_rows = query(
    "SELECT cv_id FROM student_cv WHERE student_id=%s ORDER BY cv_id DESC LIMIT 4",
    (STUDENT_ID,))
for found in race_rows:
    CREATED_ROWS.append(found["cv_id"])

check("all four concurrent uploads answer without an exception",
      sorted(results) == [302] * 4, results)
check("exactly one CV is active after the race", active_count() == 1,
      "%s active rows" % active_count())
check("every concurrent upload stored a readable file",
      all(uploads.cv_full_path(r["file_path"])
          for r in query("SELECT file_path FROM student_cv"
                         " WHERE student_id=%s ORDER BY cv_id DESC LIMIT 4",
                         (STUDENT_ID,))))
print("      four concurrent uploads took %.1fs" % elapsed)

# ---------------------------------------------------------------------------
# 9. Resource use
# ---------------------------------------------------------------------------
section("9. Memory and temporary files")

gc.collect()
tracemalloc.start()
baseline = tracemalloc.take_snapshot()
for index in range(4):
    resp = upload(client, "mem-%d.pdf" % index, PDF or SMALL_PDF)
    cv = latest_cv()
    if cv:
        CREATED_ROWS.append(cv["cv_id"])
after = tracemalloc.take_snapshot()
current, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()

growth = sum(stat.size_diff for stat in after.compare_to(baseline, "filename"))
print("      traced memory: current=%.1f MB peak=%.1f MB growth=%.1f MB"
      % (current / 1e6, peak / 1e6, growth / 1e6))
check("four more uploads keep peak growth under 20 MB", peak < 20e6,
      "%.1f MB" % (peak / 1e6))

stored_files = set(os.listdir(CV_DIR))
extra = stored_files - BEFORE_FILES
rows_now = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                 (STUDENT_ID,), one=True)["n"]
print("      files added: %d, rows added: %d"
      % (len(extra), rows_now - BEFORE_ROWS))
check("each stored file belongs to exactly one new row",
      len(extra) == (rows_now - BEFORE_ROWS) == len(CREATED_ROWS),
      "files=%d rows=%d rowsCreated=%d"
      % (len(extra), rows_now - BEFORE_ROWS, len(CREATED_ROWS)))

# ---------------------------------------------------------------------------
# Cleanup: remove everything this run created, restore the previous state
# ---------------------------------------------------------------------------
section("Cleanup")

unique = sorted(set(CREATED_ROWS))
for cv_id in unique:
    query("DELETE FROM cv_extraction WHERE cv_id=%s", (cv_id,))
    removed = query("DELETE FROM student_cv WHERE cv_id=%s RETURNING file_path",
                    (cv_id,), one=True)
    if removed:
        uploads.discard_cv(removed["file_path"])

if BEFORE_ACTIVE is not None:
    query("UPDATE student_cv SET is_active=TRUE WHERE cv_id=%s", (BEFORE_ACTIVE,))

after_rows = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                   (STUDENT_ID,), one=True)["n"]
after_active = query("SELECT cv_id FROM student_cv WHERE student_id=%s AND is_active",
                     (STUDENT_ID,), one=True)
after_files = set(os.listdir(CV_DIR))
check("the temporary rows are gone", after_rows == BEFORE_ROWS,
      "before=%s after=%s" % (BEFORE_ROWS, after_rows))
check("the previously active CV is active again",
      (after_active or {}).get("cv_id") == BEFORE_ACTIVE,
      "%s vs %s" % ((after_active or {}).get("cv_id"), BEFORE_ACTIVE))
check("the temporary files are gone", after_files == BEFORE_FILES,
      sorted(after_files - BEFORE_FILES))

# ---------------------------------------------------------------------------
section("Summary")
print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
for name, detail in FAIL:
    print("  FAILED:", name, detail)
sys.exit(1 if FAIL else 0)
