"""One-time migration of existing private uploads to Google Cloud Storage.

Run from the repository root after extracting the private_uploads folder:
    python Code/migrate_private_uploads_to_gcs.py --bucket YOUR_BUCKET

Uses Application Default Credentials (gcloud auth application-default login
locally, or the attached service account in Google Cloud Shell/Cloud Run).
Existing objects are never overwritten.
"""
import argparse
import mimetypes
import os
from pathlib import Path

from google.cloud import storage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.environ.get("GCS_BUCKET_NAME"))
    parser.add_argument(
        "--source",
        default="Code/private_uploads",
        help="Folder containing cvs/, ssm/ and logos/ (default: Code/private_uploads)",
    )
    args = parser.parse_args()

    if not args.bucket:
        parser.error("Provide --bucket or set GCS_BUCKET_NAME.")

    source = Path(args.source).resolve()
    if not source.is_dir():
        parser.error("Source folder does not exist: %s" % source)

    client = storage.Client()
    bucket = client.bucket(args.bucket)
    files = sorted(path for path in source.rglob("*") if path.is_file())
    uploaded = skipped = failed = 0

    for path in files:
        relative = path.relative_to(source).as_posix()
        object_name = "private_uploads/" + relative
        blob = bucket.blob(object_name)
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        try:
            blob.upload_from_filename(
                str(path), content_type=content_type, if_generation_match=0
            )
            uploaded += 1
            print("UPLOADED", object_name)
        except Exception as exc:
            # A pre-existing object is deliberately left untouched.
            if "conditionNotMet" in str(exc) or "Precondition" in str(exc):
                skipped += 1
                print("EXISTS  ", object_name)
            else:
                failed += 1
                print("FAILED  ", object_name, "-", exc)

    print("\nFinished: %d uploaded, %d already existed, %d failed." %
          (uploaded, skipped, failed))
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
