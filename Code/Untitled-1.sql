-- 1. Check which database you're using
SELECT current_database();

-- 2. Create a table for LI-Match AI
CREATE TABLE students (
    student_id SERIAL PRIMARY KEY,
    full_name VARCHAR(100) NOT NULL,
    course VARCHAR(100),
    skills TEXT
);

-- 3. Insert sample data
INSERT INTO students (full_name, course, skills)
VALUES (
    'Mikhail Johan',
    'Artificial Intelligence',
    'Python, Machine Learning, SQL'
);

-- 4. View the data
SELECT * FROM students;