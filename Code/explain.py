"""Explainable matching for LI-Match AI.

The score itself is not recomputed here: ``MODULE3.compute_match`` stays the one
implementation of the formula, and this module turns its output into evidence
an employer can check:

    category        Strong / Good / Partial / Low Match, from the total
    skills          one row per vacancy skill: exact, close or not identified,
                    with a quote from the applicant's CV where one exists
    experience      the confirmed entries and how much they overlap the vacancy
    education       the student's programme/CGPA and any CV education lines
    projects        project and achievement lines taken from the CV
    signals         two supporting signals computed from the CV and vacancy:
                    BGE/TF-IDF semantic similarity and keyword coverage
    recommendations required skills not identified, close matches, and prompts
                    for the interview

The two supporting signals are diagnostic only. The weighted total is still the
four parts weighted by the employer's saved match_config, exactly as before;
``signals_note`` says so on the page.
"""

import re

import skillmatch
import MODULE3

# A total is described by the strongest band it reaches.
BANDS = (
    (85, "Strong Match", "strong"),
    (70, "Good Match", "good"),
    (50, "Partial Match", "partial"),
    (0, "Low Match", "low"),
)

# What a confirmed proficiency level means on the page.
LEVEL_STATUS = {
    "adv": ("Strong", "strong"),
    "inter": ("Good", "good"),
    "basic": ("Partial", "partial"),
}

EDUCATION_WORDS = (
    "university", "universiti", "college", "bachelor", "degree", "diploma",
    "foundation", "matriculation", "faculty", "cgpa", "gpa",
)
PROJECT_WORDS = (
    "project", "developed", "built", "designed", "implemented", "created",
    "final year", "fyp", "hackathon", "prototype",
)
ACHIEVEMENT_WORDS = (
    "award", "achievement", "dean", "scholarship", "certification", "certified",
    "winner", "medal", "honour", "honor",
)


def category(total):
    """The band a total falls into, with the CSS class for its colour."""
    if total is None:
        return None
    for floor, label, css in BANDS:
        if float(total) >= floor:
            return {"label": label, "css": css}
    return {"label": BANDS[-1][1], "css": BANDS[-1][2]}


def _terms(names):
    """Skill names plus the aliases the skill engine already uses."""
    out = set()
    for name in names:
        original = (name or "").strip()
        name = original.lower()
        if len(name) >= 3:
            out.add(name)
        aliases = skillmatch.ALIASES.get(original, skillmatch.ALIASES.get(name, ""))
        for word in aliases.split():
            word = word.strip().lower()
            if len(word) >= 3:
                out.add(word)
    return out


def _lines(text):
    return [line.strip() for line in (text or "").splitlines() if len(line.strip()) >= 3]


def _contains_term(line, term):
    """Match a phrase as a whole token sequence, not inside another word."""
    pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
    return re.search(pattern, line, flags=re.IGNORECASE) is not None


def _mentions(line, terms):
    return any(_contains_term(line, term) for term in terms)


def evidence(cv_text, names, experience=(), limit=300):
    """The first CV line naming one of these skills, or None.

    Falls back to a confirmed experience description when the CV has no text,
    and never invents a quote.
    """
    terms = _terms(names)
    if not terms:
        return None
    if cv_text:
        for line in _lines(cv_text):
            if _mentions(line, terms):
                return {"quote": line[:limit], "source": "CV"}
    for entry in experience or ():
        description = entry.get("description") or ""
        for line in _lines(description):
            if _mentions(line, terms):
                return {"quote": line[:limit], "source": "Profile experience"}
    return None



def _cv_chunks(cv_text, limit=100):
    """Short, source-preserving CV passages for skill-level semantic search."""
    chunks = []
    for line in _lines(cv_text):
        pieces = re.split(r"(?<=[.!?;])\s+", line)
        for piece in pieces:
            piece = piece.strip(" •-–—")
            if len(piece) >= 20:
                chunks.append(piece[:500])
            if len(chunks) >= limit:
                return chunks
    return chunks


def cv_skill_evidence_many(skill_names, cv_text, limit=300):
    """Retrieve relevant CV passages for many skills in one model call.

    Similarity finds passages for human review; it never confirms a skill or
    changes the numeric matching score.
    """
    names = list(dict.fromkeys(name for name in skill_names if name))
    chunks = _cv_chunks(cv_text)
    if not names or not chunks:
        return {}

    wanted = [
        (name + ". " + skillmatch.ALIASES.get(name, "")).strip()
        for name in names
    ]
    model = skillmatch.model()
    engine = "BGE"
    matrix = None

    if model is not None:
        try:
            matrix = model.encode(wanted + chunks, normalize_embeddings=True,
                                  batch_size=32, show_progress_bar=False)
        except Exception:
            matrix = None

    if matrix is None:
        engine = "TF-IDF"
        docs = {i: skillmatch.tokenize(text)
                for i, text in enumerate(wanted + chunks)}
        matrix = skillmatch.vectors(docs)

        def similarities_for(index):
            query_vector = matrix.get(index, {})
            return [
                skillmatch.cosine(query_vector, matrix.get(len(names) + j, {}))
                for j in range(len(chunks))
            ]
    else:
        def similarities_for(index):
            query_vector = matrix[index]
            return [
                float(sum(a * b for a, b in zip(query_vector, matrix[len(names) + j])))
                for j in range(len(chunks))
            ]

    results = {}
    threshold = 0.40 if engine == "BGE" else 0.12
    for index, name in enumerate(names):
        scores = similarities_for(index)
        if not scores:
            continue
        best_index = max(range(len(scores)), key=lambda i: scores[i])
        score = max(0.0, min(1.0, scores[best_index]))
        if score < threshold:
            continue
        results[name] = {
            "quote": chunks[best_index][:limit],
            "source": "%s semantic CV passage (%.0f%% relevance; not verified)"
                      % (engine, score * 100),
            "similarity": round(score, 3),
            "engine": engine,
        }
    return results


def cv_skill_evidence(skill_name, cv_text, limit=300):
    """Single-skill convenience wrapper for semantic CV passage retrieval."""
    return cv_skill_evidence_many([skill_name], cv_text, limit).get(skill_name)

def _skills_quote(cv_text, names):
    """A CV line that lists several of the names, for a skills-section quote."""
    terms = _terms(names)
    best = None
    for line in _lines(cv_text):
        hits = sum(1 for term in terms if _contains_term(line, term))
        if hits and (best is None or hits > best[0]):
            best = (hits, line)
    return best[1][:300] if best else None


def _section(cv_text, heading_words):
    """Lines under a CV heading, e.g. PROJECTS or EDUCATION."""
    lines = _lines(cv_text)
    found, collecting = [], False
    for line in lines:
        heading = line.rstrip(":").strip()
        is_heading = (
            len(heading.split()) <= 4
            and heading == heading.upper()
            and any(word in heading.lower() for word in heading_words)
        )
        if is_heading:
            collecting = True
            continue
        if collecting:
            # A new all-caps heading ends the section.
            if len(line.split()) <= 4 and line == line.upper() and line.rstrip(":"):
                collecting = False
                continue
            found.append(line)
    return found


def education(student, vacancy, cv_text, programme_score):
    """Education from the student's record, plus any CV education lines."""
    cgpa = student.get("cgpa")
    minimum = vacancy.get("min_cgpa") or 0.0
    lines = _section(cv_text, ("education", "academic", "qualification"))
    if not lines:
        lines = [line for line in _lines(cv_text) if any(w in line.lower() for w in EDUCATION_WORDS)][:4]
    met = None if programme_score is None else programme_score >= 50
    return {
        "programme": student.get("programme") or "Programme not set",
        "cgpa": "%.2f" % cgpa if cgpa is not None else None,
        "minimum": "%.2f" % minimum,
        "meets_cgpa": cgpa is not None and cgpa >= minimum,
        "programme_met": met,
        "lines": lines[:4],
    }


def projects(cv_text):
    """Project and achievement lines that are actually in the CV."""
    project_lines = _section(cv_text, ("project", "portfolio"))
    if not project_lines:
        project_lines = [
            line for line in _lines(cv_text)
            if any(word in line.lower() for word in PROJECT_WORDS)
        ][:4]

    achievement_lines = _section(cv_text, ("achievement", "award", "certification"))
    if not achievement_lines:
        achievement_lines = [
            line for line in _lines(cv_text)
            if any(word in line.lower() for word in ACHIEVEMENT_WORDS)
        ][:3]

    # Do not repeat an achievement as a project.
    achievements = set(achievement_lines)
    project_lines = [line for line in project_lines if line not in achievements][:4]
    return project_lines, achievement_lines[:3]


def experience_analysis(student, vacancy, experience, cv_text):
    """Confirmed experience, with the vacancy terms each entry mentions."""
    months = MODULE3.experience_months(experience or [])
    wanted = vacancy_terms(vacancy)
    items, relevant = [], False
    for entry in experience or ():
        text = " ".join(filter(None, (
            entry.get("title"), entry.get("organisation"), entry.get("description"),
        )))
        overlap = sorted(set(skillmatch.tokenize(text)) & wanted)[:6]
        if overlap:
            relevant = True
        items.append({
            "title": entry.get("title") or "Experience",
            "organisation": entry.get("organisation") or "",
            "start": entry.get("start_date"),
            "end": entry.get("end_date"),
            "description": entry.get("description") or "",
            "relevant": bool(overlap),
            "terms": overlap,
        })

    if months >= 6:
        months_text = "%d months confirmed (full marks from 6 months)" % months
    elif months:
        months_text = "%d months confirmed" % months
    else:
        months_text = "No confirmed experience on the profile"

    if not experience:
        summary = "No confirmed work experience is recorded on the profile."
    elif relevant:
        summary = "Relevant development experience identified in the confirmed experience entries."
    elif cv_text and any(word in cv_text.lower() for word in ("intern", "project", "developed")):
        summary = "The CV describes development work; the confirmed profile does not name the vacancy's skills."
    else:
        summary = "Experience is recorded, but it does not mention this vacancy's skills or tools."
    return {"months": months, "months_text": months_text, "entries": items,
            "relevant": relevant, "summary": summary}


def vacancy_terms(vacancy):
    """Words that describe what the vacancy asks for."""
    words = set()
    for skill in vacancy.get("skills") or []:
        words.update(skillmatch.tokenize(skill["name"]))
        words.update(skillmatch.tokenize(skillmatch.ALIASES.get(skill["name"], "")))
    words.update(w for w in skillmatch.tokenize(vacancy.get("title") or "") if len(w) >= 4)
    words.update(w for w in skillmatch.tokenize(vacancy.get("description") or "") if len(w) >= 4)
    return words


def semantic_score(vacancy, cv_text):
    """Cosine similarity between the CV and the vacancy, 0-100.

    Uses the same engine skillmatch.py chose: BGE sentence embeddings when the
    model is available, TF-IDF otherwise. Returns None without CV text, so the
    page can say the signal is unavailable instead of showing a zero.
    """
    if not (cv_text or "").strip():
        return None

    wanted = "%s. %s. Skills: %s" % (
        vacancy.get("title") or "",
        vacancy.get("description") or "",
        ", ".join(s["name"] for s in (vacancy.get("skills") or [])),
    )
    model = skillmatch.model()
    if model is not None:
        try:
            vectors = model.encode([cv_text[:6000], wanted[:3000]],
                                   normalize_embeddings=True, show_progress_bar=False)
            similarity = float(sum(a * b for a, b in zip(vectors[0], vectors[1])))
            return {"score": max(0, min(100, round(similarity * 100))),
                    "engine": "BGE sentence embeddings (cosine)"}
        except Exception:
            pass

    docs = {0: skillmatch.tokenize(cv_text), 1: skillmatch.tokenize(wanted)}
    vectors = skillmatch.vectors(docs)
    similarity = skillmatch.cosine(vectors.get(0, {}), vectors.get(1, {}))
    return {"score": max(0, min(100, round(similarity * 100))),
            "engine": "TF-IDF (cosine)"}


def keyword_terms(vacancy):
    """The vacancy's skill vocabulary, used by the keyword signal."""
    words = set()
    for skill in vacancy.get("skills") or []:
        words.update(skillmatch.tokenize(skill["name"]))
        words.update(skillmatch.tokenize(skillmatch.ALIASES.get(skill["name"], "")))
    words.update(w for w in skillmatch.tokenize(vacancy.get("title") or "") if len(w) >= 3)
    return words


def keyword_score(vacancy, cv_text):
    """How much of the vacancy's skill vocabulary appears in the CV, 0-100."""
    terms = keyword_terms(vacancy)
    if not terms:
        return None
    if not (cv_text or "").strip():
        return {"score": None, "found": [], "total": len(terms)}
    present = set(skillmatch.tokenize(cv_text))
    found = sorted(terms & present)
    return {
        "score": round(len(found) * 100 / len(terms)),
        "found": found[:12],
        "total": len(terms),
    }


def skill_rows(student, vacancy, match, cv_text, experience):
    """One evidence-backed row per vacancy skill; CV evidence never confirms it."""
    close = {n["wanted"]: n for n in (match.get("similar_skills") or [])}
    skills = vacancy.get("skills") or []
    exact_quotes = {
        skill["name"]: evidence(cv_text, [skill["name"]], experience)
        for skill in skills
    }
    semantic = cv_skill_evidence_many(
        [skill["name"] for skill in skills
         if not exact_quotes[skill["name"]]],
        cv_text,
    )
    rows = []
    for skill in skills:
        name = skill["name"]
        level = (student.get("skills") or {}).get(skill["skill_id"])
        quote = exact_quotes[name] or semantic.get(name)

        if level:
            label, css = LEVEL_STATUS.get(level, ("Partial", "partial"))
            rows.append({
                "name": name, "required": skill["required"],
                "status": label, "css": css, "found": True,
                "method": "Confirmed profile skill: %s" % MODULE3.PROF_LABEL.get(level, level),
                "evidence": quote,
            })
        elif name in close:
            near = close[name]
            rows.append({
                "name": name, "required": skill["required"],
                "status": "Partial", "css": "partial", "found": False,
                "method": "Close to %s (%d%% similar, counted in proportion)"
                          % (near["have"], round(near["similarity"] * 100)),
                "evidence": quote or evidence(cv_text, [near["have"]], experience),
            })
        else:
            method = "Not identified on the confirmed profile"
            if quote and quote.get("engine"):
                method = ("Potential CV evidence found by %s; this is not a "
                          "confirmed student skill." % quote["engine"])
            rows.append({
                "name": name, "required": skill["required"],
                "status": "Not found", "css": "missing", "found": False,
                "method": method,
                "evidence": quote,
            })
    return rows

def recommendations(vacancy, match, rows):
    """What the applicant is missing, and what to explore in an interview."""
    required = [row["name"] for row in rows if row["required"] and row["css"] == "missing"]
    nice = [row["name"] for row in rows if not row["required"] and row["css"] == "missing"]
    close = [
        {"name": row["name"], "how": row["method"]}
        for row in rows if row["css"] == "partial"
    ]
    prompts = []
    for name in required[:4]:
        prompts.append('Ask about "%s": it is a must-have that the CV does not mention.' % name)
    for item in close[:3]:
        prompts.append('Confirm "%s" in the interview; it is only a partial match.' % item["name"])
    if not required and not nice:
        prompts.append("Every listed skill was identified; focus the interview on depth and projects.")
    return {"required_missing": required, "nice_missing": nice,
            "close": close, "prompts": prompts}


def build(student, vacancy, match, parts, total, cv_text=None, experience=()):
    """Everything the employer page needs to explain one application."""
    rows = skill_rows(student, vacancy, match, cv_text, experience) if student and vacancy else []
    matched = [row for row in rows if row["found"]]
    partials = [row for row in rows if row["css"] == "partial"]
    missing_required = [row["name"] for row in rows if row["required"] and row["css"] == "missing"]

    programme_part = next((p for p in parts if p["key"] == "programme_score"), None)
    project_lines, achievement_lines = projects(cv_text)

    return {
        "category": category(total),
        "total": total,
        "skills": rows,
        "counts": {
            "matched": len(matched),
            "partial": len(partials),
            "missing": len([row for row in rows if row["css"] == "missing"]),
            "missing_required": len(missing_required),
            "listed": len(rows),
        },
        "skills_quote": _skills_quote(cv_text, [row["name"] for row in rows]),
        "experience": experience_analysis(student, vacancy, experience, cv_text),
        "education": education(student, vacancy, cv_text,
                               (programme_part or {}).get("score")),
        "projects": project_lines,
        "achievements": achievement_lines,
        "semantic": semantic_score(vacancy, cv_text),
        "keyword": keyword_score(vacancy, cv_text),
        "recommendations": recommendations(vacancy, match, rows),
        "cv_available": bool((cv_text or "").strip()),
        "signals_note": (
            "BGE (or TF-IDF when BGE is unavailable) retrieves relevant CV passages "
            "for each required skill. A passage is supporting context, not proof of "
            "competence, and never creates a confirmed profile skill. Semantic and "
            "keyword signals are diagnostic only; the weighted total still uses "
            "the four existing parts and the weights saved on this vacancy."
        ),
    }
