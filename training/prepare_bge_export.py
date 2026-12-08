#!/usr/bin/env python3
"""Export only the BGE skill catalogue and labelled/unlabelled skill pairs.

Uses the repository's read-only PostgreSQL connection helper. Does not query
CV tables, student records, or export CV text.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from prepare_dataset import build_bge_data, connect_read_only, jsonl_write, load_aliases, load_seed_pairs


def fetch_bge_inputs() -> dict:
    conn = connect_read_only()
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '60s'")
            cur.execute("SELECT skill_id, skill_name, category FROM skill ORDER BY skill_id")
            skills = [dict(row) for row in cur.fetchall()]
            cur.execute("""
                SELECT vs.skill_id, s.skill_name, COUNT(*) AS vacancy_count,
                       COUNT(*) FILTER (WHERE vs.is_required) AS required_count
                FROM vacancy_skill vs
                JOIN skill s ON s.skill_id = vs.skill_id
                GROUP BY vs.skill_id, s.skill_name
                ORDER BY vacancy_count DESC, s.skill_name
            """)
            demand = [dict(row) for row in cur.fetchall()]
        conn.rollback()
        return {"skills": skills, "vacancy_skill_demand": demand}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    data = fetch_bge_inputs()
    labelled, unlabelled, missing, demand = build_bge_data(
        data["skills"], data["vacancy_skill_demand"], load_seed_pairs(), load_aliases()
    )
    args.out.mkdir(parents=True, exist_ok=True)
    jsonl_write(args.out / "bge_seed_pairs.jsonl", labelled)
    jsonl_write(args.out / "bge_pairs_needing_review.jsonl", unlabelled)
    jsonl_write(args.out / "vacancy_skill_demand_context.jsonl", demand)
    summary = {
        "catalogue_skills": len(data["skills"]),
        "labelled_seed_pairs": len(labelled),
        "unlabelled_catalogue_pairs": len(unlabelled),
        "missing_seed_skill_names": sorted(set(missing)),
        "cv_tables_queried": False,
        "student_records_queried": False,
        "database_mode": "read_only",
        "label_source": "Code/skillmatch_eval.py:PAIRS",
        "limitations": [
            "Seed labels are single-reviewer judgements and are not independent ground truth.",
            "Unlabelled catalogue pairs remain null; no pseudo-labels are generated.",
            "Vacancy demand is context only and is never used as a similarity label.",
        ],
    }
    (args.out / "bge_export_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    print(f"Files written to: {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
