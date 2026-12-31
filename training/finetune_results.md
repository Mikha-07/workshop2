# Fine-tune results

## Small model with aliases (production)

Model path: `training/bge_limatch_small_alias` and `Code/models/bge_limatch_small_new`

- Validation threshold: 0.742
- Validation AUC: 0.9862
- Validation F1: 0.9412
- Held-out test AUC: 0.9848
- Held-out test average precision: 0.9617
- Held-out test F1 at validation threshold: 0.8846
- Held-out test precision: 0.8519
- Held-out test recall: 0.9200
- Held-out test confusion (TN FP FN TP): 59, 4, 2, 23

## Small model without aliases

- Validation threshold: 0.7309
- Validation AUC: 0.9626
- Validation F1: 0.8511
- Held-out test AUC: 0.9098
- Held-out test F1: 0.6957
- Held-out test precision: 0.7619
- Held-out test recall: 0.6400

## Base model

- Validation threshold: 0.7168
- Validation AUC: 0.9725
- Validation F1: 0.9200
- Held-out test AUC: 0.8902
- Held-out test F1: 0.7241
- Held-out test precision: 0.6364
- Held-out test recall: 0.8400

## Old fine-tuned small model

- Held-out test AUC: 0.8781
- Held-out test F1: 0.6316
- Held-out test precision: 0.9231
- Held-out test recall: 0.4800
EOF