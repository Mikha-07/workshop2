# LI-Match AI — BGE fine-tuning data

This folder's active training workflow is **BGE skill matching only**. CV extraction, CV skill suggestions, and proficiency display remain application logic; no CV reasoning model is trained here.

## 1. Export BGE-only data

Run from the repository root (or adjust paths if running from `Code/`):

```powershell
py -m pip install psycopg2-binary python-dotenv
py training/prepare_bge_export.py --out training/exports/bge_restart
```

The exporter uses the existing read-only PostgreSQL connection helper. It reads the skill catalogue and vacancy-skill demand only. It does not query CV tables, student records, or CV text.

Outputs:
- `bge_seed_pairs.jsonl`: existing manually authored labelled pairs from `Code/skillmatch_eval.py`.
- `bge_pairs_needing_review.jsonl`: catalogue pairs with null labels; never auto-labelled.
- `vacancy_skill_demand_context.jsonl`: aggregate context only, not a training label.
- `bge_export_summary.json`: export counts and limitations.

## 2. Prepare Colab splits

```powershell
py training/prepare_bge_colab_dataset.py --seed training/exports/bge_restart/bge_seed_pairs.jsonl --catalogue training/exports/bge_restart/bge_pairs_needing_review.jsonl --out training/exports/bge_restart/colab_ready
```

This writes `bge_train.jsonl`, `bge_validation.jsonl`, `bge_test.jsonl`, and `bge_dataset_summary.json`.

The split is grouped by unordered skill pair to prevent the same pair leaking across splits. Inputs are role-prefixed:
- `text1`: `Vacancy requires: ...`
- `text2`: `Student has: ...`

Labels are not generated or changed. Reversed directions are not synthesised; a reverse-direction label requires a separate judgement.

## 3. Data limitations

- The starting labels are the existing single-reviewer seed judgements.
- Those examples were previously used in threshold evaluation, so this split is an exploratory fine-tuning experiment, not an independent benchmark.
- The previous AI-assisted 200-row annotation file is deliberately excluded because its label distribution was 194 negative and 6 positive.
- Unlabelled catalogue pairs, vacancy co-occurrence, and CV content are not used as labels.
- Review and correct seed labels before relying on model results.

## 4. Build a larger human-review batch

After exporting the BGE catalogue files, create a review batch from the unlabelled catalogue pairs:

```powershell
py -m pip install sentence-transformers numpy
py training/select_bge_review_pairs.py --catalogue training/exports/bge_restart/bge_pairs_needing_review.jsonl --seed training/exports/bge_restart/bge_seed_pairs.jsonl --out training/exports/bge_restart/bge_review_batch_01.jsonl --sample-pairs 250
```

This selects 250 unordered skill pairs (500 directional review tasks by default). It uses the base BGE similarity score only to spread the sample across five score bands; the score is **not** converted into a label. Existing seed pairs are excluded, both directions are emitted for separate judgement, and every row keeps `label: null` until reviewed. The output summary records the band counts. Review the tasks and assign labels before using them for training.

### Audit completed annotations before training

The AI-assisted annotation file must be checked against the original task queue before training:

```powershell
py training/audit_bge_finetune_annotations.py --tasks training/exports/run-.../bge_finetune_review_tasks.jsonl --annotations training/exports/run-.../bge_finetune_annotations_all.jsonl --out training/exports/run-.../bge_finetune_annotation_audit.json
```

The audit checks exact task coverage, IDs and skill text against the source, duplicate tasks, both directions for every unordered pair, numeric binary labels, and non-empty provenance/reasons. It reports class balance and warns when the positive class is very small. It never creates or changes labels. A structurally valid file is not proof that its semantic judgments are correct; AI-assisted labels remain provisional and are not human-verified ground truth. Do not change labels just to force a balanced distribution.


Run its tests with:

```powershell
py -m unittest training.test_select_bge_review_pairs -v
```

## 5. Fine-tune in Google Colab

Open [`bge_finetune_colab.ipynb`](bge_finetune_colab.ipynb) in Google Colab. Upload the three files from `training/exports/bge_restart/colab_ready/` when prompted:
- `bge_train.jsonl`
- `bge_validation.jsonl`
- `bge_test.jsonl`

The notebook compares the base BGE model with a three-epoch `CosineSimilarityLoss` fine-tuning experiment. It selects a cosine threshold on validation only, then applies it unchanged to the test split. The dataset is very small, so metrics are exploratory. It downloads a ZIP of the fine-tuned model and a metrics JSON; it does not deploy the model or change the production matcher.

## 6. Tests

```powershell
py -m unittest training.test_prepare_bge_colab_dataset -v
```

No training or production matcher changes happen during data preparation.
