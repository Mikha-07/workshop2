"""Repair CSRF markup across the templates.

Two problems were introduced by an earlier edit:

1. A POST form was left with the hidden token input spliced *into* its opening
   tag, e.g.

       <form method="post"
             <input type="hidden" name="csrf_token" value="{{ csrf_token }}">" action="...">

   The browser then reads a form tag with no action and no hidden input, and the
   stray quote/`>` ends up as text.

2. Some POST forms carry no token at all, so the new CSRF check rejects them.

This script collapses the broken fragment back into a clean opening tag, then
guarantees one hidden token input inside every POST form. It only edits
templates/ and prints what it changed.
"""
import os
import re

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")

BROKEN = re.compile(
    r"""\n[ \t]*<input\s+type="hidden"\s+name="csrf_token"\s+
        value="\{\{\s*csrf_token\s*\}\}"\s*>["']?[ \t]*""",
    re.X,
)

TOKEN_PLAIN = re.compile(r"\{\{\s*csrf_token\s*\}\}")
TOKEN_INPUT = (
    '<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">'
)

FROM_INPUT = (  # import form, kept so the file still documents both names
    '<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">'
)

changed = []

for dirpath, _dirs, files in os.walk(ROOT):
    for name in sorted(files):
        if not name.endswith(".html"):
            continue
        path = os.path.join(dirpath, name)
        text = open(path, encoding="utf-8").read()
        original = text

        # 1. Collapse the broken opening tag.
        text = BROKEN.sub(" ", text)
        # A leftover `form method="post" " action=` or `" enctype=`
        text = re.sub(r'(<form[^>]*method="post"[^>]*?)\s+"(\s+(?:action|enctype)\b)',
                      r"\1\2", text)

        # 2. Tidy every csrf_token reference to the called form.
        text = TOKEN_PLAIN.sub("{{ csrf_token() }}", text)

        # 3. Insert a token into every POST form that has none.
        out = []
        pos = 0
        for m in re.finditer(r"<form\b[^>]*>", text, re.I):
            out.append(text[pos:m.end()])
            pos = m.end()
            if "post" not in m.group(0).lower():
                continue
            end = text.find("</form>", m.end())
            body = text[m.end(): end if end != -1 else len(text)]
            if "csrf_token" not in body:
                out.append('\n        ' + TOKEN_INPUT)
        out.append(text[pos:])
        text = "".join(out)

        if text != original:
            open(path, "w", encoding="utf-8", newline="").write(text)
            changed.append(os.path.relpath(path, ROOT))

print("Changed %d template(s):" % len(changed))
for name in changed:
    print(" ", name)
