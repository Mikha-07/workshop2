# LI-Match AI — Stage 2 dataset preparation

This folder prepares two separate datasets from the existing LI-Match AI PostgreSQL database:

1. BGE skill-pair data, seeded only from the manually authored labels already in Code/skillmatch_eval.py.
2. CV evidence annotation tasks, built from parsed CV text and catalogue skill candidates. These are annotation tasks, not training labels.

The exporter is read-only. It opens PostgreSQL with default_transaction_read_only=on, sets the transaction read-only again, runs SELECT statements only, and rolls the transaction back before closing it. For stronger protection, use a database role that has SELECT permission only.

## 1. Install / configure

From the repository root, use the same virtual environment as the application:

```powershell
py -m pip install psycopg2-binary python-dotenv
```

The exporter reads DATABASE_URL from the environment or Code/.env. Never commit .env or paste its contents into a report.

## 2. Run the export

From the repository root:

```powershell
py training/prepare_dataset.py
```

Or choose an output folder:

```powershell
py training/prepare_dataset.py --out training/exports/first-audit
```

The script creates a local-only training/.dataset_split_secret file. Keep it private and do not delete it between exports if you want stable student-level splits. It is ignored by Git. A new secret changes pseudonyms and split assignments.

## 3. Output files

| File | Purpose |
|---|---|
| bge_seed_pairs.jsonl | Existing manually labelled related/unrelated pairs, enriched with the same aliases used by the runtime matcher |
| bge_pairs_needing_review.jsonl | Catalogue pairs with a null label; human review required |
| cv_evidence_annotation_tasks.jsonl | One sanitised annotation task per unique skill/passage within each split, with null gold labels and occurrence_count |
| cv_evidence_occurrences.jsonl | Pseudonymous student/CV provenance for every retained occurrence, linked to its annotation task |
| vacancy_skill_demand_context.jsonl | Aggregated vacancy skill counts; context only, never a similarity label |
| dataset_summary.json | Counts, privacy notes, exclusions and known limitations |

No raw student ID, CV ID, full CV text, email, phone, matriculation number, extracted name, or location field is intentionally exported. CV passages are redacted before output, but automated redaction is not perfect: inspect the files locally before sharing them with annotators or uploading them to Colab.

## 4. Label policy

### BGE

- The current skillmatch_eval.py labels are the initial seed only.
- The seed set is small, authored by one reviewer, and is not an independent test set.
- Pairs inferred from category, co-occurrence, or shared vacancy demand are not labelled positive or negative.
- The all-catalogue pair file deliberately has a null label. Reviewers must label semantic transferability, not just topical similarity.
- Do not fine-tune or select thresholds using the same seed set and then call it a held-out evaluation. Create student-independent / pair-independent validation and test labels before model selection.

### CV intelligence

Allowed evidence labels for human annotation:

- mentioned_only
- demonstrated_in_project
- demonstrated_in_work
- demonstrated_elsewhere
- not_relevant_or_false_positive

Every generated task has gold_label=null and label_status=needs_human_review. Even a CV extraction with review_status=confirmed is not automatically a passage-level evidence label. Confirmed extraction status is preserved as provenance metadata only.

All passages for the same student are assigned to the same train, validation, or test split using a local HMAC secret. All CVs belonging to the same student stay together. The exporter balances both the number of students and the number of annotation tasks across the three splits. Exact repeated (skill, passage) examples are retained in the earliest split only; duplicates in validation or test are excluded if that same evidence already appears in an earlier split. After that cross-split filter, identical skill/passage tasks within a split are collapsed to one annotation task. The task records occurrence_count, while cv_evidence_occurrences.jsonl preserves each retained pseudonymous student/CV occurrence and its candidate provenance. The summary separately reports groups assigned to each split, groups still represented after cross-split filtering, groups removed completely, cross-split exclusions, and within-split collapses.

## 5. Important current limitations

- The current database is small (33 parsed CVs in the audit, with tasks from only a subset of students). This is suitable for a pilot annotation workflow, not for claiming a reliable trained CV model. A larger independently labelled test set will still be needed.
- The extractor currently creates skill entries with name and skill_id. The structured experience object also contains direct identifiers; this first exporter intentionally does not export that JSON object.
- Skill evidence passages are generated only where a catalogue skill name can be matched exactly in the sanitised CV text. Paraphrases and aliases may be missed; annotators should be able to add missing skill candidates.
- The script does not create synthetic positive pairs from students who happen to possess multiple skills.
- No model is trained, no runtime matching code is changed, and no production database rows are modified in Stage 2.

## 6. Tests

Run the standard-library tests from the repository root:

```powershell
py -m unittest discover -s training -p "test_*.py" -v
```

These tests do not connect to PostgreSQL or require student data.
