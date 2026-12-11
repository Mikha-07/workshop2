"""Shared storage for documents uploaded through the forms.

An employer sends an SSM certificate when the account is created, either by an
administrator or through the public registration page. Both paths use the
helpers here, so there is one place that checks the file and one naming scheme.

Storage is private and lives *outside* Flask's static folder:

    private_uploads/cvs/     student CVs
    private_uploads/ssm/     company SSM certificates
    private_uploads/logos/   company logos

Flask serves ``static/`` directly, so anything stored there is public by
definition - even inside a sub-directory called ``private``. Keeping the files
in ``private_uploads/`` means no URL can reach them at all: the only way to open
one is through an authenticated route that checks the caller may see the record
first (see the serving routes in MODULE1, MODULE2, MODULE3, admin.py and
committee.py).

Database rows store the path relative to the project root, e.g.
``private_uploads/cvs/cv_74_ab12cd34ef56.pdf``. Rows written by the old layout
(``static/private/...`` or ``uploads/...``) are still understood by
``_resolve_private`` when they point at the private folder, and are rejected
when they point anywhere else.
"""

import os
import secrets
import tempfile
import logging
from datetime import date

from flask import abort, send_file

log = logging.getLogger(__name__)

# The project root (the directory this file lives in).
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Private documents, deliberately outside static/.
PRIVATE_ROOT = os.path.join(BASE_DIR, "private_uploads")
CV_PRIVATE_DIR = os.path.join(PRIVATE_ROOT, "cvs")
SSM_PRIVATE_DIR = os.path.join(PRIVATE_ROOT, "ssm")
LOGO_PRIVATE_DIR = os.path.join(PRIVATE_ROOT, "logos")

# What a stored path starts with, relative to the project root.
STORED_PREFIX = "private_uploads/"

SSM_EXTENSIONS = (".pdf", ".png", ".jpg", ".jpeg")
CV_EXTENSIONS = (".pdf", ".docx")
LOGO_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")


def _ensure_dirs():
    """Create the private directories on demand."""
    os.makedirs(CV_PRIVATE_DIR, exist_ok=True)
    os.makedirs(SSM_PRIVATE_DIR, exist_ok=True)
    os.makedirs(LOGO_PRIVATE_DIR, exist_ok=True)
    return PRIVATE_ROOT


def _bucket():
    """Return the configured private GCS bucket, or None for local development."""
    bucket_name = (os.environ.get("GCS_BUCKET_NAME") or "").strip()
    if not bucket_name:
        return None
    from google.cloud import storage
    return storage.Client().bucket(bucket_name)


def _object_name(directory, name):
    return STORED_PREFIX + os.path.basename(directory) + "/" + name


def _write(directory, name, data):
    """Persist bytes in GCS on Cloud Run, or locally during development."""
    object_name = _object_name(directory, name)
    bucket = _bucket()
    if bucket is not None:
        bucket.blob(object_name).upload_from_string(data)
        return object_name
    _ensure_dirs()
    path = os.path.join(directory, name)
    with open(path, "wb") as out:
        out.write(data)
    return object_name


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

    name = "ssm_%s_%s%s" % (date.today().strftime("%Y%m%d"),
                            secrets.token_hex(6), ext)
    return _write(SSM_PRIVATE_DIR, name, data), None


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

    name = "cv_%s_%s%s" % (student_id, secrets.token_hex(6), ext)
    return _write(CV_PRIVATE_DIR, name, data), None


def store_logo(file):
    """Save a company's logo. Returns (relative path, error)."""
    if not file or not file.filename:
        return None, "Choose a logo image (PNG, JPG or WEBP)."

    ext = os.path.splitext(file.filename)[1].lower()

    if ext not in LOGO_EXTENSIONS:
        return None, "The logo must be a PNG, JPG or WEBP image."

    data = file.read()

    if len(data) > 2 * 1024 * 1024:
        return None, "The logo must be smaller than 2 MB."

    if ext == ".webp":
        valid = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    elif ext == ".png":
        valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    else:
        valid = data.startswith(b"\xff\xd8\xff")

    if not valid:
        return None, "That file is not a valid image."

    name = "company_%s_%s%s" % (secrets.token_hex(5), date.today().strftime("%Y%m%d"), ext)
    return _write(LOGO_PRIVATE_DIR, name, data), None


def _normalise(file_path):
    """The stored path as a clean 'private_uploads/...' string, or None.

    Accepts the current layout and the earlier ``static/private/...`` layout
    (mapped onto the new folder, so old rows keep working). Anything else -
    absolute paths, ``..`` segments, the old public ``uploads/`` layout - is
    rejected rather than guessed at.
    """
    if not file_path:
        return None

    try:
        rel = str(file_path).replace("\\", "/").strip()
    except Exception:
        return None

    if rel.startswith("static/private/"):
        rel = STORED_PREFIX + rel[len("static/private/"):]

    if not rel.startswith(STORED_PREFIX):
        return None

    parts = [part for part in rel.split("/") if part not in ("", ".")]

    if any(part == ".." for part in parts):
        return None

    if parts[:1] != ["private_uploads"]:
        return None

    return "/".join(parts)


def _resolve_private(file_path):
    """Resolve a stored private object to a local path for existing readers.

    Cloud Run downloads the private GCS object into /tmp. The database keeps
    the stable object name; the temporary copy is only used by existing
    parsers and authenticated file-serving routes.
    """
    rel = _normalise(file_path)
    if not rel:
        return None

    bucket = _bucket()
    if bucket is not None:
        try:
            blob = bucket.blob(rel)
            if not blob.exists():
                return None
            suffix = os.path.splitext(rel)[1] or ".bin"
            fd, temp_path = tempfile.mkstemp(prefix="limatch-private-", suffix=suffix)
            try:
                with os.fdopen(fd, "wb") as out:
                    blob.download_to_file(out)
                return temp_path
            except Exception:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                raise
        except Exception:
            log.exception("Could not retrieve private GCS object %s", rel)
            return None

    candidate = os.path.abspath(os.path.join(BASE_DIR, *rel.split("/")))
    root = os.path.abspath(PRIVATE_ROOT)
    if candidate != root and not candidate.startswith(root + os.sep):
        return None
    return candidate if os.path.isfile(candidate) else None


def _delete_private(path):
    rel = _normalise(path)
    if not rel:
        return
    bucket = _bucket()
    if bucket is not None:
        try:
            bucket.blob(rel).delete()
        except Exception:
            log.exception("Could not delete private GCS object %s", rel)
        return
    full = os.path.abspath(os.path.join(BASE_DIR, *rel.split("/")))
    root = os.path.abspath(PRIVATE_ROOT)
    if full.startswith(root + os.sep) and os.path.isfile(full):
        try:
            os.remove(full)
        except OSError:
            pass


def cv_full_path(file_path):
    """The file behind a stored student_cv.file_path, or None."""
    return _resolve_private(file_path)


def ssm_full_path(file_path):
    """The file behind a stored company.ssm_doc_path, or None."""
    return _resolve_private(file_path)


def logo_full_path(file_path):
    """The file behind a stored company.logo_path, or None."""
    return _resolve_private(file_path)


def discard_ssm_document(path):
    """Remove an unneeded private object."""
    _delete_private(path)


def discard_cv(path):
    """Remove an unneeded private object."""
    _delete_private(path)


def discard_logo(path):
    """Remove an unneeded private object."""
    _delete_private(path)


def send_private(absolute_path, download_name):
    """Send one private file, or 404 when it is not on disk."""
    if not absolute_path or not os.path.isfile(absolute_path):
        abort(404)
    return send_file(absolute_path, download_name=download_name)
