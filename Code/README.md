# LI-Match AI

An industrial-training matching system with four account types - student,
employer, committee and admin - built with Flask and PostgreSQL.

## Running the app

```bash
pip install -r requirements.txt
python app.py
```

`Code/.env` must hold `DATABASE_URL` (and optionally `SECRET_KEY`). The app runs
on <http://127.0.0.1:5000>.

## spaCy and the English model

Module 1 reads CVs with the rules in `MODULE1.py` plus spaCy's English model.
spaCy is optional: if it or the model is missing, the rule-based extractor is
used on its own and nothing else changes.

```bash
pip install -r requirements.txt          # installs spaCy
python -m spacy download en_core_web_sm  # downloads the English model (~13 MB)
```

The model is loaded once per process from `en_core_web_sm`, then
`en_core_web_md` or `en_core_web_lg` if a larger one is installed.

spaCy publishes wheels for Python 3.9-3.14. On a newer interpreter pip has to
compile it from source, which needs a C compiler, so install a supported Python
and run the app with that same interpreter. On Windows, for example:

```bash
py install 3.14
py -3.14 -m pip install -r requirements.txt
py -3.14 -m spacy download en_core_web_sm
py -3.14 app.py
```

Without a working spaCy the app still runs - the upload page shows
"rules only" instead of "spaCy + rules".

## What each CV field uses

| Field | Source |
| --- | --- |
| Email, phone, matric number, CGPA | Regex (most reliable for these) |
| Dates | Regex, month names when written |
| Name | CV header rules, then spaCy `PERSON` |
| Location | `Location:`/`Address:` labels, then known locations, then spaCy `GPE`/`LOC` |
| Programme | Programme names in the CV header only |
| Skills | Existing `skill` table, skill aliases, matched against the whole CV |
| Education, experience, projects, certifications | Section headings + rules, spaCy `ORG` as a fallback for the institution |
| Project technologies | Label lines, then skills found inside the project block |

Nothing is written to the profile until the student confirms the review page.
