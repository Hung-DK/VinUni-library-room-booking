"""Check what each MySQL account may and may not do (see security.sql).

Connects with the four accounts and tries one statement at a time. Changes
nothing: every write matches no rows or is rolled back.

Run from the repository root, after reset_db.sh:
    .venv/bin/python database/check_security.py
"""

import os
import sys
from pathlib import Path

import mysql.connector
from dotenv import dotenv_values
from werkzeug.security import check_password_hash

ENV_FILE = os.environ.get("ENV_FILE") or Path(__file__).parent.parent / ".env"

# MySQL's "access denied" errors: database, table, column, procedure
DENIED = {1044, 1142, 1143, 1370}

# Account, statement, and whether it should be allowed
CHECKS = [
    ("lib_member", "SELECT user_id, full_name, email, role, status FROM `User` LIMIT 1", True),
    ("lib_member", "SELECT password_hash FROM `User` LIMIT 1", False),
    ("lib_member", "SELECT password_iv FROM `User` LIMIT 1", False),
    ("lib_member", "SELECT room_id, room_name, floor, capacity, status FROM Room LIMIT 1", True),
    ("lib_member", "SELECT checkin_code FROM Room LIMIT 1", False),
    ("lib_member", "CALL sp_search_rooms(CURDATE() + INTERVAL 33 HOUR, "
                   "CURDATE() + INTERVAL 34 HOUR, 2, '[]')", True),
    ("lib_member", "UPDATE Room SET capacity = 10 WHERE 1 = 0", False),
    ("lib_member", "UPDATE `User` SET role = 'Librarian' WHERE 1 = 0", False),
    ("lib_member", "UPDATE System_Setting SET setting_value = '9' WHERE 1 = 0", False),
    ("lib_member", "INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
                   "VALUES (1, 1, '2030-01-01 09:00', '2030-01-01 10:00', 'Test')", False),
    ("lib_member", "UPDATE Booking SET status = 'Completed' WHERE 1 = 0", False),
    ("lib_member", "DELETE FROM Ban WHERE 1 = 0", False),
    ("lib_member", "CALL sp_lift_ban(NULL, NULL)", False),
    ("lib_member", "CALL sp_set_booking_status(NULL, NULL, 'Completed')", False),
    ("lib_member", "CALL sp_set_password(NULL, NULL, 'x', 'x')", True),
    ("lib_member", "SELECT fn_bookings_made(1, CURDATE(), 7, 0)", True),
    ("lib_member", "SELECT fn_setting('open_time')", False),
    ("lib_member", "SELECT * FROM Admin_Log LIMIT 1", False),

    ("lib_librarian", "SELECT checkin_code FROM Room LIMIT 1", True),
    ("lib_librarian", "UPDATE Room SET capacity = 10 WHERE 1 = 0", True),
    ("lib_librarian", "UPDATE System_Setting SET setting_value = '9' WHERE 1 = 0", True),
    ("lib_librarian", "UPDATE System_Setting SET setting_key = 'x' WHERE 1 = 0", False),
    ("lib_librarian", "UPDATE `User` SET role = 'Staff' WHERE 1 = 0", True),
    ("lib_librarian", "UPDATE `User` SET email = 'x@vinuni.edu.vn' WHERE 1 = 0", False),
    ("lib_librarian", "SELECT password_hash FROM `User` LIMIT 1", False),
    ("lib_librarian", "UPDATE Booking SET status = 'Cancelled' WHERE 1 = 0", False),
    ("lib_librarian", "DELETE FROM Penalty WHERE 1 = 0", False),
    ("lib_librarian", "UPDATE Ban SET end_date = NOW() WHERE 1 = 0", False),
    ("lib_librarian", "CALL sp_create_booking(NULL, NULL, NULL, NULL, NULL, NULL)", False),
    ("lib_librarian", "SELECT * FROM Admin_Log LIMIT 1", True),
    ("lib_librarian", "INSERT INTO Admin_Log (user_id, old_value, new_value) "
                      "VALUES (1, 'Student', 'Staff')", False),
    ("lib_librarian", "UPDATE Admin_Log SET changed_by = NULL WHERE 1 = 0", False),
    ("lib_librarian", "DELETE FROM Admin_Log WHERE 1 = 0", False),

    ("lib_report", "SELECT * FROM vw_monthly_usage LIMIT 1", True),
    ("lib_report", "SELECT * FROM vw_yearly_usage LIMIT 1", True),
    ("lib_report", "SELECT * FROM vw_room_open_minutes LIMIT 1", True),
    ("lib_report", "SELECT checkin_code FROM Room LIMIT 1", False),
    ("lib_report", "SELECT * FROM Booking LIMIT 1", False),
    ("lib_report", "CALL sp_search_rooms(NULL, NULL, NULL, NULL)", False),
    ("lib_report", "SELECT fn_bookings_made(1, CURDATE(), 7, 0)", False),
    ("lib_report", "CALL sp_set_password(NULL, NULL, 'x', 'x')", False),
    ("lib_report", "SELECT email FROM `User` LIMIT 1", False),
    ("lib_report", "SELECT * FROM Admin_Log LIMIT 1", False),

    ("lib_admin", "UPDATE Booking SET status = 'Cancelled' WHERE 1 = 0", True),
    ("lib_admin", "SELECT * FROM mysql.user LIMIT 1", False),
]


def run(connection, sql, values=()):
    """Run one statement and undo it. Return its rows and its error number."""
    cursor = connection.cursor(prepared=True)
    try:
        cursor.execute(sql, values)
        rows = cursor.fetchall() if cursor.with_rows else []
        while cursor.nextset():    # a CALL also returns a final status result
            pass
        return rows, None
    except mysql.connector.Error as error:
        return [], error.errno
    finally:
        cursor.close()
        connection.rollback()


def main():
    env = dotenv_values(ENV_FILE, interpolate=False)
    connections = {}
    for name in ("admin", "member", "librarian", "report"):
        # use_pure=True: on some computers the driver's other mode reports a
        # refused statement as error 2006 instead of 1142, 1143 or 1370
        connections[f"lib_{name}"] = mysql.connector.connect(
            host=env["DB_HOST"], database=env["DB_NAME"], use_pure=True,
            user=f"lib_{name}", password=env[f"DB_{name.upper()}_PASSWORD"])

    failures = 0
    for account, sql, should_be_allowed in CHECKS:
        _, error = run(connections[account], sql)
        passed = error is None if should_be_allowed else error in DENIED
        failures += not passed
        expected = "allowed" if should_be_allowed else "refused"
        print(f"{'PASS' if passed else 'FAIL'}  {account:<14} {expected}  {sql[:70]}")
        if not passed:
            print(f"      MySQL error: {error}")

    # The demo login must still work through the restricted account.
    rows, _ = run(connections["lib_member"], "CALL sp_get_login(%s, %s)",
                  ("student.demo@vinuni.edu.vn", env["PASSWORD_KEY"]))
    password_hash = rows[0][4] if rows else None
    passed = bool(password_hash) and check_password_hash(password_hash, "vinuni123")
    failures += not passed
    print(f"{'PASS' if passed else 'FAIL'}  {'lib_member':<14} demo login verifies")

    for connection in connections.values():
        connection.close()
    total = len(CHECKS) + 1
    print(f"\n{total - failures} of {total} checks passed on database '{env['DB_NAME']}'")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
