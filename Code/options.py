"""Dropdown choices shared by the whole system. Edit the lists here and every page updates.
Keep PROGRAMMES identical to the programme names students use, so matching works."""

PROGRAMMES = [
    "Software Engineering", "Artificial Intelligence", "Data Science", "Computer Science",
    "Computer Networking", "Cyber Security", "Database Management",
    "Multimedia / Interactive Media", "Information Systems",
]

LOCATIONS = [
    "Johor", "Kedah", "Kelantan", "Melaka", "Negeri Sembilan", "Pahang", "Penang", "Perak",
    "Perlis", "Sabah", "Sarawak", "Selangor", "Terengganu", "Kuala Lumpur", "Putrajaya",
    "Labuan", "Remote / Work from home",
]

DURATIONS = [3, 4, 5, 6]                                  # months
CGPA_OPTIONS = ["2.00", "2.50", "2.75", "3.00", "3.25", "3.50"]

INDUSTRIES = [
    "Information Technology", "Software Development", "Finance & Banking", "Telecommunications",
    "Manufacturing", "Education", "Healthcare", "E-commerce / Retail",
    "Government / Public Sector", "Consulting", "Other",
]

# Keys are the codes stored in the database enum skill_category; values are the names shown on the form.
SKILL_CATEGORIES = {
    "PROG": "Programming Languages",
    "SE": "Software Engineering",
    "CS": "Computer Science Fundamentals",
    "DB": "Database Management",
    "WEB": "Web Development",
    "DS": "Data Science and Analysis",
    "AI": "Artificial Intelligence and Machine Learning",
    "NET": "Networking and Cybersecurity",
    "DESIGN": "Design and Multimedia",
    "SOFT": "Communication and Soft Skills",
    "BIZ": "Business and Management",
}

# "What matters most?"  weights = (cgpa, skills, programme, experience), each set adds up to 1.00
PRIORITIES = {
    "skills":     {"label": "Technical skills",  "desc": "Students who have the skills I list.",       "weights": (0.20, 0.50, 0.10, 0.20)},
    "cgpa":       {"label": "Academic results",  "desc": "Students with the strongest CGPA.",          "weights": (0.50, 0.25, 0.10, 0.15)},
    "programme":  {"label": "Programme fit",     "desc": "Students from the right course of study.",   "weights": (0.20, 0.30, 0.40, 0.10)},
    "experience": {"label": "Work experience",   "desc": "Students with projects or past internships.", "weights": (0.15, 0.30, 0.10, 0.45)},
    "balanced":   {"label": "Balanced",          "desc": "Treat everything equally.",                  "weights": (0.25, 0.25, 0.25, 0.25)},
}
DEFAULT_PRIORITY = "skills"


def pairs(items):
    return [(str(i), str(i)) for i in items]