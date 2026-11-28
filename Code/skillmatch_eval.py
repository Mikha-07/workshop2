"""How accurate is the skill similarity? Measured, not assumed.

The matcher credits a vacancy skill when the student's closest skill reaches
the similarity bar. Whether that is right or wrong is a judgement call, so this
file carries a set of labelled pairs from the real 70-skill catalogue:

    label 1  a student with the second skill can be credited for the first
    label 0  they cannot, even though the two look alike

and counts what each engine does with them:

    precision  of the pairs it counted, how many really are related
    recall     of the related pairs, how many it found
    F1         the balance of the two

Run it after changing an engine, the aliases or a threshold:

    python skillmatch_eval.py                  # both engines, each at its own bar
    python skillmatch_eval.py --engine tfidf
    python skillmatch_eval.py --sweep          # every bar, to choose one
    python skillmatch_eval.py --show           # list the mistakes

The labels are one person's reading of the catalogue, so treat the percentages
as a guide to which engine is better, not as an absolute truth. The bar of each
engine was chosen with --sweep on these same pairs, which flatters the numbers
slightly; with only ~60 pairs there is no honest way to hold a test set back.
"""

import argparse
import os

import skillmatch

# (wanted by the vacancy, held by the student, 1 = should count)
PAIRS = [
    # --- related: different name, same practical skill -------------------
    ("SQL", "MySQL", 1),
    ("SQL", "PostgreSQL", 1),
    ("MySQL", "PostgreSQL", 1),
    ("React", "Vue.js", 1),
    ("Flask", "Django", 1),
    ("Django", "Laravel", 1),
    ("PHP", "Laravel", 1),
    ("JavaScript", "TypeScript", 1),
    ("Node.js", "JavaScript", 1),
    ("Java", "Kotlin", 1),
    ("Object-Oriented Programming", "Java", 1),
    ("Data Structures & Algorithms", "C++", 1),
    ("TensorFlow", "PyTorch", 1),
    ("Deep Learning", "TensorFlow", 1),
    ("Deep Learning", "PyTorch", 1),
    ("Machine Learning", "Deep Learning", 1),
    ("REST API Development", "Node.js", 1),
    ("Data Visualization", "Power BI", 1),
    ("UI/UX Design", "Figma", 1),
    ("Python", "Pandas & NumPy", 1),
    ("Data Analysis", "Pandas & NumPy", 1),
    ("R Programming", "Statistics", 1),
    ("Advanced Excel", "Microsoft Office", 1),
    ("Cybersecurity Fundamentals", "Network Security", 1),
    ("Penetration Testing", "Network Security", 1),
    ("Computer Networking", "Network Configuration", 1),
    ("Server Administration", "Linux & Command Line", 1),
    ("Cloud Computing", "Server Administration", 1),
    ("Generative AI", "Natural Language Processing", 1),
    ("Computer Vision", "Deep Learning", 1),
    ("Mobile App Development", "Kotlin", 1),
    ("Unity Game Development", "C#", 1),
    ("Project Management", "Agile & Scrum", 1),
    ("WordPress", "PHP", 1),
    ("Technical Writing", "Communication", 1),

    # --- unrelated: look alike, but the skill does not transfer ----------
    ("Java", "JavaScript", 0),
    ("PHP", "Python", 0),
    ("Python", "Java", 0),
    ("React", "HTML & CSS", 0),
    ("Kotlin", "HTML & CSS", 0),
    ("SQL", "Python", 0),
    ("TensorFlow", "SQL", 0),
    ("Adobe Photoshop", "MySQL", 0),
    ("Advanced Excel", "React", 0),
    ("Microsoft Office", "Deep Learning", 0),
    ("Advanced Excel", "Figma", 0),
    ("Adobe Photoshop", "Power BI", 0),
    ("Figma", "Computer Networking", 0),
    ("UI/UX Design", "MySQL", 0),
    ("Video Editing", "Machine Learning", 0),
    ("WordPress", "Deep Learning", 0),
    ("Unity Game Development", "Data Analysis", 0),
    ("Git & GitHub", "Power BI", 0),
    ("Git & GitHub", "Linux & Command Line", 0),
    ("Linux & Command Line", "Customer Service", 0),
    ("Customer Service", "Data Analysis", 0),
    ("Communication", "Teamwork", 0),
    ("Software Testing", "Agile & Scrum", 0),
    ("Statistics", "Graphic Design", 0),
    ("Machine Learning", "Statistics", 0),
    ("Digital Marketing", "Network Configuration", 0),
    ("Project Management", "Computer Vision", 0),
    ("Presentation Skills", "TensorFlow", 0),
    ("Business Analysis", "Unity Game Development", 0),
    ("Technical Writing", "Computer Vision", 0),
]

ENGINES = ("tfidf", "embedding")


def ids_by_name():
    """Skill name (case-insensitive) -> skill_id, from the live catalogue."""
    return {skill["name"].casefold(): sid for sid, skill in skillmatch.catalogue().items()}


def scored(engine):
    """[(similarity, wanted, have, label)] for one engine, or None if unavailable."""
    os.environ[skillmatch.BACKEND_ENV] = engine
    skillmatch.clear_cache()
    if skillmatch.backend() != engine:
        return None, skillmatch.engine_note()
    lookup = ids_by_name()
    rows = []
    for wanted, have, label in PAIRS:
        a, b = lookup.get(wanted.casefold()), lookup.get(have.casefold())
        if a is None or b is None:
            raise SystemExit("Skill not in the catalogue: %r" % (wanted if a is None else have))
        rows.append((skillmatch.similarity(a, b), wanted, have, label))
    return rows, None


def rates(rows, bar):
    """Precision, recall, F1 and plain accuracy at one similarity bar."""
    counted = [r for r in rows if r[0] >= bar]
    true_pos = sum(1 for r in counted if r[3] == 1)
    false_pos = sum(1 for r in counted if r[3] == 0)
    missed = sum(1 for r in rows if r[3] == 1 and r[0] < bar)
    correct = true_pos + sum(1 for r in rows if r[3] == 0 and r[0] < bar)
    precision = true_pos / len(counted) if counted else 0.0
    recall = true_pos / (true_pos + missed) if (true_pos + missed) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {"bar": bar, "precision": precision, "recall": recall, "f1": f1,
            "accuracy": correct / len(rows), "counted": len(counted),
            "false_pos": false_pos, "missed": missed, "right": correct}


def sweep(rows):
    """Every bar from 0.20 to 0.95; best F1 first, then best precision."""
    results = [rates(rows, round(0.20 + step / 100, 2)) for step in range(76)]
    results.sort(key=lambda r: (-r["f1"], -r["precision"], -r["bar"]))
    return results


def report(engine, rows, bar):
    """Print one engine's accuracy, and the pairs it got wrong."""
    got = rates(rows, bar)
    related = [r[0] for r in rows if r[3] == 1]
    unrelated = [r[0] for r in rows if r[3] == 0]
    print("%s  (bar %.2f)" % (engine.upper(), bar))
    print("  correct        %2d / %d   %.1f%%" % (got["right"], len(rows), got["accuracy"] * 100))
    print("  precision      %.2f   (counted %d, %d of them unrelated)"
          % (got["precision"], got["counted"], got["false_pos"]))
    print("  recall         %.2f   (%d related pairs, %d found, %d missed)"
          % (got["recall"], len(related), len(related) - got["missed"], got["missed"]))
    print("  F1             %.2f" % got["f1"])
    print("  similarity     related avg %.2f · unrelated avg %.2f · gap %+.2f"
          % (sum(related) / len(related), sum(unrelated) / len(unrelated),
             sum(related) / len(related) - sum(unrelated) / len(unrelated)))
    return got


def mistakes(rows, bar):
    """The pairs behind the numbers, so they can be argued with."""
    print("  counted although unrelated:")
    for near, wanted, have, label in sorted(rows, reverse=True):
        if label == 0 and near >= bar:
            print("    %.2f  %-28s %s" % (near, wanted, have))
    print("  related but below the bar:")
    for near, wanted, have, label in sorted(rows, reverse=True):
        if label == 1 and near < bar:
            print("    %.2f  %-28s %s" % (near, wanted, have))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure skill similarity against labelled pairs.")
    parser.add_argument("--engine", choices=ENGINES, help="only this engine")
    parser.add_argument("--sweep", action="store_true", help="show the best bar, not the current one")
    parser.add_argument("--show", action="store_true", help="list the pairs it got wrong")
    args = parser.parse_args(argv)

    engines = [args.engine] if args.engine else list(ENGINES)
    summary = []

    for engine in engines:
        rows, note = scored(engine)
        if rows is None:
            print("%s  unavailable here (%s)\n" % (engine.upper(), note))
            continue
        bar = max(skillmatch.MIN_SIMILARITY[engine], 0.2)
        if args.sweep:
            best = sweep(rows)[0]
            bar = best["bar"]
            print("%s  best bar by F1: %.2f\n" % (engine.upper(), bar))
        got = report(engine, rows, bar)
        if args.show:
            mistakes(rows, bar)
        summary.append((engine, got))
        print()

    if len(summary) > 1:
        print("side by side (%d labelled pairs)" % len(PAIRS))
        print("  %-10s %6s %9s %7s %6s %6s" % ("engine", "bar", "correct", "prec", "rec", "F1"))
        for engine, got in summary:
            print("  %-10s %6.2f %8.1f%% %7.2f %6.2f %6.2f"
                  % (engine, got["bar"], got["accuracy"] * 100,
                     got["precision"], got["recall"], got["f1"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
