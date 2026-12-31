"""Directional skill similarity for LI-Match AI.

This module compares a vacancy-required skill with a student-held skill.
When BGE is available, production uses role-specific text:

    Vacancy requires: <catalogue skill name and aliases>
    Student has: <catalogue skill name and aliases>

The role wrappers are deliberately directional and match the text format in
training/train_bge_skill_transfer.py. Similarity is only a measure of semantic
relatedness; the existing threshold decides whether a related skill can earn
partial matching credit. TF-IDF remains the lightweight fallback when the
embedding backend is unavailable.

The current embedding threshold (0.72) was calibrated on the previous,
unwrapped representation. It is retained only as a conservative transitional
setting; it is NOT validated for the directional context wrappers. Recalibrate
it using the new human-reviewed validation split before production rollout.
Do not tune against the held-out test split. No fine-tuned model is loaded by
this module unless the model configuration is explicitly changed.

Catalogue names and maintained aliases are the only text used here. The
matcher does not invent CV evidence, proficiency, or student-held skills.

    python skillmatch.py
    python skillmatch.py --min 0.5
    python skillmatch.py --skill React
    python skillmatch.py --backend tfidf
    python skillmatch_eval.py
"""

import argparse
import logging
import math
import os
import re
from collections import Counter
from functools import lru_cache

from dotenv import load_dotenv

# Load the application's .env before any skillmatch setting is read, so the
# model choice is available no matter which directory the app is started from.
load_dotenv(
    dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
)

from db import query

# -------------------------------------------------------------------
#  THE TWO ENGINES
# -------------------------------------------------------------------
# Which sentence model to load. Unset (or empty) keeps the base BGE model with
# its 0.72 threshold. Any other value (for example models/bge_limatch_small_new)
# selects the fine-tuned model with its 0.742 threshold. A relative path is
# resolved against the Code folder, so the app works from any start directory.
MODEL_ENV = "SKILLMATCH_MODEL"
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
FINETUNED_EMBEDDING_THRESHOLD = 0.742
DEFAULT_EMBEDDING_THRESHOLD = 0.72

MODEL_NAME = (os.environ.get(MODEL_ENV) or "").strip() or DEFAULT_MODEL

# Set SKILLMATCH_BACKEND=tfidf to force the simple engine, e.g. on a laptop
# without PyTorch. "auto" (the default) uses the model when it is available.
BACKEND_ENV = "SKILLMATCH_BACKEND"

# A vacancy skill that has no exact match only earns credit from a student
# skill whose similarity reaches this. Below it the skill is reported missing,
# so a weak resemblance never turns into points nobody can defend.
#
# The embedding bar depends on the chosen model: the base model keeps 0.72,
# the fine-tuned model uses 0.742. SKILLMATCH_MIN still overrides both.
if MODEL_NAME == DEFAULT_MODEL:
    _EMBEDDING_THRESHOLD = DEFAULT_EMBEDDING_THRESHOLD
else:
    _EMBEDDING_THRESHOLD = FINETUNED_EMBEDDING_THRESHOLD
MIN_SIMILARITY = {"tfidf": 0.35, "embedding": _EMBEDDING_THRESHOLD}

# Optional per-run override. Do not use the held-out test split to tune it.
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
    "Python": "py python3 scripting",
    "Java": "javac java8",
    "JavaScript": "js es6 ecmascript",
    "TypeScript": "ts typed",
    "C++": "cpp cplusplus",
    "C#": "csharp visualstudio",
    "PHP": "php8",
    "Kotlin": "android",

    # Databases
    "SQL": "structured query language select join query database",
    "PostgreSQL": "postgres psql",
    "MySQL": "mariadb",
    "MongoDB": "nosql document database",
    "Database Design (ERD)": "erd schema normalization modelling database",

    # Web
    "HTML & CSS": "html css markup styling responsive layout",
    "React": "reactjs jsx component single page application",
    "Vue.js": "vue vuejs component single page application",
    "Node.js": "nodejs express backend server runtime",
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
    "Data Analysis": "analytics eda exploratory dataframe",
    "Data Visualization": "chart dashboard plot tableau matplotlib power bi",
    "Advanced Excel": "spreadsheet pivot",
    "Power BI": "bi dashboard report",
    "Statistics": "statistical probability hypothesis regression",
    "Pandas & NumPy": "pandas numpy dataframe array",
    "R Programming": "rstudio rstats",

    # AI
    "Machine Learning": "ml sklearn scikit model training classification regression",
    "Deep Learning": "dl neural network keras tensorflow pytorch",
    "Natural Language Processing": "nlp text transformers bert",
    "Computer Vision": "opencv image recognition detection",
    "TensorFlow": "tf keras neural network deep learning",
    "PyTorch": "torch neural network deep learning",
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
    "AI Model Optimization": "model tuning optimization training inference",
    "ARIMA": "time series forecasting arima statistical",
    "ASP.NET Core": "aspnet dotnet csharp web api backend",
    "AWS CloudFormation": "aws infrastructure as code template",
    "AWS Lambda": "aws serverless function compute",
    "Adaptability": "flexible learning growth mindset",
    "Agile Software Development": "agile scrum sprint iterative",
    "Amazon S3": "aws object storage bucket",
    "Amazon Web Services (AWS)": "aws cloud platform",
    "Android Development": "android kotlin java mobile app",
    "Android Studio": "android ide development",
    "Angular": "angular typescript frontend spa",
    "Anomaly Detection": "outlier detection anomaly ml",
    "Ansible": "automation configuration management playbook",
    "Apache Airflow": "airflow workflow orchestration etl",
    "Apache Spark": "spark big data distributed processing",
    "App Store Connect": "ios app store release apple",
    "Application Security": "appsec secure coding vulnerability",
    "Artificial Intelligence": "ai machine learning intelligent systems",
    "Audio Signal Processing": "audio dsp signal analysis",
    "Automated Testing": "test automation ci qa",
    "Autopsy": "digital forensics autopsy investigation",
    "Azure Functions": "azure serverless function compute",
    "Big Data Processing": "big data hadoop spark processing",
    "Burp Suite": "web security testing burp proxy",
    "Business Intelligence": "bi analytics dashboard reporting",
    "CI/CD Pipelines": "continuous integration deployment devops",
    "CSS": "cascading style sheets styling",
    "CSS Flexbox & Grid": "css layout flexbox grid responsive",
    "Cassandra": "nosql distributed database",
    "Cisco IOS": "cisco router switch networking",
    "Clean Code Practices": "clean code refactoring readability",
    "Cloud Monitoring & Observability": "monitoring logging metrics tracing",
    "Cloud Object Storage": "object storage bucket cloud",
    "Cloudflare": "cdn dns security cloudflare",
    "Clustering": "clustering unsupervised ml",
    "Code Refactoring": "refactor clean code improvement",
    "Code Review": "review pull request quality",
    "Communication": "communication teamwork presentation",
    "Configuration Management": "config management ansible puppet",
    "Container Orchestration": "kubernetes docker orchestration",
    "Containerization": "docker container image",
    "Content Delivery Networks (CDN)": "cdn caching edge delivery",
    "Cross-Platform Mobile Development": "cross platform mobile flutter react native",
    "Cross-Validation": "cross validation model evaluation",
    "Cryptography": "crypto encryption hashing security",
    "DNS & DHCP Administration": "dns dhcp network admin",
    "Dart": "dart flutter language",
    "Data Cleaning": "data cleaning preprocessing",
    "Data Warehousing": "data warehouse etl analytics",
    "Database Administration (DBA)": "dba database admin backup",
    "Database Backup & Recovery": "backup recovery database",
    "Database Indexing": "index query performance database",
    "Database Normalization": "normalization relational schema",
    "Design Patterns": "design pattern software architecture",
    "Digital Forensics": "forensics investigation cyber",
    "Docker": "docker containerization image",
    "DynamoDB": "aws nosql database",
    "ETL Pipelines": "etl extract transform load",
    "Elasticsearch": "search engine elastic query",
    "Ethical Hacking": "hacking penetration testing",
    "Explainable AI (XAI)": "explainable ai interpretability",
    "Exploratory Data Analysis (EDA)": "eda data exploration visualization",
    "Express.js": "express nodejs backend api",
    "FastAPI": "fastapi python api backend",
    "Fastify": "fastify nodejs backend api",
    "Feature Engineering": "feature engineering ml data",
    "Firebase Cloud Messaging": "fcm push notification firebase",
    "Firewall Configuration": "firewall network security config",
    "Flutter": "flutter dart mobile ui",
    "GitHub": "git version control repository",
    "GitHub Actions": "github actions ci cd workflow",
    "Google BigQuery": "bigquery sql analytics warehouse",
    "Google Cloud Platform (GCP)": "gcp cloud platform google",
    "Google Play Console": "android play store release",
    "GraphQL API Development": "graphql api query schema",
    "HAProxy": "load balancer haproxy",
    "HTML": "html markup web",
    "Helm": "kubernetes helm charts deployment",
    "Hyperparameter Tuning": "hyperparameter tuning model optimization",
    "IP Address Management (IPAM)": "ipam ip address management",
    "IPsec & WireGuard": "vpn ipsec wireguard tunnel",
    "IPv4/IPv6 Networking": "ip networking ipv4 ipv6",
    "Identity and Access Management (IAM)": "iam access control identity",
    "Image Processing": "image processing computer vision",
    "In-Memory Caching": "cache redis memcached performance",
    "Incident Response": "incident response security",
    "Infrastructure as Code (IaC)": "iac terraform cloudformation",
    "Intrusion Detection Systems (IDS/IPS)": "ids ips intrusion detection",
    "Isolation Forest": "isolation forest anomaly detection",
    "Jenkins": "jenkins ci cd automation",
    "Jetpack Compose": "jetpack compose android ui",
    "K-Means": "kmeans clustering",
    "Kali Linux": "kali linux penetration testing",
    "Kanban": "kanban agile board",
    "Keras": "keras deep learning neural network",
    "Kubernetes": "kubernetes container orchestration",
    "Kubernetes Management": "kubernetes cluster management",
    "LIME": "lime explainable ai",
    "Large Language Models (LLMs)": "llm large language model",
    "LightGBM": "lightgbm gradient boosting",
    "Linux Networking": "linux network admin",
    "Load Balancing": "load balancer traffic",
    "Looker Studio": "looker dashboard reporting",
    "MLOps": "mlops machine learning ops",
    "MLflow": "mlflow experiment tracking",
    "Matplotlib": "matplotlib plotting python",
    "Metasploit": "metasploit exploitation framework",
    "Microservices Architecture": "microservices architecture api",
    "Microsoft Azure": "azure cloud platform",
    "Microsoft SQL Server": "mssql sql server database",
    "Microsoft Sentinel": "sentinel siem security",
    "Mobile App Deployment": "mobile deployment release store",
    "Mobile Local Storage": "mobile storage sqlite",
    "Mobile Push Notifications": "push notification mobile",
    "Mobile State Management": "state management mobile",
    "Mobile UI Design": "mobile ui design",
    "Model Evaluation": "model evaluation metrics",
    "NGINX": "nginx web server proxy",
    "NLP": "nlp natural language processing",
    "Nessus": "nessus vulnerability scanner",
    "Network Automation": "network automation scripting",
    "Network Cabling & Hardware": "network cabling hardware",
    "Network Monitoring": "network monitoring snmp",
    "Network Troubleshooting": "network troubleshooting",
    "Next.js": "nextjs react frontend",
    "NoSQL Databases": "nosql database document",
    "Nuxt.js": "nuxt vue frontend",
    "OAuth 2.0 & OpenID Connect": "oauth openid authentication",
    "ONNX Runtime": "onnx model inference runtime",
    "ORM Frameworks": "orm database mapping",
    "OSPF & BGP": "routing ospf bgp",
    "OWASP Top 10": "owasp security vulnerabilities",
    "Object Detection (YOLO)": "yolo object detection vision",
    "OpenAI Gym / Gymnasium": "gym reinforcement learning",
    "OpenCV": "opencv computer vision",
    "OpenFlow": "openflow sdn networking",
    "OpenVAS": "openvas vulnerability scanner",
    "Optuna": "optuna hyperparameter optimization",
    "PKI & TLS/SSL": "pki tls ssl certificates",
    "Packet Analysis": "packet analysis network",
    "Pandas": "pandas dataframe python",
    "Plotly": "plotly visualization chart",
    "Prisma": "prisma orm database",
    "Prometheus & Grafana": "prometheus grafana monitoring",
    "Prompt Engineering": "prompt engineering llm",
    "Prophet": "prophet time series forecasting",
    "Pull Request Workflows": "pull request git workflow",
    "PySpark": "pyspark spark python",
    "React Native": "react native mobile app",
    "Redis": "redis cache in-memory",
    "Redux": "redux state management",
    "Reinforcement Learning": "reinforcement learning rl agent",
    "Responsive Web Design": "responsive web design css",
    "Retrieval-Augmented Generation (RAG)": "rag retrieval augmented generation",
    "Routing & Switching": "routing switching network",
    "Ruby on Rails": "rails ruby web framework",
    "SHAP": "shap explainability ml",
    "SNMP & Nagios": "snmp nagios monitoring",
    "SPSS": "spss statistics analysis",
    "SQL Query Optimization": "sql query optimization performance",
    "SQLAlchemy": "sqlalchemy orm python",
    "SQLite": "sqlite lightweight database",
    "Sass (SCSS)": "sass scss css styling",
    "SciPy": "scipy scientific python",
    "Scikit-learn": "scikit learn sklearn ml",
    "Scikit-learn Pipelines": "sklearn pipeline ml",
    "Scrum": "scrum agile sprint",
    "Seaborn": "seaborn visualization python",
    "Search Engine Databases": "search engine database",
    "Security Information and Event Management (SIEM)": "siem security monitoring",
    "Semantic HTML": "semantic html accessibility",
    "Semantic Search": "semantic search embedding",
    "Sentence Embeddings (BGE/SBERT)": "sentence embedding bge sbert",
    "Serverless Computing": "serverless cloud functions",
    "Snowflake": "snowflake data warehouse",
    "Software Architecture": "software architecture design",
    "Software Debugging": "debugging troubleshooting",
    "Software-Defined Networking (SDN)": "sdn network software defined",
    "Speech Recognition": "speech recognition audio",
    "Splunk": "splunk log analysis",
    "Spreadsheet Modeling": "spreadsheet excel modeling",
    "Spring Boot": "spring boot java backend",
    "Statistical Analysis": "statistical analysis data",
    "Structured Cabling (Cat6/Fiber)": "cabling network infrastructure",
    "Subnetting & IP Addressing": "subnetting ip addressing",
    "Supervised Learning": "supervised learning ml",
    "Svelte": "svelte frontend framework",
    "Swift": "swift ios language",
    "SwiftUI": "swiftui ios ui",
    "TCP/IP Networking": "tcp ip networking",
    "Tableau": "tableau dashboard visualization",
    "Tailwind CSS": "tailwind css utility",
    "Terraform": "terraform infrastructure as code",
    "Test-Driven Development (TDD)": "tdd testing development",
    "Text Mining": "text mining nlp",
    "Threat Hunting": "threat hunting security",
    "Time Series Forecasting": "time series forecasting",
    "Transformers (Hugging Face)": "transformers huggingface nlp",
    "Unit Testing": "unit testing qa",
    "VLAN Configuration": "vlan network config",
    "Vector Databases": "vector database embedding",
    "Version Control (Git)": "git version control",
    "Virtual Private Networks (VPN)": "vpn tunnel security",
    "Vulnerability Assessment": "vulnerability assessment security",
    "Web Accessibility (WCAG)": "accessibility wcag web",
    "Weights & Biases": "wandb experiment tracking",
    "Wi-Fi (802.11) Configuration": "wifi wireless config",
    "Wireless Networking": "wireless networking wifi",
    "Wireshark": "wireshark packet analysis",
    "XGBoost": "xgboost gradient boosting",
    "Xcode": "xcode ios development",
    "iOS Development": "ios swift mobile app",
    "iptables / nftables": "iptables firewall linux",
}

# The catalogue, built on first use: skill_id -> {name, category, vector}
_CATALOGUE = None

# The engine, and the model, are chosen once per process.
_BACKEND = None
_MODEL = None
_MODEL_NOTE = None


def _resolve_model_name(name):
    """Turn a relative model path into an absolute one rooted at Code/.

    Hub model ids such as BAAI/bge-small-en-v1.5 are returned unchanged.
    """
    if os.path.isabs(name):
        return name
    candidate = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    )
    if os.path.exists(candidate):
        return candidate
    if os.path.exists(name):
        return os.path.abspath(name)
    return name


def model():
    """The loaded sentence-transformer, or None when it cannot be used here.

    Loaded once per process. Any failure - not installed, no PyTorch, model not
    downloaded and no network - just means None, and the app uses TF-IDF.
    """
    global _MODEL, _MODEL_NOTE
    if _MODEL is None:
        try:
            from sentence_transformers import SentenceTransformer
            _MODEL = SentenceTransformer(
                _resolve_model_name(MODEL_NAME), device="cpu"
            )
        except Exception as exc:  # missing package, missing model, no torch
            _MODEL = False
            _MODEL_NOTE = "%s: %s" % (type(exc).__name__, exc)
            logging.getLogger("limatch.skillmatch").warning(
                "Could not load skill model %r: %s", MODEL_NAME, exc
            )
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
    # Both shapes arrive here: raw database rows (skill_name) and entries
    # from catalogue() (name), which the embedding path passes through.
    name = row.get("skill_name") or row.get("name") or ""
    alias = ALIASES.get(name, "")
    return (name + ". " + alias).strip()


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
    """Forget catalogue, engine and text embeddings after taxonomy/backend changes."""
    global _CATALOGUE, _BACKEND, _MODEL, _MODEL_NOTE
    _CATALOGUE = None
    _BACKEND = None
    _MODEL = None
    _MODEL_NOTE = None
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
