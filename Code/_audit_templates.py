"""Scan templates for forms that post without a CSRF token, or use the
csrf_token helper without calling it."""
import os
import re

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")

problems = []

for dirpath, _dirs, files in os.walk(ROOT):
    for name in files:
        if not name.endswith(".html"):
            continue
        path = os.path.join(dirpath, name)
        text = open(path, encoding="utf-8", errors="ignore").read()
        rel = os.path.relpath(path, ROOT)

        for m in re.finditer(r"\{\{\s*csrf_token\s*\}\}", text):
            line = text[: m.start()].count("\n") + 1
            problems.append("%s:%d uses csrf_token without calling it" % (rel, line))

        # POST forms: from <form ...> to </form>
        for m in re.finditer(r"<form\b[^>]*>", text, re.I):
            tag = m.group(0)
            if "post" not in tag.lower():
                continue
            end = text.find("</form>", m.end())
            body = text[m.end(): end if end != -1 else len(text)]
            line = text[: m.start()].count("\n") + 1
            if "csrf_token" not in body:
                problems.append("%s:%d POST form has no csrf token" % (rel, line))
            if "action=" not in tag:
                problems.append("%s:%d POST form has no action" % (rel, line))

if problems:
    print("PROBLEMS:")
    for p in problems:
        print(" ", p)
else:
    print("No CSRF problems found in templates.")
print("templates scanned")
