"""Check every file copied out of static/ is byte-identical, then remove the
old copies so /static/ no longer holds any document."""
import hashlib
import os
import shutil

BASE = os.path.dirname(os.path.abspath(__file__))
LEGACY = os.path.join(BASE, "static", "private")
PUBLIC = os.path.join(BASE, "static", "uploads")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


pairs = []
for root, kind in ((LEGACY, None), (PUBLIC, None)):
    if not os.path.isdir(root):
        continue
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            src = os.path.join(dirpath, name)
            sub = os.path.basename(dirpath)
            dest = os.path.join(BASE, "private_uploads", sub, name)
            pairs.append((src, dest))

bad = []
for src, dest in pairs:
    if not os.path.isfile(dest):
        bad.append((src, "MISSING DESTINATION"))
    elif digest(src) != digest(dest):
        bad.append((src, "DIFFERENT CONTENT"))

print("Compared %d file(s)." % len(pairs))
for src, why in bad:
    print("  BAD:", os.path.relpath(src, BASE), why)

if bad:
    raise SystemExit("Refusing to delete: %d file(s) did not verify." % len(bad))

for src, _dest in pairs:
    os.remove(src)

for root in (LEGACY, PUBLIC):
    if os.path.isdir(root):
        for dirpath, _dirs, _files in os.walk(root, topdown=False):
            if not os.listdir(dirpath):
                os.rmdir(dirpath)

print("Removed the verified originals from static/.")
for root in ("static/private", "static/uploads"):
    print(root, "exists" if os.path.isdir(os.path.join(BASE, root)) else "gone")
