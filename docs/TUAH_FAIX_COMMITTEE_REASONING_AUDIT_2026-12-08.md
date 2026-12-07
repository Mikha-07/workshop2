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
- **Blocked:** the intended TUAH index definition is not documented in the repository. A formula should not be invented.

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
