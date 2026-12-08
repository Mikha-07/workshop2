"""Skill similarity for LI-Match AI: TF-IDF or sentence embeddings, compared
with cosine similarity.

This is the AI half of Module 3. The rest of a match (CGPA, programme,
experience, and the employer's weights) stays plain arithmetic in
``MODULE3.compute_match``; this file only answers one question:

    how close is the skill a vacancy asks for to a skill the student has?

Every skill in the ``skill`` catalogue becomes a short document made of its
name, its category and the aliases below (e.g. React also carries "reactjs",
"jsx", "frontend"). In the TF-IDF engine each document is turned into a weight
vector and two skills are compared with cosine similarity, so words that are
common across the whole catalogue (like "development") carry little weight
while words that are rare and shared (like "frontend") carry a lot.

Why the aliases: skill names are only one to three words long, so "React" and
"Vue.js" would share no words at all and score 0 without them. The alias list
is the small domain taxonomy the proposal calls for; the weighting itself is
still learned from the catalogue, by TF-IDF or by the language model.

Two engines can compare the skills, and both are scored in skillmatch_eval.py
against labelled pairs so the choice is measured rather than guessed:

  tfidf      the words of each skill, weighted by how rare they are in the
             catalogue. Standard library only, no download, same answer every
             run - but "Kotlin" and "Java" share no word, so it needs aliases.
  embedding  a sentence-transformer model (BGE-small, about 130 MB) that turns
             each skill into 384 numbers encoding what it means, so a skill can
             be close to another one that is worded differently.

Measured on the 65 labelled pairs in skillmatch_eval.py, counting a pair as
found when it makes the bar:

  engine         bar    precision  recall  F1     related pairs found
  tfidf          0.35   1.00       0.37    0.54   13 of 35
  bge-small      0.72   0.89       0.49    0.63   17 of 35

The model finds the pairs the words-only engine cannot see at all ("Java" and
"Kotlin" share no word, "Laravel" and "Django" only aliases), and the ones it
still misses are the wordy ones ("Object-Oriented Programming" for "Java") that
no short text gives away.

Why 0.72 and not the 0.59 that scores best on the labelled pairs (F1 0.89): on
text this short the model rates every pair of computer-science skills fairly
high, so a low bar credits things no employer would accept - at 0.59 it counted
"Data Structures & Algorithms" as close to "Operating Systems", at 0.68
"Operating Systems" as close to "Time Management". Those pairs are not in the
labelled set, so its precision does not catch them, but they would show on a
real application. 0.72 is the bar where every pair the full 70-skill catalogue
turns up is one a lecturer would sign off; run

    SKILLMATCH_MIN=0.68 python skillmatch_eval.py --show

to see the looser bar if recall matters more than defensibility.

The embedding engine is used when sentence-transformers and PyTorch are
installed and the model is already on this computer; otherwise the app falls
back to TF-IDF and keeps working, so nobody else on the team has to install a
2 GB dependency to run the project.

    python skillmatch.py                     # pairs at or above the threshold
    python skillmatch.py --min 0.5           # only the closest pairs
    python skillmatch.py --skill React       # what counts as close to one skill
    python skillmatch.py --backend tfidf     # force one engine
    python skillmatch_eval.py                # accuracy of both engines
"""

import argparse
import math
import os
import re
from collections import Counter
from functools import lru_cache

from db import query

# -------------------------------------------------------------------
#  THE TWO ENGINES
# -------------------------------------------------------------------
MODEL_NAME = "BAAI/bge-small-en-v1.5"

# Set SKILLMATCH_BACKEND=tfidf to force the simple engine, e.g. on a laptop
# without PyTorch. "auto" (the default) uses the model when it is available.
BACKEND_ENV = "SKILLMATCH_BACKEND"

# A vacancy skill that has no exact match only earns credit from a student
# skill whose similarity reaches this. Below it the skill is reported missing,
# so a weak resemblance never turns into points nobody can defend.
#
# Each engine has its own bar: the embedding model scores every pair higher
# than TF-IDF does (even unrelated skills share some meaning), so its bar sits
# higher. Both numbers come from skillmatch_eval.py.
MIN_SIMILARITY = {"tfidf": 0.35, "embedding": 0.72}

# Optional per-run override, e.g. SKILLMATCH_MIN=0.59 to see the looser matches
# skillmatch_eval.py talks about.
MIN_ENV = "SKILLMATCH_MIN"

# A shared category only nudges two skills together; it must not make every
# member of a category look like every other member.
CATEGORY_WEIGHT = 0.3

# Words that appear in many skill names and say nothing about the skill itself.
STOPWORDS = {
    "and", "or", "of", "the", "with", "in", "for", "plus",
    "development", "skills", "skill", "programming", "fundamentals",
}

# Extra words that mean the same skill, per skill name. Keep them specific:
# a word shared by unrelated skills only blurs the comparison.
ALIASES = {
    # Programming languages
    "Python": "py python3 pandas numpy scripting",
    "Java": "jvm javac java8",
    "JavaScript": "js es6 ecmascript vanilla",
    "TypeScript": "ts typed javascript",
    "C++": "cpp cplusplus",
    "C#": "csharp dotnet visualstudio",
    "PHP": "php8 laravel wordpress",
    "Kotlin": "jvm android",

    # Databases
    "SQL": "structured query language select join query database",
    "PostgreSQL": "postgres psql sql query database",
    "MySQL": "mariadb sql query database",
    "MongoDB": "nosql document database query",
    "Database Design (ERD)": "erd schema normalization modelling database",

    # Web
    "HTML & CSS": "html css markup styling responsive layout",
    "React": "reactjs jsx frontend component single page application html css",
    "Vue.js": "vue vuejs frontend component single page application html css",
    "Node.js": "nodejs express backend server javascript runtime",
    "Flask": "python microframework backend api",
    "Django": "python framework backend api orm",
    "Laravel": "php framework backend api",
    "WordPress": "cms content management website",

    # Software engineering
    "Object-Oriented Programming": "oop class inheritance polymorphism",
    "Git & GitHub": "git github version control branch merge",
    "Agile & Scrum": "agile scrum sprint kanban",
    "Software Testing": "testing qa unit automation selenium junit",
    "REST API Development": "rest restful api http endpoint json web service",
    "Mobile App Development": "android ios flutter native app",
    "Cloud Computing": "aws azure gcp cloud deployment",

    # Computer science
    "Data Structures & Algorithms": "algorithm complexity sorting searching tree graph",
    "Operating Systems": "kernel process memory scheduling",
    "Linux & Command Line": "linux bash shell unix terminal",

    # Data
    "Data Analysis": "analytics eda exploratory dataframe pandas",
    "Data Visualization": "chart dashboard plot tableau matplotlib power bi",
    "Advanced Excel": "spreadsheet pivot",
    "Power BI": "bi dashboard report",
    "Statistics": "statistical probability hypothesis regression",
    "Pandas & NumPy": "pandas numpy dataframe array",
    "R Programming": "rstudio rstats",

    # AI
    "Machine Learning": "ml sklearn scikit model training classification regression deep",
    "Deep Learning": "dl neural network keras tensorflow pytorch machine",
    "Natural Language Processing": "nlp text transformers bert",
    "Computer Vision": "opencv image recognition detection",
    "TensorFlow": "tf keras neural network deep learning framework",
    "PyTorch": "torch neural network deep learning framework",
    "Generative AI": "genai llm large language model prompt",

    # Networking and security
    "Computer Networking": "network tcp ip protocol",
    "Network Configuration": "router switch cisco firewall configuration",
    "Network Security": "infosec firewall vpn intrusion",
    "Cybersecurity Fundamentals": "security cyber threat vulnerability",
    "Penetration Testing": "pentest ethical hacking kali exploit",
    "Server Administration": "server sysadmin deployment",

    # Design
    "UI/UX Design": "ui ux interface usability wireframe prototype",
    "Figma": "prototype wireframe design tool",
    "Graphic Design": "graphics poster branding illustrator",
    "Adobe Photoshop": "photoshop adobe image editing",
    "Video Editing": "video premiere editing",
    "Unity Game Development": "unity game csharp gaming",

    # Soft skills and business
    "Problem Solving": "analytical troubleshooting",
    "Critical Thinking": "analysis reasoning",
    "Presentation Skills": "presenting slides public speaking",
    "Time Management": "deadline prioritisation",
    "Project Management": "project plan gantt",
    "Business Analysis": "requirements business process",
    "Digital Marketing": "seo social media marketing",
    "Customer Service": "support client customer",
    "Technical Writing": "documentation docs writing",
    "Microsoft Office": "word excel powerpoint",
}

# The catalogue, built on first use: skill_id -> {name, category, vector}
_CATALOGUE = None

# The engine, and the model, are chosen once per process.
_BACKEND = None
_MODEL = None
_MODEL_NOTE = None


def model():
    """The loaded sentence-transformer, or None when it cannot be used here.

    Loaded once per process. Any failure - not installed, no PyTorch, model not
    downloaded and no network - just means None, and the app uses TF-IDF.
    """
    global _MODEL, _MODEL_NOTE
    if _MODEL is None:
        try:
            from sentence_transformers import SentenceTransformer
            _MODEL = SentenceTransformer(MODEL_NAME, device="cpu")
        except Exception as exc:  # missing package, missing model, no torch
            _MODEL = False
            _MODEL_NOTE = "%s: %s" % (type(exc).__name__, exc)
    return _MODEL if _MODEL else None


def backend():
    """'embedding' or 'tfidf' - decided once, then reused."""
    global _BACKEND
    if _BACKEND is None:
        wanted = (os.environ.get(BACKEND_ENV) or "auto").strip().lower()
        if wanted in ("tfidf", "words", "off"):
            _BACKEND = "tfidf"
        else:
            _BACKEND = "embedding" if model() is not None else "tfidf"
    return _BACKEND


def engine_note():
    """Why the embedding engine is not in use, or None when it is."""
    return _MODEL_NOTE


def min_similarity():
    """The bar a pair has to clear to count, for the engine in use."""
    override = (os.environ.get(MIN_ENV) or "").strip()
    if override:
        try:
            return float(override)
        except ValueError:
            pass
    return MIN_SIMILARITY.get(backend(), MIN_SIMILARITY["tfidf"])


def tokenize(text):
    """Lower-case words, with the noise words dropped."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) > 1 and w not in STOPWORDS]


def document(row):
    """The words that describe one skill: its name, category and aliases."""
    tokens = tokenize(row["skill_name"])
    tokens += tokenize(ALIASES.get(row["skill_name"], ""))
    # Prefixing keeps a category from being confused with an ordinary word.
    tokens.append("cat:" + (row["category"] or "").lower())
    return tokens


def vectors(docs):
    """TF-IDF vectors for {key: [words]}, each scaled to unit length.

    A word's weight is its frequency in the document (once, sublinearly)
    multiplied by how rare it is across the catalogue, and the resulting vector
    is divided by its length so that cosine similarity compares direction only.
    """
    docs = {key: words for key, words in docs.items() if words}
    if not docs:
        return {}

    seen = Counter()
    for words in docs.values():
        seen.update(set(words))

    total = len(docs)
    idf = {word: math.log((1 + total) / (1 + count)) + 1 for word, count in seen.items()}

    out = {}
    for key, words in docs.items():
        counts = Counter(words)
        vector = {
            word: (1 + math.log(count)) * idf[word] * (CATEGORY_WEIGHT if word.startswith("cat:") else 1.0)
            for word, count in counts.items()
        }
        length = math.sqrt(sum(value * value for value in vector.values()))
        out[key] = {word: value / length for word, value in vector.items()}
    return out


def cosine(a, b):
    """Angle between two unit vectors: 1.0 identical words, 0.0 nothing in common."""
    if not a or not b:
        return 0.0
    smaller, larger = (a, b) if len(a) <= len(b) else (b, a)
    return sum(value * larger.get(word, 0.0) for word, value in smaller.items())


def sentence(row):
    """The canonical catalogue description shared by training and production.

    It uses only the catalogue name and maintained aliases; it never invents
    student evidence or proficiency.
    """
    alias = ALIASES.get(row["skill_name"], "")
    return (row["skill_name"] + ". " + alias).strip()


def context_wrapper(role, row):
    """Wrap a catalogue skill in the directional task context used for BGE.

    Keep these prefixes byte-for-byte aligned with
    training/train_bge_skill_transfer.py. The role is explicit because the
    decision is directional: what a vacancy requires versus what a student has.
    """
    text = sentence(row)
    if role == "vacancy":
        return "Vacancy requires: " + text
    if role == "student":
        return "Student has: " + text
    raise ValueError("role must be 'vacancy' or 'student'")


@lru_cache(maxsize=8192)
def _encoded_context(text):
    """Cache one contextual embedding per role-wrapped text per process."""
    mdl = model()
    if mdl is None:
        return None
    vector = mdl.encode([text], normalize_embeddings=True,
                        show_progress_bar=False)[0]
    return tuple(float(value) for value in vector)


def contextual_similarity(wanted, have):
    """Cosine similarity between vacancy- and student-role context wrappers."""
    left = _encoded_context(context_wrapper("vacancy", wanted))
    right = _encoded_context(context_wrapper("student", have))
    if left is None or right is None:
        return 0.0
    return max(0.0, sum(a * b for a, b in zip(left, right)))


def embedded(rows):
    """One unit-length 384-number vector per skill, from the sentence model."""
    mdl = model()
    texts = [sentence(r) for r in rows]
    matrix = mdl.encode(texts, normalize_embeddings=True, batch_size=32,
                        show_progress_bar=False)
    return {r["skill_id"]: [float(x) for x in vec] for r, vec in zip(rows, matrix)}


def catalogue():
    """Every skill with its name and vector, loaded once per process."""
    global _CATALOGUE
    if _CATALOGUE is None:
        rows = query("SELECT skill_id, skill_name, category FROM skill ORDER BY skill_id")
        if backend() == "embedding":
            built = embedded(rows)
        else:
            built = vectors({r["skill_id"]: document(r) for r in rows})
        _CATALOGUE = {
            r["skill_id"]: {"name": r["skill_name"], "category": r["category"],
                            "vector": built.get(r["skill_id"], {})}
            for r in rows
        }
    return _CATALOGUE


def clear_cache():
    """Forget catalogue and text embeddings after taxonomy/backend changes."""
    global _CATALOGUE, _BACKEND
    _CATALOGUE = None
    _BACKEND = None
    _encoded_context.cache_clear()


def score(a, b):
    """Similarity of two catalogue entries under the engine in use, 0..1.

    TF-IDF vectors are word weights, kept as a dict; embedding vectors are a
    plain list of numbers. Both are unit length, so a dot product is the cosine.
    """
    vector_a, vector_b = a["vector"], b["vector"]
    if isinstance(vector_a, dict):
        return cosine(vector_a, vector_b)
    if not vector_a or not vector_b:
        return 0.0
    return max(0.0, sum(x * y for x, y in zip(vector_a, vector_b)))


def similarity(wanted_id, have_id):
    """Similarity between two skills in the catalogue."""
    cat = catalogue()
    a, b = cat.get(wanted_id), cat.get(have_id)
    if not a or not b:
        return 0.0
    return score(a, b)


def best_match(wanted_id, have, credits=None, minimum=None):
    """The student skill closest to the one the vacancy asks for, or None.

    ``have`` is {skill_id: proficiency level} for the student, ``credits`` maps a
    level to the fraction of the skill's worth an exact match earns. The credit
    of a close skill is that fraction multiplied by the similarity, so a 0.5
    similarity earns half of what knowing the exact skill would earn.
    Returns {skill_id, name, level, similarity, credit} for the best candidate.
    """
    cat = catalogue()
    wanted = cat.get(wanted_id)
    if not wanted:
        return None

    minimum = min_similarity() if minimum is None else minimum
    credits = credits or {}
    best = None
    for have_id, level in (have or {}).items():
        have_skill = cat.get(have_id)
        if not have_skill or have_id == wanted_id:
            continue
        # Production BGE compares the same directional role wrappers used
        # by the fine-tuning pipeline. TF-IDF remains the unchanged fallback.
        near = (contextual_similarity(wanted, have_skill)
                if backend() == "embedding" else score(wanted, have_skill))
        if near < minimum:
            continue
        credit = near * credits.get(level, 1.0)
        if best is None or credit > best["credit"]:
            best = {"skill_id": have_id, "name": have_skill["name"], "level": level,
                    "similarity": round(near, 3), "credit": credit}
    return best


def pairs(minimum=None):
    """Every pair of skills at or above the threshold, closest first."""
    minimum = min_similarity() if minimum is None else minimum
    cat = catalogue()
    ids = sorted(cat)
    found = []
    for i, left in enumerate(ids):
        for right in ids[i + 1:]:
            near = score(cat[left], cat[right])
            if near >= minimum:
                found.append((near, left, right))
    found.sort(reverse=True)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare skills with the chosen similarity engine.")
    parser.add_argument("--backend", choices=("auto", "tfidf", "embedding"),
                        help="which engine to use (default: auto)")
    parser.add_argument("--min", type=float,
                        help="lowest similarity shown (default: the engine's own bar)")
    parser.add_argument("--skill", help="only pairs involving this skill name")
    args = parser.parse_args(argv)

    if args.backend:
        os.environ[BACKEND_ENV] = args.backend
        clear_cache()

    minimum = min_similarity() if args.min is None else args.min
    print("engine: %s%s" % (backend(), " (%s)" % MODEL_NAME if backend() == "embedding" else ""))
    if backend() == "tfidf" and _MODEL_NOTE:
        print("embedding engine unavailable: %s" % _MODEL_NOTE)

    cat = catalogue()
    if args.skill:
        wanted = [sid for sid, s in cat.items() if s["name"].lower() == args.skill.lower()]
        if not wanted:
            print("No skill called %r in the catalogue." % args.skill)
            return 1
        rows = [(similarity(wanted[0], other), cat[other]["name"])
                for other in sorted(cat) if other != wanted[0]]
        rows = [r for r in rows if r[0] >= minimum]
        rows.sort(reverse=True)
        print("%s is close to:" % cat[wanted[0]]["name"])
        for score, name in rows:
            print("  %.3f  %s" % (score, name))
        return 0

    found = pairs(minimum)
    print("%d skill pair(s) at or above %.2f, closest first:\n" % (len(found), minimum))
    for score, left, right in found:
        print("  %.3f  %-28s %s" % (score, cat[left]["name"], cat[right]["name"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
