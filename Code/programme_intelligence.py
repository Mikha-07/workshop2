"""Curriculum-aware programme analysis for LI-Match AI.

The BGE model suggests a computing family from education field/description
text. Suggestions are diagnostic only: they are not used in programme scores
until a labelled local validation set establishes safe thresholds.
"""
import re
from functools import lru_cache

import skillmatch


# Short descriptions focus on curriculum content, not programme-title wording.
# These are candidate profiles for retrieval, not official accreditation rules.
FAMILY_PROFILES = {
    "Software Engineering": (
        "Designing, developing, testing, maintaining and deploying software systems. "
        "Software requirements, architecture, object-oriented design, programming, "
        "software quality assurance, testing, project methods and software lifecycle."
    ),
    "Computer Science": (
        "Foundations of computing and computational problem solving. Algorithms, "
        "data structures, programming languages, theory of computation, operating "
        "systems, computer architecture, discrete mathematics and computational logic."
    ),
    "Information Systems": (
        "Applying information technology to organisational and business needs. "
        "Business process analysis, systems analysis and design, enterprise systems, "
        "information management, databases, IT governance and digital transformation."
    ),
    "Database Management": (
        "Designing and administering data storage systems. Relational database design, "
        "SQL, data modelling, database administration, transactions, data warehousing, "
        "data integrity, backup, recovery and database security."
    ),
    "Artificial Intelligence": (
        "Building intelligent systems that learn, reason or perceive. Machine learning, "
        "deep learning, neural networks, natural language processing, computer vision, "
        "knowledge representation, intelligent agents and AI ethics."
    ),
    "Data Science": (
        "Extracting insight from data using statistics, computing and domain knowledge. "
        "Data preparation, exploratory analysis, probability, statistical modelling, "
        "machine learning, data visualisation, big data and predictive analytics."
    ),
    "Computer Networking": (
        "Designing, configuring and maintaining computer networks and infrastructure. "
        "Network protocols, routing, switching, TCP/IP, wireless networks, network "
        "services, server administration, cloud infrastructure and network operations."
    ),
    "Cyber Security": (
        "Protecting systems, networks, applications and information from threats. "
        "Security principles, cryptography, access control, vulnerability assessment, "
        "incident response, digital forensics, penetration testing and risk management."
    ),
    "Multimedia / Interactive Media": (
        "Creating digital media and interactive experiences. Digital imaging, animation, "
        "video and audio production, interaction design, user experience, game media, "
        "multimedia authoring and visual communication."
    ),
    "Information Technology": (
        "Practical deployment and management of computing technology for users and "
        "organisations. IT infrastructure, systems support, web technologies, networking, "
        "database use, cloud services, IT operations and technology management."
    ),
}


def _clean(value, limit=12000):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def curriculum_text(programme, education):
    """Build evidence from education records; title alone is not curriculum."""
    pieces = []
    for row in education or []:
        if not isinstance(row, dict):
            continue
        field = _clean(row.get("field_of_study"), 500)
        qualification = _clean(row.get("qualification"), 300)
        description = _clean(row.get("description"), 5000)
        # Institution names and dates are deliberately excluded.
        if field:
            pieces.append("Field of study: " + field)
        if qualification:
            pieces.append("Qualification: " + qualification)
        if description:
            pieces.append("Curriculum and course details: " + description)
    return _clean(" ".join(pieces), 16000)


def analyse(programme, education):
    """Return ranked family suggestions; never silently change the match score."""
    evidence = curriculum_text(programme, education)
    return _analyse_evidence(evidence)


@lru_cache(maxsize=512)
def _analyse_evidence(evidence):
    if len(re.sub(r"[^a-z]", "", evidence.lower())) < 80:
        return {
            "status": "insufficient_curriculum",
            "engine": None,
            "evidence_chars": len(evidence),
            "suggestions": [],
            "used_for_score": False,
        }

    try:
        mdl = skillmatch.model()
        if mdl is not None:
            names = list(FAMILY_PROFILES)
            descriptions = [FAMILY_PROFILES[name] for name in names]
            vectors = mdl.encode(
                [evidence] + descriptions,
                normalize_embeddings=True,
                batch_size=16,
                show_progress_bar=False,
            )
            query_vector = vectors[0]
            ranked = []
            for name, vector in zip(names, vectors[1:]):
                similarity = max(0.0, float(sum(
                    float(a) * float(b) for a, b in zip(query_vector, vector)
                )))
                ranked.append({"family": name, "similarity": round(similarity, 4)})
            ranked.sort(key=lambda item: item["similarity"], reverse=True)
            return {
                "status": "suggestions_only",
                "engine": "bge",
                "evidence_chars": len(evidence),
                "suggestions": ranked[:3],
                "used_for_score": False,
            }
    except Exception:
        # A model error must never interrupt vacancy matching.
        pass

    # Deterministic fallback for installations without the BGE model.
    docs = {"curriculum": skillmatch.tokenize(evidence)}
    docs.update({
        name: skillmatch.tokenize(description)
        for name, description in FAMILY_PROFILES.items()
    })
    vectors = skillmatch.vectors(docs)
    ranked = [
        {"family": name, "similarity": round(
            skillmatch.cosine(vectors.get("curriculum"), vectors.get(name)), 4
        )}
        for name in FAMILY_PROFILES
    ]
    ranked.sort(key=lambda item: item["similarity"], reverse=True)
    return {
        "status": "suggestions_only",
        "engine": "tfidf",
        "evidence_chars": len(evidence),
        "suggestions": ranked[:3],
        "used_for_score": False,
    }
