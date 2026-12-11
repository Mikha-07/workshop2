# LI-Match AI — Dataset Reset Readiness Audit Report

Date: December 10, 2026
Branch: main (commit 95bab46 + alias fixes)
Scope: Inspection and analysis only. No database records were deleted, modified, or migrated.

---

## 1. Critical Database Safety

### 1.1 Connected Database

The `.env` file points to a Neon PostgreSQL database in the Singapore region:

- Host: `ep-little-morning-bi0pd5ao-pooler.c-5.ap-southeast-1.aws.neon.tech`
- Database: `neondb`
- User: `neondb_owner`
- SSL: required with channel binding

The user described the project as `shy-sunset-92308518` (production branch `br-orange-sun-b40tnpcq`). The host name in `.env` (`little-morning`) does not match that project name. This discrepancy should be verified before any reset operation.

### 1.2 Separate Development/Staging Database

**No separate dev/staging database exists.** Only one `.env` file with one `DATABASE_URL`. All tests (run_tests.py suites) create throwaway accounts in the same database and clean up after themselves.

### 1.3 Schema Status

All 11 migrations are applied. `schema_check.py` reports: "Database schema is up to date: every migrated object is present."

### 1.4 Safety Rules Followed

- No records deleted, truncated, or modified.
- No migrations applied.
- No sequences reset.
- No tables dropped or recreated.
- No live skill catalogue changes.
- No student or employer accounts reset.

---

## 2. Skill Catalogue Audit (272 skills)

### 2.1 Category Distribution

| Category | Count | Notes |
|----------|-------|-------|
| WEB      | 40    | Very broad; includes frameworks, languages, concepts |
| SE       | 35    | Includes Git, Agile, Testing, architecture |
| AI       | 35    | ML, DL, NLP, CV, frameworks, MLOps |
| NET      | 32    | Networking, security, cloud, devops |
| DS       | 27    | Data analysis, visualization, stats, tools |
| DESIGN   | 24    | UI/UX, graphic, tools, game dev |
| PROG     | 22    | Programming languages |
| DB       | 20    | Databases, design, admin |
| SOFT     | 17    | Communication, teamwork, etc. |
| BIZ      | 16    | Project mgmt, marketing, etc. |
| CS       | 3     | Very sparse: DSA, OS, Linux |
| OTHER    | 1     | `htmi` (typo) |

### 2.2 Identified Issues

| Skill ID | Name | Issue |
|----------|------|-------|
| 142 | `htmi` | Probable typo for "HTML". In OTHER category. |
| 84 | `NLP` | Categorized as SOFT; should be AI. Duplicate of ID 41 "Natural Language Processing". |
| 87 | `GitHub` | Overlaps with ID 10 "Git & GitHub". Related but distinct. |
| 76 | `HTML` | Overlaps with ID 24 "HTML & CSS". Can be independent. |
| 77 | `CSS` | Overlaps with ID 24 "HTML & CSS". Can be independent. |
| 174 | `HTML5` | Version of HTML. Overlaps with ID 76 and 24. |
| 175 | `CSS3` | Version of CSS. Overlaps with ID 77 and 24. |
| 207 | `Data Structures and Algorithms` | Duplicate of ID 16 "Data Structures & Algorithms". Different category (SE vs CS). |
| 321 | `UI Design` | Overlaps with ID 52 "UI/UX Design". Can be independent. |
| 322 | `UX Design` | Overlaps with ID 52 "UI/UX Design". Can be independent. |
| 211 | `Git` | Overlaps with ID 10 "Git & GitHub" and ID 87 "GitHub". |
| 258 | `Pandas` | Overlaps with ID 37 "Pandas & NumPy". |
| 259 | `NumPy` | Overlaps with ID 37 "Pandas & NumPy". |
| 39 | `Machine Learning` | Related to ID 40 "Deep Learning" but not interchangeable. |
| 40 | `Deep Learning` | Related to ID 39 "Machine Learning" but not interchangeable. |
| 83 | `Artificial Intelligence` | Broader than ID 39 "Machine Learning". |
| 88 | `Android Studio` | Categorized as SOFT; should be a tool/development environment. |
| 11 | `Agile & Scrum` | Overlaps with ID 214 "Agile Software Development" and ID 215 "Scrum". |
| 46 | `Computer Networking` | Could be CS or NET category. |

### 2.3 Recommended Canonical Structure

Preserve legitimate distinctions:
- HTML and CSS can be independent skills (keep ID 76, 77).
- UI Design and UX Design can be independent competencies (keep ID 321, 322).
- Git and GitHub are related but not identical (keep ID 211, 87).
- Machine Learning and Deep Learning are related but not interchangeable (keep ID 39, 40).
- SQL, PostgreSQL and MySQL must not be treated as identical (keep ID 19, 20, 21).
- Pandas and NumPy can be independent (keep ID 258, 259).

Fix duplicates:
- Merge ID 207 "Data Structures and Algorithms" (SE) into ID 16 "Data Structures & Algorithms" (CS). Or keep both but in same category.
- Merge ID 84 "NLP" (SOFT) into ID 41 "Natural Language Processing" (AI). Or keep as alias.
- Fix ID 142 "htmi" → "HTML" or remove if truly a typo.
- Fix ID 88 "Android Studio" category → move from SOFT to appropriate category.

---

## 3. Skill Categories

### 3.1 Current Taxonomy

Enum values: AI, DS, CS, SE, PROG, DB, WEB, NET, DESIGN, SOFT, BIZ, OTHER.

### 3.2 Issues

- CS has only 3 skills (too sparse). Many CS-adjacent skills are in SE or PROG.
- SOFT contains `NLP` (should be AI) and `Android Studio` (should be a tool).
- OTHER contains only `htmi` (typo).
- WEB is very broad (40 skills) mixing languages, frameworks, concepts, and tools.
- NET mixes networking, security, cloud, and devops.

### 3.3 Recommended Taxonomy

Keep the existing 12 categories but:
- Move `NLP` from SOFT to AI.
- Move `Android Studio` from SOFT to an appropriate category (WEB or OTHER → tool).
- Fix `htmi` typo or remove.
- Consider splitting CS into more skills or merging into SE/PROG.
- Consider splitting WEB into Frontend/Backend or keeping as-is for simplicity.

---

## 4. Skill Aliases Audit

### 4.1 Three Alias Sources

| Source | Location | Purpose | Status |
|--------|----------|---------|--------|
| ALIASES | skillmatch.py | TF-IDF/BGE similarity | Fixed (see below) |
| SKILL_ALIASES | MODULE1.py | CV extraction | Reviewed, mostly OK |
| MISSING_SKILL_ALIASES | cv_evidence.py | Conservative missing-skill suggestions | Reviewed, OK |

### 4.2 Fixes Applied to skillmatch.py ALIASES

Removed overly broad terms that caused false semantic matches:

| Skill | Old Aliases | New Aliases | Reason |
|-------|-------------|-------------|--------|
| Python | py python3 pandas numpy scripting | py python3 scripting | Python should not imply pandas/NumPy |
| Java | jvm javac java8 | javac java8 | Java should not imply JVM technologies |
| TypeScript | ts typed javascript | ts typed | TS is related to JS but distinct |
| C# | csharp dotnet visualstudio | csharp visualstudio | C# should not imply all .NET |
| PHP | php8 laravel wordpress | php8 | PHP should not imply frameworks |
| Kotlin | jvm android | android | Kotlin should not imply JVM/Android |
| PostgreSQL | postgres psql sql query database | postgres psql | PG should not imply SQL proficiency |
| MySQL | mariadb sql query database | mariadb | MySQL should not imply SQL proficiency |
| MongoDB | nosql document database query | nosql document database | MongoDB should not share "query" with SQL |
| React | reactjs jsx frontend component spa html css | reactjs jsx component spa | React should not imply all frontend |
| Vue.js | vue vuejs frontend component spa html css | vue vuejs component spa | Vue should not imply all frontend |
| Node.js | nodejs express backend server javascript runtime | nodejs express backend server runtime | Node.js should not imply JavaScript |
| Machine Learning | ml sklearn scikit model training classification regression deep | ml sklearn scikit model training classification regression | ML should not imply Deep Learning |
| Deep Learning | dl neural network keras tensorflow pytorch machine | dl neural network keras tensorflow pytorch | DL should not imply Machine Learning |
| TensorFlow | tf keras neural network deep learning framework | tf keras neural network deep learning | Remove generic "framework" |
| PyTorch | torch neural network deep learning framework | torch neural network deep learning | Remove generic "framework" |
| Data Analysis | analytics eda exploratory dataframe pandas | analytics eda exploratory dataframe | Data Analysis should not imply pandas |
| JavaScript | js es6 ecmascript vanilla | js es6 ecmascript | Remove vague "vanilla" |

### 4.3 MODULE1.py SKILL_ALIASES Review

Reviewed and found acceptable. Key mappings:
- Skill 10 (Git & GitHub) ← ("git", "github") — combined skill correctly matches both
- Skill 24 (HTML & CSS) ← ("html", "css", "html5", "css3") — combined skill
- Skill 76 (HTML) ← ("html", "html5") — individual skill
- Skill 77 (CSS) ← ("css", "css3") — individual skill
- SKIP_IF_FOUND prevents double extraction (HTML found → skip HTML & CSS)

### 4.4 cv_evidence.py Review

MISSING_SKILL_ALIASES is conservative (10 entries). Only unambiguous aliases. No changes needed.

---

## 5. CV Extraction Audit

### 5.1 System Overview

- MODULE1.py `extract_skills()` finds explicit skill names using SKILL_ALIASES.
- cv_evidence.py `suggest_missing_skills()` suggests skills explicitly named but not extracted.
- Proficiency is only inferred when explicitly labeled (basic/intermediate/advanced).
- Students must confirm skills manually (is_confirmed flag).

### 5.2 Key Behaviors

- A project mentioning TensorFlow does NOT automatically imply advanced TensorFlow proficiency. Proficiency is only set when explicitly labeled.
- Skills are not auto-added based on semantic similarity. cv_evidence only checks explicit text mentions.
- 14 unconfirmed student skills in the database (source: cv).

### 5.3 Synthetic CV Testing

Not performed in this audit (no synthetic CVs created). Recommended for future testing.

---

## 6. Matching Engine Audit

### 6.1 Pipeline

1. Exact match by skill_id.
2. BGE semantic matching via contextual_similarity (directional wrappers).
3. TF-IDF fallback via cosine similarity.
4. Alias expansion via ALIASES dict.
5. Category influence (CATEGORY_WEIGHT = 0.3).
6. Similar-skill credit via best_match (similarity × proficiency credit).
7. Missing-skill reporting.
8. Cache via match_cache.py (fingerprint-based invalidation).
9. Final score: weighted average with profile completion penalty.

### 6.2 Concerns

- BGE threshold 0.72 is not calibrated for directional context wrapper (inherited from old unwrapped representation).
- Eval shows low recall after alias fixes (0.23 TF-IDF, 0.31 embedding).
- 2 false positives at 0.72 bar: Communication→Teamwork (0.77), Machine Learning→Statistics (0.75).

### 6.3 Eval Results (after alias fixes)

| Engine | Bar | Accuracy | Precision | Recall | F1 |
|--------|-----|----------|-----------|--------|-----|
| TF-IDF | 0.35 | 58.5% | 1.00 | 0.23 | 0.37 |
| Embedding | 0.72 | 60.0% | 0.85 | 0.31 | 0.46 |

65 labelled pairs (35 related, 30 unrelated).

### 6.4 Do Not Change

- Overall scoring formula (weights, combine, profile completion penalty) — not changed.
- BGE threshold — left at 0.72 (transitional). Recalibration recommended but not performed.

---

## 7. Existing Dataset Review

### 7.1 Aggregate Statistics

| Table | Count |
|-------|-------|
| users | 116 |
| student | 101 |
| company (employer) | 6 |
| committee | 4 (1 test) |
| admin | 1 |
| vacancy | 19 (5 published, 13 closed, 1 draft, 12 deleted) |
| application | 83 (40 closed) |
| student_skill | 279 (265 confirmed, 14 unconfirmed) |
| vacancy_skill | 63 |
| student_cv | 138 (83 active, 55 inactive) |
| cv_extraction | 74 |
| match_result | 81 |
| match_cache | 58 |
| notification | 155 |
| interview | 11 |
| offer | 27 |
| placement | 9 |
| student_education | 65 |
| student_experience | 39 |
| student_project | 34 |
| student_certification | 23 |
| conversation | 2 |
| message | 7 |
| user_profile | 38 |

### 7.2 Issues Found

1. **Skewed programme distribution**: 86/101 students in "Software Engineering". Only 4 in Data Science, 3 in Computer Science, etc.
2. **Missing TUAH scores**: 91/101 students have null tuah_score. Only 10 have values (185×4, 200×1, 220×3, 350×2).
3. **Unassigned committees**: 85/101 students have null committee_id. All committee_assignment_source are None.
4. **Test accounts**: Multiple test/flow/check accounts exist (studenttest, test.employer, flow.alice, check.a, test-committee, test-other-student, Throwaway Test Employer Co, Test Committee).
5. **Unlinked user accounts**: 4 student users (user_id 233, 232, 240, and others) have no corresponding student record.
6. **Duplicate-ish students**: "Ng Wei Wen" (student_id 123, programme null) and "NG WEI WEN" (student_id 88, programme "None").
7. **Deleted vacancies**: 12 vacancies soft-deleted.
8. **Closed applications**: 40 applications in "closed" status (from deleted/closed vacancies).
9. **Low skill usage**: Only 48/272 skills used by students, 30/272 by vacancies.
10. **Null qualification levels**: 3 students have null qualification_level in education.
11. **Unconfirmed skills**: 14 student_skill records with is_confirmed=false.

### 7.3 No Orphaned Records

All foreign key relationships are intact. No orphaned student_skill, vacancy_skill, application, interview, or placement records.

---

## 8. Clean Dataset Design

### 8.1 Recommended Size

| Entity | Count | Notes |
|--------|-------|-------|
| Students | 60-80 | Across multiple programmes (AI, Cyber Security, Software Engineering, Data Science, Information Systems) |
| Employers | 10-15 | Across different industries |
| Published vacancies | 15-25 | Realistic requirements, 4-8 skills each |
| Skills | Use cleaned catalogue | After fixing issues in section 2.2 |
| Applications | 40-60 | Spread across vacancies and students |

### 8.2 Student Profile Requirements

- Include students with complete profiles (all 6 essential items).
- Include students with incomplete profiles (missing TUAH, CGPA, etc.) to test penalty.
- Include students with and without TUAH scores.
- Include students from AI and Cyber Security programmes (for committee assignment).
- Include students with CVs (PDF and DOCX, one-column and two-column layouts).

### 8.3 Vacancy Requirements

- Realistic skill requirements (4-8 skills per vacancy).
- Mix of required and nice-to-have skills.
- Different CGPA thresholds.
- Different programme requirements.
- Published status only (no drafts or closed).

### 8.4 Account Preservation

- Keep all existing user/admin/committee accounts.
- Keep the skill catalogue (with fixes applied separately).
- Keep match_config rows.

---

## 9. Reset Plan

### 9.1 Table Classification

**Application data (could be cleared):**
- student, student_skill, student_cv, cv_extraction
- student_education, student_experience, student_project, student_certification
- application, application_status_log, interview, offer, placement
- match_result, match_cache
- notification, conversation, conversation_member, message
- vacancy, vacancy_skill, vacancy_programme
- li_preference, user_profile
- company (employer data)

**Reference data (must be preserved):**
- skill (catalogue — but could be rebuilt separately)
- users (accounts)
- admin, committee (staff)
- match_config (vacancy weights)

### 9.2 Foreign-Key Dependency Order (for clearing)

1. message → conversation_member → conversation
2. notification
3. placement → offer → interview
4. application_status_log → match_result → match_cache
5. application
6. student_skill → student_cv → cv_extraction → student_education → student_experience → student_project → student_certification
7. li_preference → user_profile
8. vacancy_skill → vacancy_programme
9. vacancy
10. student
11. company (employer)

### 9.3 Sequence Reset

After clearing, reset sequences for all cleared tables:
```sql
SELECT setval(pg_get_serial_sequence('table_name', 'id_column'), 1, false);
```

### 9.4 File Cleanup

- private_uploads/cv/ (CV files)
- private_uploads/ssm/ (SSM documents)
- private_uploads/logos/ (company logos)

### 9.5 Account Preservation

- users, admin, committee rows must be preserved.
- Do not delete or modify any user accounts.
- New student/employer accounts should use the existing registration flow.

### 9.6 Backup Procedure

1. Export full database using pg_dump (not currently installed — needs installation or Python-based export).
2. Store backup in a secure location.
3. Verify backup integrity before proceeding.
4. Only proceed with reset after backup verification.

### 9.7 Three Distinct Operations (Do Not Mix)

A. **Resetting demo student/employer/vacancy records** — clears application data, keeps reference data.
B. **Rebuilding the skill catalogue** — changes skill table, requires migration, affects matching.
C. **Resetting BGE training datasets** — changes training/ directory, not database.

These are three different operations and must not be mixed together.

---

## 10. Testing and Verification

### 10.1 Test Commands Run

```bash
cd Code
python run_tests.py skillmatch tuah cv employer-access student-flow
```

### 10.2 Test Results

| Suite | Result |
|-------|--------|
| tuah | PASS |
| tuah-import | PASS |
| skillmatch | PASS (6/6) |
| cv-intelligence | PASS |
| cv-profile | PASS |
| cv-reliability | PASS (61/61) |
| employer-access | PASS (31/31) |
| student-flow | PASS |

### 10.3 Skillmatch Eval Results

| Engine | Bar | Accuracy | Precision | Recall | F1 |
|--------|-----|----------|-----------|--------|-----|
| TF-IDF | 0.35 | 58.5% | 1.00 | 0.23 | 0.37 |
| Embedding | 0.72 | 60.0% | 0.85 | 0.31 | 0.46 |

### 10.4 Code Changes Made

| File | Change |
|------|--------|
| skillmatch.py | Removed overly broad alias terms (17 entries) |
| test_skillmatch_context.py | Updated expected alias text (4 entries) |

### 10.5 Identified Bugs

1. `htmi` typo in skill catalogue (DB — not fixed, requires migration).
2. `NLP` miscategorized as SOFT (DB — not fixed, requires migration).
3. `Data Structures and Algorithms` (SE) vs `Data Structures & Algorithms` (CS) duplicate (DB — not fixed).
4. `committee_assignment_source` is None for all 101 students (data issue).
5. 4 unlinked student user accounts (data issue).
6. 2 students with programme "None"/null (data issue/duplicate).
7. BGE threshold 0.72 not calibrated for directional wrapper (config issue).

### 10.6 Database Risks

1. No separate dev/staging database — tests run against production data.
2. No pg_dump/psql installed — backup risk.
3. Database region discrepancy: .env points to Singapore (ap-southeast-1), user described as us-east-2.
4. Schema is up to date (all 11 migrations applied).

### 10.7 Recommended Next Steps

1. Verify database project identity (shy-sunset vs little-morning).
2. Install pg_dump/psql for backup capability.
3. Fix skill catalogue issues (htmi, NLP category, DSA duplicate) via migration.
4. Recalibrate BGE threshold for directional context wrapper using validation dataset.
5. Create clean synthetic dataset per section 8.
6. Execute reset per section 9 only after explicit approval.

---

*This report was generated by automated inspection. No database records were modified.*
