"""Read the text of an uploaded CV.

The employer's "why this applicant matches" page quotes the applicant's own
resume, so the text of the file has to be stored. PDFs are read with
``pdftotext`` when it is installed, DOCX files are read with the standard
library. When neither is possible the CV keeps ``parse_status='failed'``
and the page says so instead of inventing evidence.

The extracted text is written to ``student_cv.parsed_text``, a column that
already existed. No schema change is needed.
"""

import html
import os
import re
import shutil
import subprocess
import zipfile

from db import connection, query

BASE = os.path.dirname(os.path.abspath(__file__))


def clean(text):
    """Normalise whitespace and drop empty lines."""
    text = (text or "").replace("\r", "\n").replace("\x0c", "\n")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def pdf_text(path):
    """Read a PDF with pdftotext, or return None when it is not available."""
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, "-layout", "-enc", "UTF-8", path, "-"],
            capture_output=True, text=True, timeout=25,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return clean(result.stdout) or None


def docx_text(path):
    """Read the visible text of a .docx with the standard library."""
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", "ignore")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    xml = xml.replace("</w:p>", "\n").replace("<w:br/>", "\n").replace("<w:tab/>", " ")
    text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    return clean(text) or None


def absolute(file_path):
    """The file on this computer behind a stored student_cv.file_path.

    The stored path now points inside static/private/, which is never served
    statically. Read it through the authenticated private routes instead, so
    a student cannot open a CV that belongs to another.
    """
    from uploads import _resolve_private

    return _resolve_private(file_path)


def extract(path):
    """Text of one CV file, or None."""
    if not path:
        return None
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return pdf_text(path)
    if ext == ".docx":
        return docx_text(path)
    return None


def parse_and_store(cv_id, path):
    """Extract one CV and save its text. Returns the text, or None."""
    text = extract(path)
    status = "parsed" if text else "failed"
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE student_cv SET parsed_text=%s, parse_status=%s WHERE cv_id=%s",
            (text, status, cv_id),
        )
    return text


def backfill():
    """Extract every CV that does not have text yet."""
    rows = query(
        """
        SELECT cv_id, file_path FROM student_cv
        WHERE parsed_text IS NULL OR parsed_text=''
        ORDER BY cv_id
        """
    )
    done = 0
    for row in rows:
        full = absolute(row["file_path"])
        if full and parse_and_store(row["cv_id"], full):
            done += 1
    return len(rows), done


if __name__ == "__main__":
    total, done = backfill()
    print("Checked %d CV(s), extracted text from %d." % (total, done))
