"""Build a ZIP of the app that never contains .env or runtime junk.

    python package.py                 # writes dist/li-match-ai.zip
    python package.py --out release.zip

The archive holds the source someone else needs to run LI-Match AI: the Python
modules, templates, static files, migrations, .env.example and the README.
`.env` (real credentials), the virtual environment, private uploads, caches,
logs and earlier archives are left out.

Nothing is uploaded anywhere; the file is written next to the project.
"""

import argparse
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))

# Top-level names that are never packaged.
SKIP_NAMES = {
    ".env", ".git", ".git-backup", ".venv", "venv", "env",
    "__pycache__", "private_uploads", "dist", ".idea", ".vscode",
}

# Suffixes that are never packaged.
SKIP_SUFFIXES = (
    ".pyc", ".pyo", ".log", ".zip", ".sqlite", ".sqlite3", ".pem", ".key",
)

# Temporary audit/report scripts from the review, not part of the app.
SKIP_PREFIXES = (
    "_audit_", "_repro", "_look", "_mk_", "_rm_", "_cleanup_", "_schema",
    "_migrate_qualification.py", "_inspect_schema.py", "_verify_private_move.py",
    "_fix_csrf_templates.py",
)


def wanted(relative_path):
    parts = relative_path.replace("\\", "/").split("/")

    if any(part in SKIP_NAMES for part in parts):
        return False

    if relative_path.lower().endswith(SKIP_SUFFIXES):
        return False

    name = parts[-1]

    if any(name.startswith(prefix) for prefix in SKIP_PREFIXES):
        return False

    # A stray secrets file under any name.
    if name.startswith(".env") and name != ".env.example":
        return False

    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=os.path.join(HERE, "dist", "li-match-ai.zip"))
    args = parser.parse_args()

    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    added = 0

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, files in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in SKIP_NAMES]

            for name in sorted(files):
                full = os.path.join(root, name)
                relative = os.path.relpath(full, HERE)

                if not wanted(relative):
                    continue

                archive.write(full, os.path.join("Code", relative))
                added += 1

    print("wrote", out)
    print("files:", added)
    print("excluded: .env, .venv, private_uploads/, __pycache__/, *.log, other archives")

    with zipfile.ZipFile(out) as archive:
        leaked = [n for n in archive.namelist()
                  if n.endswith("/.env") or "/private_uploads/" in n]

    print("secret check:", "clean" if not leaked else "FOUND " + ", ".join(leaked))


if __name__ == "__main__":
    main()
