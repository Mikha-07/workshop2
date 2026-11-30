# LI-Match AI

An industrial-training matching system with four account types - student,
employer, committee and admin - built with Flask and PostgreSQL.

## Running the app

```bash
pip install -r requirements.txt
cp .env.example .env        # then fill in DATABASE_URL and SECRET_KEY
python app.py
```

`Code/.env` must hold `DATABASE_URL` and `SECRET_KEY`. The app runs on
<http://127.0.0.1:5000>. `.env` is git-ignored and `python package.py` leaves
it out of the ZIP; `.env.example` holds placeholders only.

### Cookies and local HTTP

The session cookie is `Secure` (HTTPS-only) by default, which is what a
deployment should keep. A local run over plain HTTP needs it off, or the
browser drops the cookie and every request arrives signed out:

```bash
FLASK_DEBUG=1 python app.py        # development: cookies not Secure
export SESSION_COOKIE_SECURE=0     # same effect, without the debugger
```

`SESSION_COOKIE_SECURE=1` always wins when it is set, so production can — and
should — state it explicitly. The cookie stays `HttpOnly` and `SameSite=Lax`
in both cases.

## Matching engine (BGE)

The default engine is BGE-small, `BAAI/bge-small-en-v1.5`, used for
skill-to-skill similarity. `requirements.txt` installs what it needs
(`sentence-transformers` and `torch`), and the model downloads itself from the
Hugging Face Hub on first use (~130 MB, cached in `~/.cache/huggingface`).

For a machine without a GPU, install CPU-only PyTorch first — it is much
smaller and just as accurate here:

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

Check which engine is live:

```bash
python skillmatch.py            # prints the backend, the threshold and sample pairs
python skillmatch.py --backend tfidf   # force the fallback
```

If `sentence-transformers` or `torch` is missing, `skillmatch.py` falls back to
TF-IDF with its own threshold instead of failing, and the pages that show the
engine say so. The matching formula in `MODULE3.compute_match` and the weights
in `match_config` are the same whichever engine runs.

## Diploma and Degree students

Both study levels use the same modules; there is no separate Diploma portal.

* **Student level** comes from `student_education.qualification_level`
  (`diploma` or `degree`), a column added beside the existing free-text
  `qualification`. The level is set on the profile's education card, read from
the qualification wording when it is obvious, and falls back to the programme
  name (`Diploma in ...`) and then to Degree for profiles with no education
  record — the same eligibility those accounts had before diplomas existed.
* **Vacancy eligibility** is `vacancy.eligible_qualification`: Degree only
  (default for every existing vacancy), Diploma only, or both. The employer
  picks it when creating or editing a vacancy.
* **Filtering happens in SQL** (`MODULE3.load_vacancies`), so an ineligible
  vacancy never reaches the page or the matching engine, and
  `MODULE3.apply` re-checks it before inserting an application.
* **Matching is untouched**: eligibility is a filter applied before the engine
  runs, never a score.

The schema change is `migrations/2026-11-30_qualification.sql`. It only adds
one nullable column, one `NOT NULL DEFAULT 'degree'` column and two enum types;
no column is renamed or dropped and existing rows keep their behaviour.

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
