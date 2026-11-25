
from flask import Flask, render_template_string, request, redirect, url_for, Response
import csv
import io

app = Flask(__name__)

# ==========================================
# LI-MATCH AI - PREMIUM COORDINATOR PORTAL
# OFFICIAL TEAM COLOUR SCHEME
# ==========================================

CHARCOAL = "#17191D"
GOLD = "#CE9C4F"
WARM_WHITE = "#F7F6F3"
WHITE = "#FFFFFF"


# ==========================================
# SAMPLE DATA
# ==========================================

students = [
    {"id": "S001", "name": "Amir Hakim", "course": "Computer Science",
     "company": "Tech Solutions", "position": "Software Developer",
     "status": "Confirmed", "supervisor": "Mr Ahmad"},

    {"id": "S002", "name": "Nur Aisyah", "course": "Information Technology",
     "company": "Digital Systems", "position": "IT Support",
     "status": "Pending", "supervisor": "Unassigned"},

    {"id": "S003", "name": "Daniel Tan", "course": "Computer Science",
     "company": "ABC Technologies", "position": "Data Analyst",
     "status": "Confirmed", "supervisor": "Ms Sarah"},

    {"id": "S004", "name": "Priya Kumar", "course": "Artificial Intelligence",
     "company": "Tech Solutions", "position": "AI Intern",
     "status": "Pending", "supervisor": "Unassigned"},

    {"id": "S005", "name": "Jason Lee", "course": "Information Technology",
     "company": "Smart Digital", "position": "Network Intern",
     "status": "Confirmed", "supervisor": "Mr Ahmad"},

    {"id": "S006", "name": "Siti Aminah", "course": "Computer Science",
     "company": "Smart Digital", "position": "Web Developer",
     "status": "Pending", "supervisor": "Unassigned"}
]

companies = [
    "Tech Solutions",
    "Digital Systems",
    "ABC Technologies",
    "Smart Digital"
]

supervisors = [
    {"name": "Mr Ahmad", "department": "Computer Science"},
    {"name": "Ms Sarah", "department": "Information Technology"},
    {"name": "Dr Kumar", "department": "Artificial Intelligence"}
]


# ==========================================
# MAIN HTML AND CSS TEMPLATE
# ==========================================

BASE_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">

    <title>LI-Match AI | {{ title }}</title>

    <style>
        :root {
            --charcoal: #17191D;
            --gold: #CE9C4F;
            --warm-white: #F7F6F3;
            --white: #FFFFFF;
            --muted: #777777;
            --border: #EAE7E0;
        }

        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: 'Segoe UI', Arial, sans-serif;
            background: var(--warm-white);
            color: var(--charcoal);
        }

        /* SIDEBAR */

        .sidebar {
            width: 260px;
            height: 100vh;
            position: fixed;
            top: 0;
            left: 0;
            background: var(--charcoal);
            color: var(--white);
            padding: 32px 22px;
            border-right: 2px solid var(--gold);
            overflow-y: auto;
        }

        .brand {
            font-size: 26px;
            font-weight: 750;
            letter-spacing: -0.5px;
            margin-bottom: 8px;
        }

        .brand span {
            color: var(--gold);
        }

        .subtitle {
            color: #AAAAAA;
            font-size: 11px;
            letter-spacing: 1.5px;
            text-transform: uppercase;
            margin-bottom: 45px;
        }

        .nav-title {
            color: #888888;
            font-size: 10px;
            font-weight: bold;
            letter-spacing: 2px;
            margin: 25px 12px 14px;
        }

        .sidebar a {
            display: block;
            padding: 14px;
            margin-bottom: 8px;
            color: #DDDDDD;
            text-decoration: none;
            border-radius: 6px;
            border-left: 3px solid transparent;
            font-size: 13px;
            transition: 0.2s;
        }

        .sidebar a:hover,
        .sidebar a.active {
            background: rgba(206,156,79,0.15);
            color: var(--gold);
            border-left: 3px solid var(--gold);
        }

        /* MAIN CONTENT */

        .main {
            margin-left: 260px;
            padding: 38px 42px;
            min-height: 100vh;
        }

        .topbar {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 30px;
            gap: 15px;
        }

        .topbar h1 {
            font-size: 28px;
            font-weight: 700;
        }

        .topbar p {
            color: var(--muted);
            font-size: 13px;
            margin-top: 8px;
        }

        .role {
            background: var(--charcoal);
            color: var(--gold);
            padding: 12px 20px;
            border-radius: 5px;
            font-size: 11px;
            font-weight: bold;
            letter-spacing: 1px;
        }

        .notice {
            background: #F2E8D8;
            color: #66502E;
            border-left: 4px solid var(--gold);
            padding: 13px 17px;
            border-radius: 5px;
            margin-bottom: 25px;
            font-size: 12px;
        }

        /* KPI CARDS */

        .cards {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 20px;
            margin-bottom: 25px;
        }

        .card {
            background: var(--white);
            padding: 25px;
            border: 1px solid var(--border);
            border-top: 4px solid var(--gold);
            border-radius: 9px;
            box-shadow: 0 4px 15px rgba(0,0,0,0.035);
            transition: 0.25s;
        }

        .card:hover {
            transform: translateY(-4px);
            box-shadow: 0 8px 20px rgba(0,0,0,0.07);
        }

        .card-label {
            color: var(--muted);
            font-size: 13px;
        }

        .card-value {
            font-size: 34px;
            font-weight: 750;
            margin-top: 15px;
            color: var(--charcoal);
        }

        .card-note {
            color: #999999;
            font-size: 11px;
            margin-top: 7px;
        }

        /* PANELS */

        .panel {
            background: var(--white);
            padding: 25px;
            border: 1px solid var(--border);
            border-radius: 9px;
            margin-bottom: 23px;
            box-shadow: 0 4px 15px rgba(0,0,0,0.035);
        }

        .panel h2 {
            font-size: 17px;
            margin-bottom: 20px;
        }

        .panel-description {
            font-size: 12px;
            color: var(--muted);
            margin-top: -12px;
            margin-bottom: 20px;
        }

        /* ANALYTICS */

        .analytics {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
        }

        .bar-row {
            margin-bottom: 22px;
        }

        .bar-info {
            display: flex;
            justify-content: space-between;
            font-size: 13px;
            margin-bottom: 9px;
        }

        .bar-bg {
            height: 9px;
            background: #ECE9E2;
            border-radius: 10px;
            overflow: hidden;
        }

        .bar-fill {
            height: 100%;
            background: var(--gold);
            border-radius: 10px;
        }

        /* TABLE */

        .table-wrap {
            width: 100%;
            overflow-x: auto;
        }

        table {
            width: 100%;
            border-collapse: collapse;
            min-width: 600px;
        }

        th, td {
            text-align: left;
            padding: 15px 12px;
            border-bottom: 1px solid var(--border);
            font-size: 12px;
        }

        th {
            background: var(--warm-white);
            color: var(--charcoal);
            font-weight: 700;
        }

        tbody tr:hover {
            background: #FAF8F3;
        }

        /* STATUS */

        .status {
            display: inline-block;
            padding: 6px 12px;
            border-radius: 20px;
            font-size: 11px;
            font-weight: 600;
        }

        .confirmed {
            background: #E5EFE6;
            color: #315B38;
        }

        .pending {
            background: #F5EAD5;
            color: #805A21;
        }

        /* BUTTONS */

        .btn {
            display: inline-block;
            background: var(--gold);
            color: var(--charcoal);
            border: none;
            border-radius: 5px;
            padding: 10px 16px;
            font-size: 12px;
            font-weight: 700;
            cursor: pointer;
            text-decoration: none;
        }

        .btn:hover {
            background: var(--charcoal);
            color: var(--white);
        }

        .btn-dark {
            background: var(--charcoal);
            color: var(--white);
        }

        /* FORMS */

        select, input[type="text"] {
            padding: 11px 12px;
            border: 1px solid var(--border);
            border-radius: 5px;
            background: var(--white);
            margin: 5px;
            font-size: 12px;
            color: var(--charcoal);
        }

        input[type="text"] {
            min-width: 220px;
        }

        select:focus, input[type="text"]:focus {
            outline: 2px solid rgba(206,156,79,0.35);
            border-color: var(--gold);
        }

        .filter-bar {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 8px;
            margin-bottom: 20px;
            padding: 14px;
            background: var(--warm-white);
            border: 1px solid var(--border);
            border-radius: 7px;
        }

        .filter-bar input, .filter-bar select {
            margin: 0;
        }

        .results-note {
            color: var(--muted);
            font-size: 12px;
            margin: 0 0 14px 2px;
        }

        .empty-state {
            text-align: center;
            color: var(--muted);
            padding: 28px 12px;
        }

        .footer {
            text-align: center;
            color: #999999;
            font-size: 11px;
            padding: 20px;
        }

        /* RESPONSIVE */

        @media(max-width: 1050px) {
            .cards {
                grid-template-columns: repeat(2, 1fr);
            }

            .analytics {
                grid-template-columns: 1fr;
            }
        }

        @media(max-width: 650px) {
            .sidebar {
                position: relative;
                width: 100%;
                height: auto;
            }

            .main {
                margin-left: 0;
                padding: 20px;
            }

            .cards {
                grid-template-columns: 1fr;
            }

            .topbar {
                align-items: flex-start;
                flex-direction: column;
            }
        }
    </style>
</head>

<body>

    <aside class="sidebar">

        <div class="brand">LI-Match <span>AI</span></div>
        <div class="subtitle">Coordinator Portal</div>

        <div class="nav-title">MAIN MENU</div>

        <a href="/" class="{{ 'active' if active == 'dashboard' else '' }}">
            Dashboard
        </a>

        <a href="/placements" class="{{ 'active' if active == 'placements' else '' }}">
            Placement Management
        </a>

        <a href="/supervisors" class="{{ 'active' if active == 'supervisors' else '' }}">
            Supervisor Management
        </a>

        <a href="/reports" class="{{ 'active' if active == 'reports' else '' }}">
            Reports
        </a>

        <div class="nav-title">SYSTEM</div>
        <a href="/">Coordinator Portal</a>

    </aside>

    <main class="main">

        <header class="topbar">
            <div>
                <h1>{{ title }}</h1>
                <p>Industrial Training Supervision & Analytics</p>
            </div>

            <div class="role">COORDINATOR</div>
        </header>

        <div class="notice">
            Demonstration Prototype | Currently using sample data
        </div>

        {{ content | safe }}

        <div class="footer">
            LI-Match AI | Industrial Training Management System
        </div>

    </main>

</body>
</html>
"""


# ==========================================
# HELPER FUNCTION
# ==========================================

def render_page(title, active, content, **context):

    page_content = render_template_string(
        content,
        **context
    )

    return render_template_string(
        BASE_TEMPLATE,
        title=title,
        active=active,
        content=page_content
    )


# ==========================================
# DASHBOARD
# ==========================================

@app.route("/")
def dashboard():

    total_students = len(students)
    total_companies = len(companies)

    confirmed = sum(
        1 for s in students if s["status"] == "Confirmed"
    )

    pending = sum(
        1 for s in students if s["status"] == "Pending"
    )

    total_applications = len(students)

    rate = round(
        confirmed / total_students * 100
    ) if total_students else 0

    company_counts = {
        company: sum(
            1 for s in students if s["company"] == company
        )
        for company in companies
    }

    content = """
    <section class="cards">

        <div class="card">
            <div class="card-label">Total Students</div>
            <div class="card-value">{{ total_students }}</div>
            <div class="card-note">Registered students</div>
        </div>

        <div class="card">
            <div class="card-label">Partner Companies</div>
            <div class="card-value">{{ total_companies }}</div>
            <div class="card-note">Registered company partners</div>
        </div>

        <div class="card">
            <div class="card-label">Total Applications</div>
            <div class="card-value">{{ applications }}</div>
            <div class="card-note">Student placement records</div>
        </div>

        <div class="card">
            <div class="card-label">Confirmed Placements</div>
            <div class="card-value">{{ confirmed }}</div>
            <div class="card-note">Successfully confirmed</div>
        </div>

        <div class="card">
            <div class="card-label">Pending Placements</div>
            <div class="card-value">{{ pending }}</div>
            <div class="card-note">Awaiting confirmation</div>
        </div>

        <div class="card">
            <div class="card-label">Placement Success Rate</div>
            <div class="card-value">{{ rate }}%</div>
            <div class="card-note">Overall placement progress</div>
        </div>

    </section>

    <section class="analytics">

        <div class="panel">
            <h2>Placement Status Overview</h2>

            <div class="bar-row">
                <div class="bar-info">
                    <span>Confirmed Placements</span>
                    <strong>{{ confirmed }}</strong>
                </div>

                <div class="bar-bg">
                    <div class="bar-fill" style="width: {{ rate }}%"></div>
                </div>
            </div>

            <div class="bar-row">
                <div class="bar-info">
                    <span>Pending Placements</span>
                    <strong>{{ pending }}</strong>
                </div>

                <div class="bar-bg">
                    <div class="bar-fill" style="width: {{ pending_rate }}%"></div>
                </div>
            </div>

            <p class="card-note">
                Current placement confirmation progress
            </p>
        </div>

        <div class="panel">
            <h2>Student Distribution by Company</h2>

            {% for company, count in company_counts.items() %}

            <div class="bar-row">

                <div class="bar-info">
                    <span>{{ company }}</span>
                    <strong>{{ count }}</strong>
                </div>

                <div class="bar-bg">
                    <div class="bar-fill"
                         style="width: {{ count / max_students * 100 }}%">
                    </div>
                </div>

            </div>

            {% endfor %}
        </div>

    </section>

    <section class="panel">

        <h2>Recent Student Placements</h2>

        <p class="panel-description">
            Overview of student industrial training placement records
        </p>

        <div class="table-wrap">

            <table>

                <thead>
                    <tr>
                        <th>Student ID</th>
                        <th>Student Name</th>
                        <th>Course</th>
                        <th>Company</th>
                        <th>Placement Status</th>
                    </tr>
                </thead>

                <tbody>

                {% for s in students %}

                    <tr>
                        <td>{{ s.id }}</td>
                        <td>{{ s.name }}</td>
                        <td>{{ s.course }}</td>
                        <td>{{ s.company }}</td>

                        <td>
                            <span class="status {{ 'confirmed' if s.status == 'Confirmed' else 'pending' }}">
                                {{ s.status }}
                            </span>
                        </td>
                    </tr>

                {% endfor %}

                </tbody>

            </table>

        </div>

    </section>
    """

    return render_page(
        "Coordinator Dashboard",
        "dashboard",
        content,
        total_students=total_students,
        total_companies=total_companies,
        applications=total_applications,
        confirmed=confirmed,
        pending=pending,
        rate=rate,
        pending_rate=100 - rate,
        company_counts=company_counts,
        students=students,
        max_students=max(1, total_students)
    )


# ==========================================
# PLACEMENT MANAGEMENT
# ==========================================

@app.route("/placements")
def placements():

    # Read filters from the URL (GET request).
    search_query = request.args.get("q", "").strip()
    selected_status = request.args.get("status", "All")
    selected_company = request.args.get("company", "All")

    # Start with all sample student records.
    filtered_students = students

    # Search by student ID, name, company, position or course.
    if search_query:
        search_lower = search_query.lower()
        filtered_students = [
            s for s in filtered_students
            if search_lower in s["id"].lower()
            or search_lower in s["name"].lower()
            or search_lower in s["company"].lower()
            or search_lower in s["position"].lower()
            or search_lower in s["course"].lower()
        ]

    # Filter by placement status.
    if selected_status in ("Confirmed", "Pending"):
        filtered_students = [
            s for s in filtered_students
            if s["status"] == selected_status
        ]
    else:
        selected_status = "All"

    # Filter by company.
    if selected_company in companies:
        filtered_students = [
            s for s in filtered_students
            if s["company"] == selected_company
        ]
    else:
        selected_company = "All"

    content = """
    <section class="panel">

        <h2>Student Placement Management</h2>

        <p class="panel-description">
            Search, filter and manage student industrial training placements.
        </p>

        <form class="filter-bar" method="GET" action="/placements">

            <input
                type="text"
                name="q"
                placeholder="Search ID, name, course or company..."
                value="{{ q }}"
                aria-label="Search student placements"
            >

            <select name="status" aria-label="Filter by placement status">
                <option value="All" {{ 'selected' if selected_status == 'All' else '' }}>All Statuses</option>
                <option value="Confirmed" {{ 'selected' if selected_status == 'Confirmed' else '' }}>Confirmed</option>
                <option value="Pending" {{ 'selected' if selected_status == 'Pending' else '' }}>Pending</option>
            </select>

            <select name="company" aria-label="Filter by company">
                <option value="All" {{ 'selected' if selected_company == 'All' else '' }}>All Companies</option>
                {% for company in companies %}
                <option value="{{ company }}" {{ 'selected' if selected_company == company else '' }}>{{ company }}</option>
                {% endfor %}
            </select>

            <button class="btn" type="submit">Apply Filters</button>
            <a class="btn btn-dark" href="/placements">Clear</a>

        </form>

        <p class="results-note">
            Showing {{ filtered_students|length }} of {{ total_students }} student records
        </p>

        <div class="table-wrap">

            <table>

                <thead>
                    <tr>
                        <th>Student ID</th>
                        <th>Student Name</th>
                        <th>Company</th>
                        <th>Position</th>
                        <th>Status</th>
                        <th>Action</th>
                    </tr>
                </thead>

                <tbody>

                {% for s in filtered_students %}

                    <tr>
                        <td>{{ s.id }}</td>
                        <td>{{ s.name }}</td>
                        <td>{{ s.company }}</td>
                        <td>{{ s.position }}</td>

                        <td>
                            <span class="status {{ 'confirmed' if s.status == 'Confirmed' else 'pending' }}">
                                {{ s.status }}
                            </span>
                        </td>

                        <td>
                            {% if s.status == 'Pending' %}
                            <form method="POST" action="/confirm/{{ s.id }}">
                                <button class="btn" type="submit">Confirm</button>
                            </form>
                            {% else %}
                            Completed
                            {% endif %}
                        </td>
                    </tr>

                {% else %}
                    <tr>
                        <td colspan="6" class="empty-state">
                            No student records match your search or filters.
                        </td>
                    </tr>
                {% endfor %}

                </tbody>

            </table>

        </div>

    </section>
    """

    return render_page(
        "Placement Management",
        "placements",
        content,
        students=students,
        filtered_students=filtered_students,
        companies=companies,
        q=search_query,
        selected_status=selected_status,
        selected_company=selected_company,
        total_students=len(students)
    )


@app.route("/confirm/<student_id>", methods=["POST"])
def confirm_placement(student_id):

    for student in students:
        if student["id"] == student_id:
            student["status"] = "Confirmed"
            break

    return redirect(url_for("placements"))


# ==========================================
# SUPERVISOR MANAGEMENT
# ==========================================

@app.route("/supervisors", methods=["GET", "POST"])
def supervisor_page():

    if request.method == "POST":

        student_id = request.form.get("student_id")
        supervisor_name = request.form.get("supervisor")

        valid_names = [
            s["name"] for s in supervisors
        ]

        if supervisor_name in valid_names:

            for student in students:
                if student["id"] == student_id:
                    student["supervisor"] = supervisor_name
                    break

        return redirect(url_for("supervisor_page"))

    content = """
    <section class="panel">

        <h2>Industrial Supervisor Directory</h2>

        <table>

            <thead>
                <tr>
                    <th>Supervisor Name</th>
                    <th>Department</th>
                </tr>
            </thead>

            <tbody>

            {% for s in supervisors %}

                <tr>
                    <td>{{ s.name }}</td>
                    <td>{{ s.department }}</td>
                </tr>

            {% endfor %}

            </tbody>

        </table>

    </section>

    <section class="panel">

        <h2>Assign Industrial Supervisor</h2>

        <p class="panel-description">
            Allocate an industrial supervisor to a student.
        </p>

        <form method="POST">

            <select name="student_id" required>
                <option value="">Select Student</option>

                {% for s in students %}
                <option value="{{ s.id }}">{{ s.name }}</option>
                {% endfor %}
            </select>

            <select name="supervisor" required>
                <option value="">Select Supervisor</option>

                {% for s in supervisors %}
                <option value="{{ s.name }}">{{ s.name }}</option>
                {% endfor %}
            </select>

            <button class="btn" type="submit">
                Assign Supervisor
            </button>

        </form>

    </section>

    <section class="panel">

        <h2>Student Supervisor Allocations</h2>

        <table>
            <thead>
                <tr>
                    <th>Student Name</th>
                    <th>Assigned Supervisor</th>
                </tr>
            </thead>

            <tbody>
                {% for s in students %}
                <tr>
                    <td>{{ s.name }}</td>
                    <td>{{ s.supervisor }}</td>
                </tr>
                {% endfor %}
            </tbody>
        </table>

    </section>
    """

    return render_page(
        "Supervisor Management",
        "supervisors",
        content,
        students=students,
        supervisors=supervisors
    )


# ==========================================
# REPORT GENERATION
# ==========================================

@app.route("/reports")
def reports():

    confirmed = sum(
        1 for s in students if s["status"] == "Confirmed"
    )

    pending = sum(
        1 for s in students if s["status"] == "Pending"
    )

    content = """
    <section class="cards">

        <div class="card">
            <div class="card-label">Total Records</div>
            <div class="card-value">{{ total }}</div>
        </div>

        <div class="card">
            <div class="card-label">Confirmed Placements</div>
            <div class="card-value">{{ confirmed }}</div>
        </div>

        <div class="card">
            <div class="card-label">Pending Placements</div>
            <div class="card-value">{{ pending }}</div>
        </div>

    </section>

    <section class="panel">

        <h2>Placement Report Generation</h2>

        <p class="panel-description">
            Export student placement records for administrative review.
        </p>

        <a class="btn" href="/reports/export">
            Download Placement Report (CSV)
        </a>

    </section>
    """

    return render_page(
        "Reports & Analytics",
        "reports",
        content,
        total=len(students),
        confirmed=confirmed,
        pending=pending
    )


@app.route("/reports/export")
def export_report():

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "Student ID",
        "Student Name",
        "Course",
        "Company",
        "Position",
        "Placement Status",
        "Supervisor"
    ])

    for s in students:
        writer.writerow([
            s["id"],
            s["name"],
            s["course"],
            s["company"],
            s["position"],
            s["status"],
            s["supervisor"]
        ])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition":
            "attachment; filename=LI_Match_Placement_Report.csv"
        }
    )


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":

    app.run(
        debug=True,
        port=5000
    )
