# TUAH, FAIX committee assignment and reasoning audit

**Date:** 8 December 2026  
**Repository:** `Mikha-07/workshop2`  
**Audit base:** `d2c9683c6725b88f6dcc580a783c86d57957865a`  
**Branch:** `feature/tuah-committee-reasoning-audit`

## Scope and status

This is an initial read-only code and official-programme audit. No production logic, database rows, schema, or credentials were changed. No application tests were run because this review used the repository source through GitHub and did not have the application's configured database/runtime.

## 1. TUAH index calculation

- Searched the repository code for `TUAH`; GitHub code search returned zero matches.
- No calculation, input fields, weights, or output field named TUAH could be located in the current repository snapshot.
- **Initial status superseded by follow-up research:** the repository itself has no TUAH implementation, but an official UTeM handbook containing the scoring rubric has now been located. See the research addendum below.

## 2. FAIX programme-to-committee assignment

### Official programme check

The FAIX official undergraduate programme pages currently identify:
- **BAXI** — Bachelor of Computer Science (Artificial Intelligence) with Honours.
- **BAXZ** — Bachelor of Computer Science (Computer Security) with Honours.

FAIX's undergraduate list separately labels Diploma in Artificial Intelligence as “will be offered soon” and the faculty programme page lists additional future programmes as upcoming. These should not be treated as active cohorts for automatic assignment until UTeM confirms they are offered.

Official sources:
- https://faix.utem.edu.my/en/academics/undergraduate-programmes.html
- https://faix.utem.edu.my/en/admission/undergraduate-local/list-of-programmes-local.html
- https://faix.utem.edu.my/en/academics/undergraduate-programmes/bachelor-of-computer-science-ai.html
- https://faix.utem.edu.my/en/academics/undergraduate-programmes/bachelor-of-computer-science-computer-security.html

### Current implementation findings

- Student records already have a `committee_id` relationship; committee pages use it to scope their student lists.
- Admin code currently supports manually assigning a committee to a student.
- The login handler authenticates the user and redirects by role; it does not currently assign a committee.
- The student guard loads the student profile and returns 403 when no profile exists; it does not perform allocation.
- Programme dropdown values are broad labels (including “Artificial Intelligence” and “Cyber Security”), not the official BAXI/BAXZ programme titles or codes.
- Committee records have a `department` text field, but the code does not define a reliable, unique relationship between a committee record and a FAIX programme.

### Recommended design before implementation

1. Create an explicit programme-family mapping that normalises accepted labels, official programme titles and codes:
   - AI family: BAXI / Bachelor of Computer Science (Artificial Intelligence) with Honours / Artificial Intelligence.
   - Cybersecurity family: BAXZ / Bachelor of Computer Science (Computer Security) with Honours / Cyber Security / Computer Security.
2. Store the selected committee for each family in an explicit database mapping, rather than guessing from a committee member's name or department text.
3. Enforce one committee per family with a database uniqueness constraint.
4. On the first authenticated student request, assign only if `student.committee_id IS NULL`, using a transaction and a row lock. Never silently overwrite an administrator's existing assignment.
5. If a programme is unknown or its committee is not configured, leave it unassigned and show an actionable admin warning; do not guess.
6. Confirm the actual committee accounts that should represent the AI and Cybersecurity families before enabling the rule.

## 3. Matching and reasoning audit

### Matching calculation

- `MODULE3.compute_match` is the single score-combination implementation.
- It combines skills, CGPA, programme and confirmed experience using the vacancy's configured weights.
- Missing factors are excluded and the remaining weights are renormalised.
- Programme fit is currently same programme = 100, related programme = 50, otherwise 0.
- A confirmed skill contributes according to proficiency (Basic 0.60, Intermediate 0.85, Advanced 1.00).
- A close skill can contribute partial credit through `skillmatch.best_match`.

### Reasoning/explanation implementation

- `explain.py` is primarily deterministic, rule-based explanation code; it is not a separately trained reasoning model or an LLM.
- It uses stored match components, profile data, CV text and confirmed experience to build the explanation.
- CV quotes are taken from source lines; the code does not intentionally fabricate quotations.
- Semantic similarity and keyword coverage are displayed as diagnostic signals; the code comments explicitly say they do not change the weighted match total.

### Risks worth testing/fixing

- `explain._mentions` uses substring matching (`term in line`) rather than word/token boundaries. This can produce false evidence when a short term appears inside a different word.
- `semantic_score` converts cosine similarity directly to a 0–100 display. This is a similarity indicator, not a calibrated probability of suitability; the UI must not imply it is a match probability.
- The BGE similarity threshold (0.72) was selected conservatively from a small labelled set. The repository's own notes report BGE F1 0.63 and TF-IDF F1 0.54 on the earlier 35 related-pair evaluation subset; this is not enough evidence to claim production-grade semantic reasoning.
- The current explanation logic should be tested with ambiguous skill names, substring collisions, missing CV text, duplicate evidence lines, related-but-not-equivalent skills, and missing profile data.

## 4. Work performed and verification

- Reviewed `login.py`, `admin.py`, `committee.py`, `MODULE1.py`, `MODULE3.py`, `matching.py`, `skillmatch.py`, `explain.py` and `options.py`.
- Checked current FAIX programme offerings against official UTeM/FAIX pages.
- Created this audit branch and report only.
- No application code or database schema was modified.
- No tests were run; runtime/database verification remains outstanding.

## Decisions needed to complete implementation

1. What exact formula and inputs define the **TUAH index**? It is not present in the repository.
2. Which existing committee account/staff member should be the one AI committee and which should be the one Cybersecurity committee?
3. Should postgraduate FAIX students be assigned to those same two programme-family committees, or handled separately?


## 5. Deep research addendum — official TUAH scoring rubric

### Primary source located

UTeM's official HEPA-hosted 2023 publication, *Menjuarai Khidmat Insani, Mengundang Kesejahteraan*, contains a section titled **Indeks TUAH** on printed pages 14–15 (PDF pages around 14–15). This is the strongest primary source found:
- https://hep.utem.edu.my/wp-content/uploads/Tuah-2023_SF-2.pdf
- Supporting UTeM press release: https://news.utem.edu.my/index.php/academics/184-press-releases/1174-pemerkasaan-mahasiswa-secara-holistik-menerusi-formula-tuah-index

The handbook says the six indicator scores are added cumulatively by year. It also describes eight TUAH dimensions, and the UTeM press release says each of the eight dimensions is assessed using the six indicators.

### Six scoring indicators

**E1 — Programme participation by role**
| Role | Points |
|---|---:|
| Participant | 2 |
| Committee member (AJK) | 6 |
| Treasurer | 7 |
| Secretary | 7 |
| Deputy director | 8 |
| Director | 10 |

**E2 — Programme level**
| Level | Points |
|---|---:|
| Faculty | 2 |
| Residential college | 2 |
| University | 3 |
| State | 5 |
| National | 8 |
| International | 15 |

**E3 — Recognition / competition achievement**
| Placement | Points |
|---|---:|
| 1st | 10 |
| 2nd | 7 |
| 3rd | 6 |
| 4th | 5 |
| 5th | 4 |
| Top 10 | 2 |

**E4 — Expertise / being a reference, judge, coach, facilitator, mentor, editor, emcee or media influencer (including writing)**
| Scope | Points |
|---|---:|
| Faculty / college | 5 |
| University | 10 |
| State | 12 |
| National | 15 |
| International | 20 |

**E5 — Recognised organisation / club / society participation**
| Organisation | AJK | Bureau | Treasurer | Secretary | Deputy chair | Chair |
|---|---:|---:|---:|---:|---:|---:|
| Recognised external agency | 4 | 5 | 7 | 7 | 9 | 12 |
| JAKSIS | 4 | 5 | 7 | 7 | 9 | 12 |
| Club / society / uniformed body | 3 | 4 | 6 | 6 | 8 | 11 |
| Student Representative Council (MPP) | 6 | 8 | 10 | 10 | 12 | 15 |
| Faculty society | 4 | 5 | 7 | 7 | 9 | 12 |

**E6 — Academic achievement and awards**
CGPA points:
| CGPA | Points |
|---|---:|
| 2.00–2.49 | 4 |
| 2.50–2.99 | 6 |
| 3.00–3.49 | 8 |
| 3.50 and above | 10 |

Award points:
| Award scope | Points |
|---|---:|
| University | 5 |
| State | 7 |
| National | 10 |
| International | Not specified in the handbook table |

### Overall score and competency bands

The handbook states that the six indicator scores are **summed cumulatively by year**. It does not describe a weighted average or percentage normalisation.

| Total score | Competency level |
|---|---|
| Minimum 20 (wording in the table) | Level 1 — Novice |
| 21–50 | Level 2 — Intermediate |
| 51–80 | Level 3 — Advanced |
| Above 80 | Level 4 — Distinguished / Cemerlang (Ikon) |

The handbook also shows star tiers within the top band:
- 81–100: 1 star
- 101–200: 2 stars
- 201–300: 3 stars
- 301–400: 4 stars
- Above 400: 5 stars

### Eight dimensions

1. Academic and Career
2. Management and Leadership
3. Sports and Recreation
4. Culture and National Identity
5. Volunteering
6. Technical and Innovation
7. Entrepreneurship
8. Ethics and Spirituality

The eight dimensions classify the areas of student development/activity. The press release says the six indicators are applied within each dimension. The handbook's score table lists the six indicators but does not fully spell out the database aggregation model (for example, whether the university stores six subtotals under each of eight dimensions, how cross-dimensional events are handled, or whether a single event can earn E1+E2+E3 simultaneously).

### Important ambiguities — do not silently guess

1. The rubric labels E1 and E2 separately. It is plausible that one programme participation can earn both role points and programme-level points, with E3 added if there is a placing/award, but the document does not give worked examples explicitly confirming stacking rules.
2. The score-band text has a boundary inconsistency: one table says “minimum 20” for Novice while another rendered table header is garbled. The press release says minimum score 20, then 21–50, 51–80 and above 80. Implement bands as 20, 21–50, 51–80, >80 only after confirming the intended treatment of scores below 20.
3. The E6 international award row has no point value in the published table.
4. The handbook does not state a cap on repeat activities, a deduplication policy, or a maximum annual score.
5. The handbook says scores are cumulative by year but does not clearly specify whether CGPA points are re-awarded each semester/year or counted once per academic year.
6. The handbook does not state whether all eight dimensions must be populated or whether a student can reach a competency level through activity concentrated in fewer dimensions.
7. The source is a 2023 publication. A current 2026 operational rubric or HEPA circular may supersede it.

### Implementation recommendation

Build TUAH as a transparent, auditable merit ledger:
- Store each approved activity/achievement as a source record with student, academic year, dimension, indicator, role/level/placement, evidence/verification status, points awarded, source/rubric version and approver.
- Calculate totals from approved ledger rows; do not store a manually editable total as the source of truth.
- Preserve indicator and dimension subtotals and show the points breakdown to students.
- Prevent duplicate claims for the same evidence/event/indicator.
- Keep rubric values versioned so future HEPA changes do not rewrite historical scores.
- Do not auto-award points from unverified CV text or inferred participation.
- Keep the international E6 award value and scoring boundary questions configurable/unreleased until HEPA confirms them.

### Research conclusion

A defensible first implementation can reproduce the published point tables and cumulative-sum concept, but it cannot claim exact parity with UTeM's live myUTeM/SMP implementation until the unresolved stacking, yearly CGPA, duplicate/cap, below-20, and international-award rules are confirmed. The official myUTeM FAQ confirms that students can view “TUAH TEJA INDEX Information”, but it does not publish the calculation details.



## 6. Follow-up implementation work

### TUAH scoring reference added

Added:
- `Code/tuah.py` — pure Python lookup functions for the published E1–E6 point tables, eight dimensions, cumulative approved-ledger totals, competency bands and star tiers.
- `Code/tests/test_tuah.py` — unit tests for published points, CGPA boundaries, competency boundaries, unscored international E6 awards and approved-record filtering.

Safety decisions in the module:
- It scores individual indicators but does **not** automatically stack E1+E2+E3 for a single event. That rule is not explicit in the handbook.
- International E6 award points return `None`, because the official table leaves the value blank.
- Scores below 20 remain unclassified rather than being assigned an invented band.
- CGPA scoring is exposed as a lookup only; the application does not decide whether to award it once per semester or academic year.
- Ledger totals include approved records only and retain dimension subtotals.

This is a scoring reference layer, not yet wired into student dashboards or a production database ledger. Database integration should follow only after HEPA policy ambiguities and the ledger schema are agreed.

### Reasoning evidence fix

Updated `Code/explain.py` so CV skill evidence matching uses whole-token/phrase boundaries instead of raw substring checks. This reduces false positives such as a short skill term being found inside a different word. The same correction is applied to the skills-section quote counter.

The weighted match formula in `MODULE3.compute_match` was not changed. The semantic and keyword signals remain diagnostic only.

### Committee assignment status

No automatic assignment was enabled. The code confirms the student table has `committee_id`, but the repository does not identify which actual committee account/ID is the AI committee and which is the Cybersecurity committee. Assigning students to guessed IDs would risk exposing student records to the wrong supervisor.

The safe implementation target remains:
- BAXI / AI programme aliases -> one explicitly configured AI committee.
- BAXZ / Computer Security aliases -> one explicitly configured Cybersecurity committee.
- Assign only when `committee_id IS NULL`; preserve administrator assignments.
- Unknown programme or missing mapping -> leave unassigned and flag for admin action.

The mapping needs real committee IDs (and a decision on postgraduate cohorts) before it can be activated.

### Verification status

- GitHub commits created for the TUAH reference module, its unit tests and the reasoning evidence fix.
- Tests have **not** been executed in the application's runtime; no configured database or local project environment was available through this GitHub-only workflow.
- No production database, student records, environment secrets or `main` branch were changed.


## 7. Product direction correction — TUAH is externally calculated

The project owner clarified that LI-Match must **not calculate the official TUAH Index**. Students should be asked to provide their existing TUAH score, and LI-Match should use that self-reported value as the replacement for the current work-experience factor in matching.

Accordingly:
- Removed the experimental `Code/tuah.py` scoring module and its unit tests. The earlier scoring reference is not part of the intended product.
- Do not collect activity evidence or calculate E1–E6 in LI-Match.
- Add a student profile field for the student's reported TUAH score, with clear wording that it is self-reported and not verified/calculated by LI-Match.
- Replace the experience factor with TUAH in the match configuration and score explanation; do not continue to count work-experience months in the total.
- Preserve the existing fourth-factor weight initially, so employer weight configurations still have four factors. The TUAH score must be converted to a documented 0–100 matching input; a sensible first implementation is to accept the reported numeric score and cap the matching input at 100, while retaining the original reported value for display. This cap/normalisation should be confirmed before production because official TUAH scores can exceed 100 (star tiers continue above 100).
- Missing TUAH score should be treated as unavailable and excluded/renormalised by the existing `combine` function, rather than silently treated as zero.

### Two programme committees

The intended committee structure is two programme-family committees:
1. Artificial Intelligence — BAXI and its approved programme-name aliases.
2. Cyber Security / Computer Security — BAXZ and its approved programme-name aliases.

The current schema models a committee login as an individual staff account (`users` + `committee`), not as a standalone programme group. Therefore two actual committee accounts cannot safely be fabricated. The accounts must be created for the nominated staff through the existing administrator committee-account workflow (or bulk import), with department/group values identifying AI and Cyber Security. Then the programme-to-group assignment can target those two configured groups. Never create fake staff names, emails, staff numbers or passwords.

Postgraduate programme coverage remains to be confirmed; until then, the mapping should only cover the two confirmed undergraduate programmes.
