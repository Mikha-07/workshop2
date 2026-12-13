"""Check every template link, form and url_for() against the Flask URL map.

Three mistakes render a page, then fail on the person who clicks:

  * a mistyped endpoint name - Flask raises BuildError on the page itself;
  * a GET link to a POST-only route - the click answers "method not allowed";
  * a POST form to a GET-only route - the submit answers the same.

None of them fails at import, so this script compares every template with the
URL map instead.

    python _ui_link_check.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

URL_FOR = re.compile(r"""url_for\(\s*['"]([A-Za-z_][A-Za-z0-9_.]*)['"]""")
STATIC_URL = re.compile(r"""static_url\(\s*['"]([^'"]+)['"]""")
# <form ... action="{{ url_for('x') }}" ... method="post">
FORM = re.compile(r"<form\b[^>]*>", re.I | re.S)
ANCHOR = re.compile(r"<a\b[^>]*>", re.I | re.S)

# Jinja can build a name at run time; these are correct by inspection.
DYNAMIC = {"static"}


def templates():
    for folder, _, names in os.walk(os.path.join(HERE, "templates")):
        for name in names:
            if name.endswith(".html"):
                yield os.path.join(folder, name)


def endpoint_of(tag):
    match = URL_FOR.search(tag)
    return match.group(1) if match else None


def main():
    import app

    rules = list(app.app.url_map.iter_rules())
    known = {rule.endpoint: rule for rule in rules}
    # A form may target the same URL from several templates; report each once.
    problems = []

    for path in templates():
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        name = os.path.relpath(path, HERE)

        for tag in ANCHOR.findall(text):
            endpoint = endpoint_of(tag)
            if not endpoint or endpoint in DYNAMIC:
                continue
            rule = known.get(endpoint)
            if rule is None:
                problems.append("%s: link to unknown endpoint %r" % (name, endpoint))
            elif "GET" not in rule.methods:
                problems.append(
                    "%s: <a> link to %r, which does not accept GET (%s)"
                    % (name, endpoint, "/".join(sorted(rule.methods - {"HEAD", "OPTIONS"})))
                )

        for tag in FORM.findall(text):
            endpoint = endpoint_of(tag)
            if not endpoint or endpoint in DYNAMIC:
                continue
            rule = known.get(endpoint)
            method = "post" if re.search(r"method\s*=\s*['\"]?post", tag, re.I) else "get"
            if rule is None:
                problems.append("%s: form to unknown endpoint %r" % (name, endpoint))
            elif method.upper() not in rule.methods:
                problems.append(
                    "%s: <form method=%s> to %r, which does not accept %s (%s)"
                    % (name, method, endpoint, method.upper(),
                       "/".join(sorted(rule.methods - {"HEAD", "OPTIONS"})))
                )

    # A template may name an endpoint only inside url_for(); check those too.
    for path in templates():
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        name = os.path.relpath(path, HERE)
        for endpoint in sorted(set(URL_FOR.findall(text))):
            if endpoint not in DYNAMIC and endpoint not in known:
                problems.append("%s: url_for('%s') has no such endpoint" % (name, endpoint))

    # A static_url() name must be a file that exists, or the link is a 404.
    static_folder = app.app.static_folder
    for path in templates():
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        name = os.path.relpath(path, HERE)
        for filename in sorted(set(STATIC_URL.findall(text))):
            if not os.path.exists(os.path.join(static_folder, filename)):
                problems.append(
                    "%s: static_url('%s') - no such file in static/" % (name, filename)
                )

    problems = sorted(set(problems))
    if problems:
        print("%d problem(s):" % len(problems))
        for line in problems:
            print("  " + line)
        return 1
    print("Every link, form and url_for() matches the URL map.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
