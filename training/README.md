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

## 4. Annotate CV evidence locally

The single-user annotation interface runs only on your own computer. It does not send CV passages to an external service, and it only exposes tasks in the training split. Validation and test tasks remain unavailable in the interface.

From the repository root, after generating the dataset:

```powershell
py training/annotate_cv_evidence.py "training/exports/run-YYYYMMDDTHHMMSSZ/cv_evidence_annotation_tasks.jsonl"
```

Replace the example folder with the actual export folder printed by the exporter. Then open **http://127.0.0.1:8765** in your browser. The app saves each decision immediately to `cv_evidence_annotations.jsonl` beside the input task file. Stop the server with Ctrl+C. Run the same command again to resume; existing labels are loaded and can be revised.

You can choose a different output file or port:

```powershell
py training/annotate_cv_evidence.py "training/exports/run-.../cv_evidence_annotation_tasks.jsonl" --output "training/exports/run-.../my_annotations.jsonl" --port 8766
```

Keep the export folder and annotation output private. Do not put raw names, contact details, or other identifying information in reviewer notes. The original task file is never overwritten. The annotation file contains task IDs, labels, optional notes, and review timestamps; it does not duplicate CV passages.

### Evidence label policy

- `mentioned_only`: the skill appears, but the passage does not show its use.
- `demonstrated_in_project`: the passage shows the skill being used in a project.
- `demonstrated_in_work`: the passage shows the skill being used in employment/work.
- `demonstrated_elsewhere`: the passage shows the skill being used in another context.
- `not_relevant_or_false_positive`: the passage does not support the candidate skill.

Annotate only what the passage supports. If context is insufficient, use `mentioned_only` when it is clearly just a mention; use a note to explain genuine ambiguity. Do not infer proficiency from the skill name alone.

## 5. BGE label policy

- The current skillmatch_eval.py labels are the initial seed only.
- The seed set is small, authored by one reviewer, and is not an independent test set.
- Pairs inferred from category, co-occurrence, or shared vacancy demand are not labelled positive or negative.
- The all-catalogue pair file deliberately has a null label. Reviewers must label semantic transferability, not just topical similarity.
- Do not fine-tune or select thresholds using the same seed set and then call it a held-out evaluation. Create student-independent / pair-independent validation and test labels before model selection.

## 6. CV split and evidence limitations

Every generated task has gold_label=null and label_status=needs_human_review. Even a CV extraction with review_status=confirmed is not automatically a passage-level evidence label. Confirmed extraction status is preserved as provenance metadata only.

All passages for the same student are assigned to the same train, validation, or test split using a local HMAC secret. All CVs belonging to the same student stay together. The exporter balances both the number of students and the number of annotation tasks across the three splits. Exact repeated (skill, passage) examples are retained in the earliest split only; duplicates in validation or test are excluded if that same evidence already appears in an earlier split. After that cross-split filter, identical skill/passage tasks within a split are collapsed to one annotation task. The task records occurrence_count, while cv_evidence_occurrences.jsonl preserves each retained pseudonymous student/CV occurrence and its candidate provenance. The summary separately reports groups assigned to each split, groups still represented after cross-split filtering, groups removed completely, cross-split exclusions, and within-split collapses.

Important limitations:
- The current database is small (33 parsed CVs in the audit, with tasks from only a subset of students). This is suitable for a pilot annotation workflow, not for claiming a reliable trained CV model. A larger independently labelled test set will still be needed.
- The extractor currently creates skill entries with name and skill_id. The structured experience object also contains direct identifiers; this first exporter intentionally does not export that JSON object.
- Skill evidence passages are generated only where a catalogue skill name can be matched exactly in the sanitised CV text. Paraphrases and aliases may be missed.
- The script does not create synthetic positive pairs from students who happen to possess multiple skills.
- No model is trained, no runtime matching code is changed, and no production database rows are modified in Stage 2.

## 7. Tests

Run the standard-library tests from the repository root:

```powershell
py -m unittest discover -s training -p "test_*.py" -v
```

These tests do not connect to PostgreSQL or require student data.


## 8. Validate reviewed CV labels and prepare Colab files

After the training-split annotations have been reviewed, run this local-only preparation step from the repository root (or use paths relative to your current directory):

```powershell
py training/validate_and_prepare_cv_dataset.py --tasks training/exports/run-.../cv_evidence_annotation_tasks.jsonl --annotations training/exports/run-.../cv_evidence_annotations.jsonl
```

By default, outputs are written to a `colab_ready` folder beside the annotation file. You can choose another output folder with `--out`.

The script fails closed if task IDs are missing/duplicated, annotations are duplicated or refer to unknown tasks, labels are invalid, any training task is unannotated, or an annotation targets validation/test data. It does not modify the source task or annotation files.

Outputs:
- `cv_evidence_train.jsonl`: training passages with the reviewed label in `gold_label` and `label_status=human_reviewed`.
- `cv_evidence_validation_unlabelled.jsonl`: validation passages, with no labels.
- `cv_evidence_test_unlabelled.jsonl`: test passages, with no labels.
- `cv_evidence_audit.json`: counts and validation results.

Reviewer notes are preserved verbatim. If notes still contain AI-suggestion wording, the audit flags the count; it does not rewrite notes. This script verifies structural integrity and split boundaries, not the semantic correctness of every human judgement. Validation and test labels must be created independently before they can be used for model selection or final evaluation.

Run tests:

```powershell
py -m unittest discover -s training -p "test_*.py" -v
```


## 9. Prepare BGE skill-pair review files

Run the BGE pair audit locally after the exporter has generated the two input files:

```powershell
py training/prepare_bge_skill_pairs.py --seed training/exports/run-.../bge_seed_pairs.jsonl --unlabelled training/exports/run-.../bge_pairs_needing_review.jsonl --out training/exports/run-.../bge_colab_ready
```

Outputs:
- `bge_legacy_seed_pairs_for_review.jsonl`: existing labels retained with an explicit `legacy_label_needs_independent_review` status.
- `bge_catalogue_pairs_unlabelled.jsonl`: catalogue pairs kept with `label=null`.
- `bge_pair_audit.json`: pair counts and structural validation.

The script treats pairs as directional: skill1 is the vacancy-wanted skill and skill2 is the student-held skill. Reversed pairs remain distinct because the operational transfer judgement may differ by direction. It rejects duplicate or contradictory directed seed pairs, self-pairs, labelled rows in the unlabelled queue, and overlap between the two inputs. It intentionally does not create a random train/validation/test split: the existing seed set is small, single-reviewer, and was previously used to tune the matching threshold. It must not be presented as an independent holdout or as verified gold data. Human review of catalogue pairs is a separate annotation task before supervised BGE fine-tuning.

## 10. Review BGE catalogue pairs locally

After the exporter creates `bge_pairs_needing_review.jsonl`, start the local-only review UI:

```powershell
py training/annotate_bge_skill_pairs.py training/exports/run-.../bge_pairs_needing_review.jsonl
```

Open **http://127.0.0.1:8766**. Each decision is saved immediately to `bge_pair_annotations.jsonl` beside the input file. Stop with Ctrl+C; rerunning the same command resumes existing decisions. The source pair queue is never modified.

The decision is directional:
- **1 — transferable:** the student's held skill (skill2) can practically satisfy the vacancy's wanted skill (skill1).
- **0 — not transferable:** it cannot practically satisfy that requirement.

Judge practical transfer, not just topical similarity. Leave a pair unlabelled when uncertain; use a note for borderline cases. Reversed pairs are separate decisions. The annotation file records skill IDs/names, label, optional note and timestamp; it does not duplicate embedding sentence text.

This is a single-reviewer annotation workflow. Do not call these labels independently verified ground truth, and do not use a random subset from the same review session as an independent human evaluation. The annotation UI does not train a model or alter runtime matching.

## 11. Consolidate original and V2 CV evidence annotations

After the original 245 annotations have been reviewed by the operator and V2 Claude suggestions have passed structural validation, consolidate them without losing provenance:

```powershell
py training/consolidate_cv_evidence_annotations.py --base-tasks training/exports/run-20261207T120723Z/cv_evidence_annotation_tasks.jsonl --reviewed-annotations training/exports/run-20261207T120723Z/cv_evidence_annotations.jsonl --v2-tasks training/exports/run-20261207T120723Z/cv_alias_expansion_v2/cv_evidence_alias_expansion_tasks.jsonl --v2-annotations training/exports/run-20261207T120723Z/cv_alias_expansion_v2/cv_evidence_annotations_v2.jsonl --out training/exports/run-20261207T120723Z/cv_consolidated
```

The command checks task IDs, annotation completeness, five-class labels, student-level split consistency, and duplicate skill/passage evidence across splits. It discards all validation/test annotations and writes those tasks without labels.

Outputs:
- `cv_evidence_train_user_reviewed.jsonl`: the 245 original annotations, treated as user-reviewed based on the operator's explicit confirmation.
- `cv_evidence_train_ai_provisional.jsonl`: the 106 V2 Claude suggestions, explicitly marked provisional and requiring human review.
- `cv_evidence_train_combined_experimental.jsonl`: both sources together, with per-row `label_provenance`, `is_gold_label`, `gold_label`, `suggested_label`, and `requires_human_review` fields. The V2 rows have `gold_label=null` and keep Claude's output in `suggested_label`. This is for controlled experiments only; do not treat the 106 AI suggestions as gold labels.
- `cv_evidence_validation_unlabelled.jsonl` and `cv_evidence_test_unlabelled.jsonl`: holdout tasks with no labels.
- `cv_evidence_consolidation_audit.json`: aggregate counts and structural checks.

The script does not claim semantic correctness. The combined experimental file must not be used for final evaluation, and the current V2 export contributes only one holdout task in total, which is insufficient for meaningful validation. Keep the original source files unchanged. All files remain local and should not be committed.
