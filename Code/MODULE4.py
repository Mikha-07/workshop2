import csv
import io

from flask import Blueprint, Response, redirect, render_template, request, url_for

# ==========================================
# LI-MATCH AI - PREMIUM COORDINATOR PORTAL
# OFFICIAL TEAM COLOUR SCHEME
# ==========================================

CHARCOAL = "#17191D"
GOLD = "#CE9C4F"
WARM_WHITE = "#F7F6F3"
WHITE = "#FFFFFF"

bp = Blueprint("coordinator", __name__, url_prefix="/coordinator")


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
# HELPER FUNCTION
# ==========================================

def render_page(title, active, template, **context):
    """Render a coordinator page inside the shared portal layout.

    The markup lives in templates/module4/, so this file only holds data
    and routing.
    """
    return render_template(
        "module4/" + template,
        title=title,
        active=active,
        **context
    )


# ==========================================
# DASHBOARD
# ==========================================

@bp.route("/")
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

    return render_page(
        "Coordinator Dashboard",
        "dashboard",
        "dashboard.html",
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

@bp.route("/placements")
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

    return render_page(
        "Placement Management",
        "placements",
        "placements.html",
        students=students,
        filtered_students=filtered_students,
        companies=companies,
        q=search_query,
        selected_status=selected_status,
        selected_company=selected_company,
        total_students=len(students)
    )


@bp.route("/confirm/<student_id>", methods=["POST"])
def confirm_placement(student_id):

    for student in students:
        if student["id"] == student_id:
            student["status"] = "Confirmed"
            break

    return redirect(url_for("coordinator.placements"))


# ==========================================
# SUPERVISOR MANAGEMENT
# ==========================================

@bp.route("/supervisors", methods=["GET", "POST"])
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

        return redirect(url_for("coordinator.supervisor_page"))

    return render_page(
        "Supervisor Management",
        "supervisors",
        "supervisors.html",
        students=students,
        supervisors=supervisors
    )


# ==========================================
# REPORT GENERATION
# ==========================================

@bp.route("/reports")
def reports():

    confirmed = sum(
        1 for s in students if s["status"] == "Confirmed"
    )

    pending = sum(
        1 for s in students if s["status"] == "Pending"
    )

    return render_page(
        "Reports & Analytics",
        "reports",
        "reports.html",
        total=len(students),
        confirmed=confirmed,
        pending=pending
    )


@bp.route("/reports/export")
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
    # Preview this module on its own: python MODULE4.py
    # (Inside the full system the app registers bp.)
    from flask import Flask

    preview = Flask(__name__)
    preview.secret_key = "li-match-ai-module4-preview"
    preview.register_blueprint(bp)
    preview.run(debug=True, host="127.0.0.1", port=5000)
