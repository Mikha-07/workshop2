# Expanding CV evidence annotation candidates

The existing exact-catalogue-name pass misses CV passages that use common
alternative names for a skill. This optional pass searches parsed CVs for
**distinctive aliases** from `Code/skillmatch.py` and creates additional
human-review tasks.

Run it from the repository root after the normal Stage 2 export:

```powershell
py training/expand_cv_evidence_candidates.py --base-tasks training/exports/run-.../cv_evidence_annotation_tasks.jsonl --out training/exports/run-.../cv_alias_expansion
```

It reuses the exporter's read-only PostgreSQL connection, local split secret,
pseudonymisation and redaction. It writes only local files:

- `cv_evidence_alias_expansion_tasks.jsonl`
- `cv_evidence_alias_expansion_summary.json`

All labels are null. Candidate discovery does not imply evidence: the reviewer
must decide among all five existing labels. Generic aliases, short terms and
high-noise terms found during the first annotation audit (for example, broad
terms such as "project", "design" and "application") are excluded to reduce
accidental matches. The old queue and its annotations remain a separate audit
artifact; regenerate a new queue after updating the script, and do not reuse old
annotations unless task IDs and passages are explicitly revalidated. Exact-name tasks already present in the
base task file are excluded. Existing student split assignments are preserved;
newly encountered student groups receive a deterministic split.

To review only the new training candidates, start the existing local CV
annotation UI with the expansion task file:

```powershell
py training/annotate_cv_evidence.py training/exports/run-.../cv_alias_expansion/cv_evidence_alias_expansion_tasks.jsonl
```

The UI continues to show training-split tasks only. Its annotation output is
saved beside the expansion task file. Keep both files local and private; inspect
redaction before sharing any passage externally.

**Important:** this is candidate-recall expansion, not automatic labelling and
not a guarantee that rare classes (especially work demonstrations or false
positives) will appear. Do not merge the expansion annotations into the
existing gold set or start fine-tuning until the combined labels have been
audited for duplicates, class coverage and student-level split integrity.
Validation and test candidates must remain unlabelled until an independent
evaluation labelling plan is in place.
