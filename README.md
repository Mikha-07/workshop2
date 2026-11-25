<div align="center">
  <img src="README-banner.png" alt="LI-Match AI banner" width="100%">
</div><h1 align="center">LI-Match AI</h1><p align="center">
  An AI-powered internship matching platform connecting students, employers, and coordinators.
</p>About the Project
LI-Match AI is a web application project designed to support the internship process. It brings together student and employer information, internship vacancies, applications, and matching-related workflows in one platform.

The current codebase contains a Flask application, PostgreSQL database access, and separate Python modules for different parts of the system.
Main Components
Component	File(s)	Purpose in the current codebase
Flask application	app.py	Creates the Flask app and registers the login, employer, and coordinator blueprints.
Login	login.py	Handles user login and logout, checks account status, and directs supported account roles.
Employer module (Module 2)	MODULE2.py	Employer dashboard, company profile, vacancy creation and management, applicant review, interview scheduling, offers, and employer settings.
Student module (Module 3)	MODULE3.py	Contains student-facing vacancy, application, offer-response, and notification routes. It is not currently registered in app.py.
Coordinator module (Module 4)	MODULE4.py	Contains a coordinator dashboard with summary statistics and application/vacancy analytics.
Database access	db.py	Provides PostgreSQL connection pooling and query helpers.
Shared dropdown options	options.py	Stores shared programme, location, duration, CGPA, industry, skill-category, and matching-priority options.


Current integration note: app.py currently registers login, MODULE2, and MODULE4. MODULE3.py is present in the repository but is not yet registered by the Flask entry point. The login role-to-home mapping currently includes the employer role.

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
- The application expects the PostgreSQL database and its required tables to have been created separately. This repository snapshot does not include a database schema or migration setup.
- Keep database credentials and other secrets out of source control.
Development Notes
- Shared dropdown values and matching-priority weights are maintained in options.py.
- Database operations are centralized in db.py and use a connection pool.
- The employer blueprint is mounted under /employer.
- The coordinator blueprint is mounted under /coordinator.
- The login routes are /login and /logout.
Project Status
This README describes the code structure and integration state found in the repository snapshot. Features and module integration may change as development continues.
<p align="center">
  <strong>LI-Match AI</strong><br>
  <sub>Connecting talent with internship opportunities.</sub>
</p>
