"""Expand the LI-Match AI skill catalogue with a reviewed starter set.

Run from Code/:
    python expand_skill_catalogue.py          # preview only
    python expand_skill_catalogue.py --apply  # insert missing skills

Categories are retained only for application organisation and filtering.
BGE receives skill names alone in skillmatch.py; it calculates semantic
similarity rather than relying on a manually maintained relationship map.
"""

import argparse
from collections import Counter

from db import connection, query


# Category codes are the existing skill_category enum values used by options.py.
# These labels organise the employer/student skill picker; they are NOT passed
# into BGE's embedding text.
SKILLS = {
    "PROG": [
        "Assembly Language", "Bash Scripting", "C", "C++", "C#", "Dart",
        "Go Programming", "Java", "JavaScript", "Kotlin", "MATLAB",
        " PHP", "Python", "R Programming", "Ruby", "Rust", "Scala",
        "SQL", "Swift", "TypeScript", "Visual Basic", "PowerShell",
    ],
    "WEB": [
        "HTML", "CSS", "HTML5", "CSS3", "Responsive Web Design",
        "Frontend Development", "Backend Development", "Full-Stack Development",
        "Web Application Development", "Progressive Web Apps",
        "JavaScript Frameworks", "React", "Next.js", "Vue.js", "Angular",
        "Svelte", "Bootstrap", "Tailwind CSS", "jQuery", "Node.js",
        "Express.js", "Django", "Flask", "FastAPI", "Laravel", "Symfony",
        "ASP.NET Core", "Spring Boot", "Ruby on Rails", "WordPress",
        "Content Management Systems", "Web Accessibility", "Web Performance",
        "Web Security", "REST API Development", "GraphQL",
        "WebSocket Development", "JSON", "XML",
    ],
    "SE": [
        "Software Development", "Software Architecture", "Software Design",
        "Object-Oriented Programming", "Functional Programming",
        "Data Structures and Algorithms", "Design Patterns",
        "Clean Code Practices", "Version Control", "Git", "GitHub",
        "GitLab", "Bitbucket", "Agile Software Development", "Scrum",
        "Kanban", "Software Testing", "Unit Testing", "Integration Testing",
        "End-to-End Testing", "Test Automation", "Selenium", "Playwright",
        "Postman", "Continuous Integration", "Continuous Delivery",
        "CI/CD", "Code Review", "Debugging", "Requirements Engineering",
        "UML", "Microservices Architecture",
    ],
    "DB": [
        "Database Management", "Database Design", "Database Administration",
        "Relational Database Management", "NoSQL Databases", "PostgreSQL",
        "MySQL", "Microsoft SQL Server", "Oracle Database", "SQLite",
        "MongoDB", "Redis", "Firebase", "Supabase", "Database Normalization",
        "Entity Relationship Diagrams", "Database Query Optimization",
        "Data Warehousing", "Database Migration",
    ],
    "DS": [
        "Data Analysis", "Exploratory Data Analysis", "Data Cleaning",
        "Data Wrangling", "Data Visualization", "Data Mining",
        "Statistical Analysis", "Probability and Statistics",
        "Business Intelligence", "Microsoft Excel", "Advanced Excel",
        "Power BI", "Tableau", "Looker Studio", "Pandas", "NumPy",
        "SciPy", "Matplotlib", "Seaborn", "Jupyter Notebook",
        "ETL", "Data Engineering", "Big Data Processing", "Apache Spark",
        "Apache Kafka",
    ],
    "AI": [
        "Artificial Intelligence", "Machine Learning", "Supervised Learning",
        "Unsupervised Learning", "Reinforcement Learning", "Deep Learning",
        "Neural Networks", "Convolutional Neural Networks",
        "Recurrent Neural Networks", "Transformer Models",
        "Natural Language Processing", "Large Language Models",
        "Generative AI", "Prompt Engineering", "Retrieval-Augmented Generation",
        "Fine-Tuning Language Models", "Sentence Embeddings",
        "Semantic Search", "Information Retrieval", "Computer Vision",
        "Image Processing", "Object Detection", "Image Classification",
        "Optical Character Recognition", "Speech Recognition",
        "TensorFlow", "PyTorch", "Keras", "Scikit-learn", "Hugging Face",
        "OpenCV", "spaCy", "Model Evaluation", "Feature Engineering",
        "MLOps",
    ],
    "NET": [
        "Computer Networking", "Network Administration",
        "Network Configuration", "TCP/IP", "DNS", "DHCP", "Routing",
        "Switching", "Network Troubleshooting", "Wireless Networking",
        "Cisco Networking", "Network Security", "Cybersecurity",
        "Information Security", "Penetration Testing", "Ethical Hacking",
        "Vulnerability Assessment", "Security Operations",
        "Firewall Configuration", "Linux System Administration",
        "Windows Server Administration", "Server Administration",
        "Cloud Computing", "Amazon Web Services", "Microsoft Azure",
        "Google Cloud Platform", "Docker", "Kubernetes",
        "Infrastructure as Code", "Terraform", "Ansible",
    ],
    "DESIGN": [
        "UI Design", "UX Design", "UI/UX Design", "User Research",
        "Wireframing", "Prototyping", "Interaction Design",
        "Usability Testing", "Figma", "Adobe XD", "Adobe Photoshop",
        "Adobe Illustrator", "Graphic Design", "Visual Design",
        "Brand Identity Design", "Video Editing", "Motion Graphics",
        "3D Modelling", "Blender", "Unity", "Unreal Engine",
        "Game Development", "Animation",
    ],
    "BIZ": [
        "Project Management", "Product Management", "Business Analysis",
        "Business Process Modelling", "Requirements Analysis",
        "Digital Marketing", "Search Engine Optimization",
        "Social Media Marketing", "E-commerce", "Customer Relationship Management",
        "Microsoft Project", "Trello", "Jira", "Confluence",
    ],
    "SOFT": [
        "Communication", "Written Communication", "Verbal Communication",
        "Teamwork", "Collaboration", "Problem Solving", "Critical Thinking",
        "Analytical Thinking", "Adaptability", "Time Management",
        "Leadership", "Presentation Skills", "Technical Writing",
        "Research Skills", "Attention to Detail",
    ],
}


def main():
    parser = argparse.ArgumentParser(description="Preview or expand the skill catalogue.")
    parser.add_argument("--apply", action="store_true",
                        help="insert missing skills into the database")
    args = parser.parse_args()

    flattened = [(name.strip(), category)
                 for category, names in SKILLS.items() for name in names]
    names = [name for name, _ in flattened]
    duplicates = [name for name, count in Counter(n.casefold() for n in names).items()
                  if count > 1]
    if duplicates:
        raise SystemExit("Duplicate names in this seed: " + ", ".join(duplicates))

    existing = {
        row["skill_name"].strip().casefold()
        for row in query("SELECT skill_name FROM skill")
    }
    missing = [(name, category) for name, category in flattened
               if name.casefold() not in existing]

    print("Skills in starter catalogue: %d" % len(flattened))
    print("Already present: %d" % (len(flattened) - len(missing)))
    print("New skills to add: %d" % len(missing))
    for name, category in missing:
        print("  [%s] %s" % (category, name))

    if not args.apply:
        print("\nPreview only. Re-run with --apply to insert these rows.")
        return

    if not missing:
        print("\nNothing to add.")
        return

    with connection() as conn, conn.cursor() as cur:
        for name, category in missing:
            cur.execute(
                """INSERT INTO skill (skill_name, category)
                   VALUES (%s, %s)
                   ON CONFLICT (skill_name) DO NOTHING""",
                (name, category),
            )

    print("\nCatalogue expansion committed. Restart application workers so their")
    print("in-memory skill and embedding caches reload the expanded catalogue.")


if __name__ == "__main__":
    main()
