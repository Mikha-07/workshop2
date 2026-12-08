<div align="center">
  <img src="README-banner.png" alt="LI-Match AI banner" width="100%">
</div><h1 align="center">LI-Match AI</h1><p align="center">
  An AI-powered internship matching platform connecting students, employers, and coordinators.
</p>About the Project
LI-Match AI is a web application project designed to support the internship process. It brings together student and employer information, internship vacancies, applications, and matching-related workflows in one platform.

The current codebase contains a Flask application, PostgreSQL database access, and separate Python modules for different parts of the system.
Main components

| Component | Files | Purpose |
|---|---|---|
| Flask application | `app.py` | Creates the app, registers every blueprint and the error pages, and runs the one-per-process schema check. |
| Login and roles | `login.py` | Sign-in, password policy, forced first-login password change, role-to-home routing and committee auto-assignment. |
| CV intelligence | `MODULE1.py` | CV upload and extraction, profile review, per-section saving, skills and profile confirmation. |
| Employer | `MODULE2.py` | Company profile, vacancies, applicants, interviews, offers and settings. |
| Student | `MODULE3.py` | Vacancies, the match view, applications, offer responses and notifications. |
| Administrator | `admin.py` | Accounts and CSV imports, committee allocation, reporting and settings. |
| Committee | `committee.py` | The students assigned to a committee member, their applications and placements. |
| Profiles and analytics | `profiles.py`, `analytics.py` | Shared account settings and the analytics pages. |
| Matching | `matching.py`, `MODULE3.py`, `skillmatch.py` | One score implementation (skills, CGPA, programme, TUAH) with BGE skill similarity and a TF-IDF fallback. |
| Programme logic | `programme_intelligence.py`, `programmematch.py` | Programme families, curriculum evidence and the programme score. |
| TUAH | `tuah.py` | Maps the student-reported TUAH total to its official star band. |
| Match cache | `match_cache.py` | Persistent per-pair cache keyed by an input and formula fingerprint. |
| Database | `db.py`, `schema_check.py` | Pooled access and detection of migrations the database has not had. |

`app.py` registers all eight blueprints: login, CV intelligence, employer, student, administrator, committee, profiles and analytics. MODULE4, the old coordinator prototype with hard-coded sample data, is retired and not imported.

Technology Stack
- Backend: Python and Flask
- Database: PostgreSQL (the project database connection is configured through DATABASE_URL; the current setup is compatible with Neon)
- Database driver: psycopg2
- Templates: HTML with Jinja
- Frontend styling: CSS
- Environment configuration: python-dotenv


Getting Started
1. Prerequisites
- Python 3.10 or later is recommended.
- Access to the project's PostgreSQL database.
- Git (optional, if cloning the repository).
2. Open the project folder
cd Code
3. Create and activate a virtual environment
Windows (PowerShell):
py -m venv .venv
.venv\Scripts\Activate.ps1
macOS / Linux:
python3 -m venv .venv
source .venv/bin/activate
4. Install the dependencies
pip install Flask python-dotenv psycopg2-binary
5. Configure environment variables
Create a file named .env in the project root (Code/.env) and add your own database connection string and a secret key:
DATABASE_URL=your_postgresql_connection_string
SECRET_KEY=replace_with_a_long_random_secret
Do not commit .env or share real database credentials. The repository's .gitignore excludes .env files.
6. Run the Flask application
python app.py
Open the local address printed by Flask in your browser. The application redirects the root page to the login page.
Configuration Notes
- DATABASE_URL is required for database access.
- SECRET_KEY should be set to a private, randomly generated value for any shared or deployed environment.
- The application expects the PostgreSQL database and its required tables to have been created separately. Additive migrations live in `Code/migrations/` and are applied by hand, in filename order; `python schema_check.py` from `Code/` reports which ones a database still needs.
- Keep database credentials and other secrets out of source control.
Development Notes
- Shared dropdown values and matching-priority weights are maintained in options.py.
- Database operations are centralized in db.py and use a connection pool.
- The employer blueprint is mounted under /employer.
- The coordinator blueprint is now the committee blueprint, mounted under `/committee`.
- The login routes are /login and /logout.
Project Status
This README describes the code structure and integration state found in the repository snapshot. Features and module integration may change as development continues.
<p align="center">
  <strong>LI-Match AI</strong><br>
  <sub>Connecting talent with internship opportunities.</sub>
</p>
