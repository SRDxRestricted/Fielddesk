CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY,
    days_left INTEGER NOT NULL CHECK(days_left >= 0),
    contact TEXT NOT NULL
);
INSERT INTO employees VALUES ('E102', 11, 'sample102@example.invalid'),
                              ('E203', 6, 'sample203@example.invalid')
ON CONFLICT DO NOTHING;
