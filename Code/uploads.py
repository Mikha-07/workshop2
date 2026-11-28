"""Shared storage for documents uploaded through the forms.

An employer sends an SSM certificate when the account is created, either by an
administrator or through the public registration page. Both paths use the
helpers here, so there is one place that checks the file and one naming scheme.

The certificate is written under static/uploads/ssm/ but is never linked as a
public static file: admin.py serves it through an admin-only route so only the
reviewer can open it.
"""

import os
import secrets
from datetime import date

from flask import current_app

SSM_EXTENSIONS = (".pdf", ".png", ".jpg", ".jpeg")
CV_EXTENSIONS = (".pdf", ".docx")


def store_ssm_document(file):
    """Save an employer's SSM certificate. Returns (relative path, error)."""
    if not file or not file.filename:
        return None, "Upload the company SSM certificate (PDF, PNG or JPG)."

    ext = os.path.splitext(file.filename)[1].lower()

    if ext not in SSM_EXTENSIONS:
        return None, "The SSM certificate must be a PDF, PNG or JPG file."

    data = file.read()

    if not data:
        return None, "The uploaded SSM certificate is empty."

    if len(data) > 2 * 1024 * 1024:
        return None, "The SSM certificate must be smaller than 2 MB."

    if ext == ".pdf":
        valid = data.startswith(b"%PDF")
    elif ext == ".png":
        valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    else:
        valid = data.startswith(b"\xff\xd8\xff")

    if not valid:
        return None, "That file does not look like a valid PDF or image."

    folder = os.path.join(current_app.static_folder, "uploads", "ssm")
    os.makedirs(folder, exist_ok=True)

    name = "ssm_%s_%s%s" % (date.today().strftime("%Y%m%d"),
                             secrets.token_hex(6), ext)

    with open(os.path.join(folder, name), "wb") as out:
        out.write(data)

    return "uploads/ssm/" + name, None


def store_cv(student_id, file):
    """Save a student's CV. Returns (relative path, error)."""
    if not file or not file.filename:
        return None, "Choose a CV file to upload."

    ext = os.path.splitext(file.filename)[1].lower()

    if ext not in CV_EXTENSIONS:
        return None, "The CV must be a PDF or DOCX file."

    data = file.read()

    if not data:
        return None, "The uploaded CV is empty."

    if len(data) > 2 * 1024 * 1024:
        return None, "The CV must be smaller than 2 MB."

    if ext == ".pdf":
        valid = data.startswith(b"%PDF")
    else:
        valid = data.startswith(b"PK")

    if not valid:
        return None, "That file does not look like a valid PDF or DOCX document."

    folder = os.path.join(current_app.static_folder, "uploads", "cvs")
    os.makedirs(folder, exist_ok=True)

    name = "cv_%s_%s%s" % (student_id, secrets.token_hex(6), ext)

    with open(os.path.join(folder, name), "wb") as out:
        out.write(data)

    return "uploads/cvs/" + name, None


def cv_full_path(file_path):
    """The file behind a stored student_cv.file_path, or None if it is gone."""
    if not file_path:
        return None

    if file_path.startswith("uploads/"):
        full = os.path.join(current_app.static_folder, file_path)
    elif os.path.isabs(file_path):
        full = file_path
    else:
        full = os.path.join(current_app.static_folder, file_path)

    return full if os.path.isfile(full) else None


def discard_ssm_document(path):
    """Remove a stored certificate when the account could not be created."""
    if path and path.startswith("uploads/ssm/"):
        try:
            os.remove(os.path.join(current_app.static_folder, path))
        except OSError:
            pass
