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
<http://127.0.0.1:5000>, or on `$PORT` when that variable is set (Cloud Run
provides one). `.env` is git-ignored and `python package.py` leaves it out of
the ZIP; `.env.example` holds placeholders only.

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

## Running on Cloud Run

Cloud Run serves an HTTP port given in `$PORT`, over HTTPS, from a container
that can be restarted at any moment. The app itself needs nothing special:
`app.py` reads `$PORT` when it is set, and under Cloud Run it is started by a
WSGI server rather than by `python app.py`:

```bash
gunicorn --bind :$PORT --workers 1 --threads 8 --timeout 120 app:app
```

What to set in the service configuration:

| Setting | Value | Why |
| --- | --- | --- |
| `DATABASE_URL` | the PostgreSQL connection string | Read by `db.py`; a missing value fails on the first query, not at startup. |
| `SECRET_KEY` | one long random value | Sessions and CSRF tokens are signed with it, so it must stay the same across instances and restarts. The app refuses to start without it. |
| `SESSION_COOKIE_SECURE` | leave unset (Secure is the default) | Cloud Run is HTTPS; a non-Secure cookie is only for local HTTP. |
| Memory | at least 1 GiB | BGE-small and PyTorch are loaded into the process on first use. |
| Request timeout | 120 s or more | The first request of a cold instance pays the BGE model load; measured 46–138 s on the development machine, and slower on a cold CPU. |
| Startup CPU boost / min instances | recommended while demonstrating | Avoids a cold start in front of an audience. |

Things to know before relying on it:

- **Uploads are not durable.** CVs, SSM certificates and logos are written to
  `Code/private_uploads/` on the container's own filesystem. A restart, a new
  revision or a second instance loses them, and two instances do not share
  them. The database row survives and points at a file that is gone. For a
  demonstration, run one instance and do not redeploy mid-session; for real
  use, the files need durable storage (a mounted bucket or a database column),
  which is a deliberate change and not made yet.
- **The BGE model is not in the image unless the image puts it there.** It is
  downloaded from the Hugging Face Hub on first use into
  `~/.cache/huggingface`. Either allow that download at runtime (slow first
  request) or bake it in at build time. `SKILLMATCH_BACKEND=tfidf` skips BGE.
- **The database keep-alive thread does not run.** `keep_database_awake()` is
  started only by `python app.py`. Under gunicorn the first request after an
  idle period pays the database wake-up instead (measured 16 s on a suspended
  Neon compute).
- **Vacancy housekeeping runs inside a request.** Once per process per hour the
  first request expires finished vacancies and purges ones deleted more than
  30 days ago. It is wrapped so a failure can never break the page, but that
  request is slower. With several instances, each instance runs it once.
- **Connections are per process.** `db.py` opens 8 read and up to 5 write
  connections per worker; two instances with one worker each therefore hold
  about 16 reads and 10 writes. Keep that inside the database's connection
  limit.
- **Sessions are cookie-based**, so no shared session store is required, but
  every instance must see the same `SECRET_KEY` or a person is signed out when
  their next request lands on another instance.

The local development database is remote (Neon), so the latency seen locally
is close to what Cloud Run adds on top of its own cold start.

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

### Directional BGE context wrappers

Production BGE skill-transfer comparisons use the same role prefixes as the
fine-tuning pipeline:

- Vacancy side: `Vacancy requires: <catalogue skill name and maintained aliases>`
- Student side: `Student has: <catalogue skill name and maintained aliases>`

The wrapper makes the direction of the decision explicit without changing
student or vacancy forms, database columns, skill IDs, proficiency credits, or
the overall match formula. The original skill text remains intact. TF-IDF
fallback behaviour is unchanged.

The current student-skill table stores skill ID, proficiency, source and
confirmation state; it does not store a reliable per-skill evidence passage.
Therefore the wrapper deliberately does **not** invent CV evidence or add
unverified project descriptions. Vacancy descriptions are not appended to
every required skill because doing so would mix unrelated job text into each
skill vector. A future evidence-aware wrapper needs a reliable persisted
skill-to-evidence link and matching training examples.

**Threshold caution:** the existing BGE similarity threshold (0.72) was
calibrated on the previous unwrapped catalogue representation. Directional
wrappers change the score distribution. Treat 0.72 as a conservative
transitional value, not a newly validated threshold; calibrate a production
threshold on the new human-reviewed validation split before deploying a
fine-tuned model or changing the threshold. The test split must remain untouched.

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

The warning on the CV page names the model and the command to install it. To
check which extractor a running install uses:

```bash
python -c "import MODULE1; print(MODULE1.spacy_nlp())"
```

`None` means the rules are running alone; anything else is the loaded model.

## Profile review and confirmation

`/student/profile/review` shows every part of the profile with where each
record came from (`from your CV` or `entered by hand`) and its confirmation
state. The student confirms with one explicit action, which sets
`student.profile_status='confirmed'` and `student.profile_confirmed_at`. Both
columns already existed; no schema change was made.

Any later edit (details, skills, education, experience, projects,
certifications, or a CV section save) puts the profile back to
`pending_confirmation` and clears the timestamp, so what was confirmed is never
silently different from what the employer sees. Items can be corrected in
place on the profile page with **Edit this record**; the row keeps its id and
its CV/manual source.

A CV record that repeats one the student already typed is not inserted a
second time; the manual record is kept exactly as written.

## When a student stops applying

An **accepted** offer is a confirmed placement. From then on `MODULE3.apply`
refuses a new application and the vacancy pages say why; this is enforced in
the backend, not only by hiding the button. Pending offers do not close the
list: a student may hold several offers, accept only one, and keep applying
until one is accepted. Accepting a second offer is still refused.

### Withdrawing an application

A student may withdraw their own application while its status is `applied`,
`shortlisted` or `interview` (the `WITHDRAWABLE` set in `MODULE3.py`).
`POST /module3/applications/<id>/withdraw` sets the status to `withdrawn`, adds
the change to `application_status_log`, cancels any scheduled interview, and
notifies both the student and the employer. The action is final: applying to
the same vacancy again is refused because the original application still
exists.

A pending or answered offer, an accepted placement, a rejection and a closure
are not withdrawn by the student. An offer is declined instead, and the other
states are already finished. The employer cannot shortlist or reject a
withdrawn application either, so the same transition rules hold on both sides.
The employer sees the status as **Withdrawn by student** and can filter for it.

The state is added by migration `2026-12-14_application_withdrawn.sql`, which
only adds one `application_status_t` value.

## Table search, sorting and pagination

Long tables share one implementation: `paging.py` reads `page`/`per_page`
(bounded to 10-100, default 20) from the query string, and the `pager` macro in
`templates/_pagination.html` renders the pager. The student, employer,
committee and administrator lists use it:

| Page | Tools |
| --- | --- |
| Student vacancies, applications, notifications | page size and pager; applications search and sort (recent, oldest, score); notifications have an unread-only filter |
| Employer dashboard vacancies | sort (newest, title, most applicants) and pager |
| Employer applicants for a vacancy, all applicants | search by name/programme, sort (score, name, applied date), pager; TUAH column and explanation |
| Administrator students, companies, accounts, committee | search, sort whitelist, counted SQL `LIMIT`/`OFFSET` pager |
| Committee dashboard | search, sort, pager |

Filters, sorting and paging are applied in SQL for the administrator lists, so
only the current page is loaded. Every query keeps its existing role and
ownership filters; adding a parameter never widens what a user may see.

## Measured performance (development database)

The project database is a remote Neon instance, and that dominates everything
below. Numbers are medians of three HTTP requests against a warm `python app.py`
(reloader on), measured with a logged-in session; browser rendering is excluded.

| Page | Median |
| --- | --- |
| Student dashboard `/module3/` | 11.5 s |
| Student vacancies, vacancy detail | 10.1 s, 10.2 s |
| Student applications, notifications, profile, CV | 6.5 s, 3.8 s, 4.9 s, 3.6 s |
| Employer dashboard, all applicants | 1.8 s, 1.2 s |
| Employer vacancy applicants, application detail | 5.9 s, 8.3 s |
| Committee dashboard, student detail | 1.7 s, 2.4 s |
| Admin dashboard | 2.5 s |

Match-cache micro-benchmarks (single student/vacancy pair, or a 10-vacancy
batch, via `benchmark_match_cache.py`):

The cache read was investigated after a batch appeared slower than uncached
scoring. It was never N+1: all pairs are read in one query, and that query
executes in about 0.3 ms server-side even with six matching rows. The cost was
one network round trip (about 300 ms to Neon; `SELECT 1` costs the same) per
read, plus 4-6 ms rebuilding the version strings with `inspect.getsource` on
every call. With the process memo below, repeated reads skip the database.

| Case (this development database) | Before | After |
| --- | --- | --- |
| Warm process, cached single pair | 330 ms | 0.2 ms |
| Warm process, cached 6-vacancy batch | 949 ms | 1.1 ms (0.18 ms/vacancy) |
| Warm process, cached 12 students x 1 vacancy | 1621 ms | 3.1 ms |
| Warm process, uncached 6-vacancy batch | 15-18 ms | 15-18 ms (unchanged) |
| Cache read after the 15 s catalogue refresh | 300-950 ms | 600-700 ms |
| Cold cache, 6-vacancy batch (one read, scores, one write) | 1.9 s | 2.4 s |
| Cold process, first uncached match (BGE model load) | 15.4 s | 46-138 s in this environment, unchanged |

Uncached scoring has no database read at all once a page has loaded its
student and vacancies, so for a bulk list it is a few milliseconds of CPU and
any cache read that reaches the database loses to it. The memo is what makes
the cached path competitive: warm reads are query-free, and a cold miss still
pays exactly one read and one batched write. Cold-cache and refresh figures
are dominated by round-trip jitter on this link (600 ms-1.5 s per query), not
by batch size or serialisation. No production benchmark was run.

One reliability fix came out of the same measurements: Neon closes pooled
connections that have been idle for a while, and psycopg2 only notices when a
statement fails. On a transactional connection (`connection()`), that failure
lands in the middle of a multi-statement write, which cannot be retried safely
- the CV review save was seen dying with `server closed the connection
unexpectedly`. `db.py` now pings a pooled handle that has been idle for more
than `DB_STALE_AFTER` seconds (default 20) and swaps in a fresh connection when
the server has dropped it; busy connections are not pinged.

## Tests

Every suite creates its own throwaway accounts and removes them again, so a
stale test account is not left behind. Run them all, or filter by name:

```powershell
python run_tests.py            # every suite
python run_tests.py cv schema  # suites whose name contains cv or schema
```

They run one after another on purpose: the database is remote and its
connection budget is small. The suites cover schema drift, TUAH and
programme scoring, BGE/TF-IDF skill matching, the match cache, CV
intelligence, the student and employer journeys, offers, password policy
and the training data pipeline.

The first suites need no database. `schema_check.py` compares migrations with
the live catalogue, and `_ui_link_check.py` compares every template link, form
and `static_url()` with the URL map, so a mistyped endpoint or a missing CSS
file is reported here instead of on the page someone opens.

The `pages` suite (`_page_crawl.py`) opens every GET page as one real account
of each role, with real record ids, and fails on anything that is not 200, 302
or 404. It only reads: it moves the offer-expiry and vacancy-housekeeping clocks
forward so no housekeeping runs during the crawl.

Static files are linked through `static_url()` in the templates, not
`url_for('static')`. It adds a version taken from the file's modification time,
so a changed stylesheet is never served from a browser or phone cache after a
deploy, and nobody has to bump a version number by hand.


## Database migrations

Migrations are applied by hand. They are additive and idempotent: none of them
drops a table, a column or a row. Apply them **in this order** from `Code/`:

| # | File | What it adds |
|---|------|--------------|
| 1 | `2026-11-23_committee_rename.sql` | `supervisor` -> `committee` table/columns and the matching enum labels |
| 2 | `2026-11-25_profile_and_chat.sql` | `user_profile`, `conversation`, `conversation_member`, `message` |
| 3 | `2026-11-27_vacancy_soft_delete.sql` | `vacancy.deleted_at`, `vacancy.deleted_by` |
| 4 | `2026-11-29_application_closed.sql` | `application_status_t` gains `closed` |
| 5 | `2026-11-30_qualification.sql` | qualification enums, `student_education.qualification_level`, `vacancy.eligible_qualification` |
| 6 | `2026-12-02_experience_contact_and_levels.sql` | `student_experience.contact_person`, `secondary` qualification level |
| 7 | `2026-12-04_custom_skills.sql` | `skill_category` gains `OTHER` |
| 8 | `2026-12-08_tuah_score.sql` | `student.tuah_score` and its range check |
| 9 | `2026-12-08_committee_assignment_source.sql` | `student.committee_assignment_source` and its check |
| 10 | `2026-12-08_match_cache.sql` | `match_cache` and its two ranking indexes |
| 11 | `2026-12-09_improvements.sql` | offer limit, vacancy city/postcode/weeks, `vacancy_programme`, notification dedupe |
| 12 | `2026-12-11_resume_share_token.sql` | `student.resume_share_token` and its unique index |
| 13 | `2026-12-11_resume_sections.sql` | `student.resume_share_sections` |
| 14 | `2026-12-14_application_withdrawn.sql` | `application_status_t` gains `withdrawn` |

A database missing any of these does not fail at startup: it fails the moment a
request touches the missing object, as `psycopg2.errors.UndefinedColumn` (for
example `column "committee_assignment_source" does not exist` on the first
login). Compare a database with the code at any time:

```powershell
python schema_check.py
```

Exit status 0 means the schema is current, 1 lists the migrations still to run
in order with the exact `psql` commands, and 2 means the database could not be
read. The same check runs once per process on the first request and logs a
warning, and an `UndefinedColumn`/`UndefinedTable` error is logged with the
missing object and the command that fixes it instead of only a traceback.

## TUAH Index matching factor

LI-Match accepts a **student-reported TUAH Index score**; it does not calculate or verify the university's Index. The value is stored in `student.tuah_score` and is shown as self-reported.

Apply the TUAH and committee migrations (entries 8 and 9 of [Database migrations](#database-migrations)) before running the updated application. Run them in this order from the `Code` directory:

```powershell
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/2026-12-08_tuah_score.sql
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/2026-12-08_committee_assignment_source.sql
```

The migrations add nullable columns and constraints; they do not drop existing profile, matching, or committee data. Existing committee assignment provenance stays NULL because the original source cannot be reliably inferred. Until an assignment is explicitly recorded as automatic or manual, the application treats an existing non-null assignment as administrator-controlled.

The reported score is retained unchanged. For matching only, LI-Match maps the official TUAH star band to a discrete 0–100 contribution: below 81 points = 0; 81–100 = 20; 101–200 = 40; 201–300 = 60; 301–400 = 80; above 400 = 100. For example, the supplied TUAH screenshot shows 185 total points and two stars, so it contributes 40 matching points. A missing score is unavailable and its factor weight is redistributed by the existing weighted-average logic. LI-Match does not calculate the Index or independently verify the reported score.

The reported score and its star band are shown wherever a match is
explained: the student's own profile, profile review, vacancy page and
application page; the employer's applicant list, applicant detail page and
all-applicants page; the committee's student page; and the admin student page.
Each of them labels the value **self-reported** and includes the same
expandable explanation, `templates/_tuah_explanation.html`, so nobody has to
leave the page to find out what the number means.

### What the explanation says

One reusable panel (a `<details>` block, closed by default so it does not
shout) covers, in this order: what the Index is; what it measures and why it
matters; where a student's number comes from; the four numbers that are easy
to confuse (reported total, star band, 0–100 matching contribution, overall
match score); the published bands; three worked examples; how the contribution
reaches the total; what TUAH does not measure; and why LI-Match does not
calculate or verify it.

The bands and the worked examples are not typed into the template. They come
from `tuah.BANDS` and `tuah.worked_examples()`, rendered through the
`tuah_bands()`/`tuah_examples()` Jinja globals, so the table a reader sees is
produced by the same functions the engine calls. `test_tuah.py` checks that
every band endpoint agrees with `star_rating`, that every whole point from 0 to
1000 falls in exactly one band, and that the two example weights still match
the `options.PRIORITIES` presets (Balanced 25%, TUAH Index 45%).

### Sources, and what is not claimed

The bands come from UTeM HEPA's 2023 handbook *Menjuarai Khidmat Insani,
Mengundang Kesejahteraan*, section “Indeks TUAH”, pages 14–15
(<https://hep.utem.edu.my/wp-content/uploads/Tuah-2023_SF-2.pdf>). The
handbook describes six indicators (E1–E6) that build the total, the eight TUAH
dimensions, competency levels for the total (Novice, Intermediate, Advanced,
Distinguished above 80) and the star tiers inside the top band.

Only the star tiers are used, and the panel says so. It does **not** attach a
meaning to an individual star beyond “more TUAH points, inside the top
competency band”, because the handbook gives no per-star description; it does
not reproduce the E1–E6 points tables, because LI-Match receives only the
finished total; and it does not assign competency levels. Open questions in the
published rubric (event stacking, yearly CGPA award, duplicate/cap rules, the
blank international E6 value, scores below 20) are recorded in
`docs/TUAH_FAIX_COMMITTEE_REASONING_AUDIT_2026-12-08.md` and are exactly why
LI-Match does not recalculate the Index.

Administrators can correct a mistyped TUAH total on the student page (Admin →
Students → student → “Academic facts”); saving recalculates that student's
stored application scores and notifies them, like the other academic facts.

The fourth matching weight continues to use the legacy database column name `match_config.experience_weight` so existing installations and stored vacancy configurations remain compatible. In the application UI and matching explanations, that factor is labelled **TUAH Index**; work-experience records remain in the student's profile but no longer contribute to the match score.

## Persistent match-result cache

Student recommendation and vacancy-list pages use a persistent cache keyed by
(student, vacancy). The cache stores the current overall score and complete
score breakdown, including matched, similar and missing skills. Existing
`match_result` rows remain application-linked snapshots; the new
`match_cache` table is the reusable current result for pairs whether or not
the student has applied.

The cache migration is entry 10 of [Database migrations](#database-migrations); it runs after the TUAH and committee migrations:

```powershell
psql "$env:DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/2026-12-08_match_cache.sql
```

Cache validity is checked using a SHA-256 fingerprint of the scoring inputs:
confirmed student skills and proficiency, CGPA, programme and reported TUAH;
vacancy skills, required flags, skill weights, minimum CGPA, programme and
matching weights; plus the active backend, model identity, similarity
threshold, matcher source and scoring-function source. Changed inputs produce
a cache miss and replace that pair's row on the next request. Stale rows are
never returned as current.

The cache reads all requested student-vacancy pairs and the skill-catalogue
fingerprint in one query, then writes all misses in one batch. This covers both
one student's vacancy ranking and one vacancy's student ranking; application
refreshes batch their unique pairs and deduplicate repeated applications. A
composite primary key prevents duplicate current rows. Concurrent cold requests
may do duplicate calculation, but the atomic upsert leaves one complete current
result. The cache stores no CV text or source documents.

Repeated reads of the same pairs are answered from a small process-local memo of
already-validated results, so re-rendering a list costs no database round trip.
Each memo entry carries the same input fingerprint and both version strings as
the stored row, so a changed profile, TUAH value, vacancy requirement, alias
table or scoring formula invalidates it immediately. The skill-catalogue hash is
re-read at most once every `MATCH_CACHE_CATALOGUE_TTL` seconds (default 15);
that interval bounds how long an edit made by another process can go unnoticed,
and is still far tighter than the process-lifetime skill catalogue `skillmatch`
keeps. On the development database, where one round trip costs about 300 ms,
this is what keeps bulk recommendation lists competitive: a warm six-vacancy
batch costs under 1 ms instead of one round trip per read.

The database itself is not the slow part: the cache read executes in about
0.3 ms server-side even with six matching rows. One batched read costs one
round trip, and that round trip is the whole difference between a warm cache
read and in-process scoring.

For a fine-tuned model whose weights change without changing the configured
model path, set `BGE_MODEL_VERSION` to a new identifier when deploying that
model. The default model source, backend configuration, threshold configuration and
matcher code are fingerprinted automatically. Cache validation does not load
SentenceTransformer just to discover whether a saved result can be reused; a
cache hit can therefore avoid a cold BGE model load as well as the similarity
calculation. If model availability or weights change while the configured
backend remains `auto`, set `BGE_MODEL_VERSION` to a new identifier so old
results are invalidated. After applying the migration in a test/staging database, compare one
uncached score with repeated cache hits (the script prints IDs, scores and
timings only; it does not print profile or CV contents):

```powershell
py benchmark_match_cache.py --student-id 123 --vacancy-id 456 --repeat 5
```

Replace the IDs with existing test records. The first cached call reports
whether it was a hit or miss; repeated calls should be hits. This measures
matching/cache work only, not complete page-render latency.

The additive migration has been applied to the project's development
database; it has not been applied to production.

## Automatic committee assignment

The current committee model stores individual staff accounts, not standalone group records. Automatic allocation therefore maps a student's programme to an explicit department label and assigns the student only when there is exactly one active matching committee account.

- **AI:** BAXI, Artificial Intelligence, or the official Bachelor of Computer Science (Artificial Intelligence) with Honours title. Accepted committee department labels: `AI`, `Artificial Intelligence`, `Faculty of Artificial Intelligence`, or `Computer Science Artificial Intelligence`.
- **Cyber Security:** BAXZ, Cyber Security, Computer Security, or the official Bachelor of Computer Science (Computer Security) with Honours title. Accepted department labels: `Cyber Security`, `Cybersecurity`, `Computer Security`, `Faculty of Cyber Security`, or `Computer Science Computer Security`.

The check runs when an administrator creates/imports a student, when a student saves profile or CV-derived personal details, when an administrator edits programme details, and at sign-in. Explicit administrator assignments are preserved during automatic checks. Automatically assigned students are refreshed when their programme changes; stale automatic assignments are cleared when the new programme has no unique active group account. Existing placements follow the student's changed committee supervisor. Missing, inactive, unknown, or ambiguous group accounts leave the student unassigned for admin review. No committee accounts are created automatically; administrators must create accounts using real staff details.
