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

Run its tests with:

```powershell
py -m unittest training.test_select_bge_review_pairs -v
```


## 5. Prepare the larger reviewed fine-tuning run

The first 65-pair seed experiment is not enough to establish model quality. Use a separate, human-reviewed batch for the next experiment:

```powershell
py -m pip install sentence-transformers numpy

py training/select_bge_review_pairs.py --catalogue training/exports/bge_restart/bge_pairs_needing_review.jsonl --seed training/exports/bge_restart/bge_seed_pairs.jsonl --out training/exports/bge_restart/bge_review_batch_01.jsonl --sample-pairs 250
```

This creates up to 500 directional tasks from 250 unordered skill pairs. Each direction must be judged separately:

- **1** — the student's skill can reasonably satisfy the vacancy's required skill.
- **0** — it cannot reasonably satisfy that requirement.

The BGE similarity score is shown only to stratify which candidates are reviewed. It is not a suggested label and must never be copied into the label field. Leave labels null until a person reviews the pair. Keep both directions in the file, even when the two judgements differ.

After review, save the completed file as `bge_reviewed_batch_01.jsonl`. Then create pair-grouped splits:

```powershell
py training/prepare_bge_reviewed_dataset.py --reviewed training/exports/bge_restart/bge_reviewed_batch_01.jsonl --out training/exports/bge_restart/reviewed_colab_ready
```

The script rejects null/invalid labels, duplicate tasks, and malformed reverse pairs. It keeps both directions of an unordered pair in the same split to prevent leakage. Each split must contain both labels; if the script reports that a split lacks a class, review more pairs or use another documented split seed rather than weakening the checks.

Run tests:

```powershell
py -m unittest training.test_prepare_bge_reviewed_dataset training.test_select_bge_review_pairs -v
```

Upload the three JSONL files from `reviewed_colab_ready/` to `bge_finetune_colab.ipynb`. The notebook no longer assumes the original 45/9/11 row counts and checks pair-group leakage when group IDs are present.

**Do not use the 11-row test split to choose thresholds, epochs, or model settings.** Select the threshold on validation only, then evaluate the held-out test once. Keep the base-model comparison and the fine-tuned comparison on the exact same splits.

## 6. What counts as evidence that BGE is good?

BGE remains the candidate semantic encoder, not the whole matching algorithm. The production system uses its cosine similarity as one component in a deterministic skill-credit calculation. Before replacing the current base model with a fine-tuned checkpoint, compare both models on a newly reviewed held-out set and inspect false positives and false negatives.

Prioritise:
- directional hard negatives: skills that sound related but cannot satisfy the requirement;
- transferable positives: genuinely equivalent or substitutable skills with different names;
- boundary examples where partial overlap should not count as a full match;
- consistent reviewer decisions and reasons.

Report precision, recall, F1, balanced accuracy, ROC-AUC, and average precision, alongside the confusion matrix and examples of mistakes. A model is not accepted because accuracy alone is high. If the fine-tuned model does not beat the base model consistently on the untouched test set, keep the base model.

## 7. Fine-tune in Google Colab

Open [`bge_finetune_colab.ipynb`](bge_finetune_colab.ipynb) in Google Colab. Upload the three files from `training/exports/bge_restart/colab_ready/` when prompted:
- `bge_train.jsonl`
- `bge_validation.jsonl`
- `bge_test.jsonl`

The notebook compares the base BGE model with a three-epoch `CosineSimilarityLoss` fine-tuning experiment. It selects a cosine threshold on validation only, then applies it unchanged to the test split. The dataset is very small, so metrics are exploratory. It downloads a ZIP of the fine-tuned model and a metrics JSON; it does not deploy the model or change the production matcher.

## 8. Tests

```powershell
py -m unittest training.test_prepare_bge_colab_dataset -v
```

No training or production matcher changes happen during data preparation.
