"""The only file that connects to MySQL."""

from contextlib import contextmanager

import mysql.connector
from flask import current_app, g

# What to show when a CHECK constraint refuses a value (error 3819)
CHECK_MESSAGES = {
    "chk_user_email": "Please use your VinUni email address (@vinuni.edu.vn).",
    "chk_booking_purpose": "Please enter the purpose of your booking.",
    "chk_booking_times": "The end time must be after the start time.",
    "chk_booking_same_day": "The booking must start and end on the same day.",
    "chk_booking_start_quarter": "The start time must be on a 15-minute mark.",
    "chk_booking_end_quarter": "The end time must be on a 15-minute mark.",
    "chk_room_capacity": "A room needs space for at least 2 people.",
}

# What to show when a UNIQUE key refuses a value (error 1062)
DUPLICATE_MESSAGES = {
    "uq_room_name": "There is already a room with this name.",
    "uq_amenity_name": "There is already an amenity with this name.",
}


def connect(account):
    """Connect as lib_member, lib_librarian or lib_report (see security.sql)."""
    config = current_app.config
    return mysql.connector.connect(
        host=config["DB_HOST"], database=config["DB_NAME"],
        user=f"lib_{account}", password=config[f"DB_{account.upper()}_PASSWORD"],
        autocommit=True, time_zone="+07:00")


def current_account():
    """The MySQL account that fits the logged-in user."""
    is_librarian = g.user is not None and g.user["role"] == "Librarian"
    return "librarian" if is_librarian else "member"


def run(connection, sql, values=()):
    """Run one prepared statement and return its rows as dictionaries."""
    # The driver crashes on a whole number above 64 bits, for example from a
    # changed address. As text, MySQL treats it as any number that is too large.
    values = [str(value) if isinstance(value, int) and abs(value) >= 2 ** 63 else value
              for value in values]
    cursor = connection.cursor(prepared=True, dictionary=True)
    try:
        cursor.execute(sql, values)
        rows = cursor.fetchall() if cursor.with_rows else []
        while cursor.nextset():    # a CALL also returns a final status result
            pass
        return rows
    finally:
        cursor.close()


def query(sql, values=(), account=None):
    """Run one statement and return its rows.

    All statements of one page share a connection: opening one takes longer than a query, and
    online ten times longer than on your own computer. Only a procedure gets its own connection:
    in one of the driver's two modes, the statement after sp_create_booking fails.
    """
    account = account or current_account()
    if not sql.startswith("CALL"):
        connections = g.setdefault("connections", {})
        if account not in connections:
            connections[account] = connect(account)
        return run(connections[account], sql, values)

    connection = connect(account)
    try:
        return run(connection, sql, values)
    finally:
        connection.close()


def close_connections(error=None):
    """Flask calls this when a page is finished, also after an error."""
    for connection in g.pop("connections", {}).values():
        connection.close()


@contextmanager
def transaction():
    """Several statements that are saved together or not at all:

        with transaction() as execute:
            execute("UPDATE ...", (1, 2))
            execute("DELETE ...", (1,))

    Not for the booking procedures: they manage their own transactions.
    """
    connection = connect(current_account())
    try:
        # MySQL only knows the account of all librarians. So this variable tells the triggers
        # of Admin_Log who changes a user or a setting. It ends with the connection.
        run(connection, "SET @actor = %s", (g.user["user_id"],))
        connection.start_transaction()
        yield lambda sql, values=(): run(connection, sql, values)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def user_message(error):
    """Turn a MySQL error into text for the user.

    Any other error is raised again, so it is logged and the user sees the
    general error page.
    """
    if error.errno == 1644:     # a rule in a stored procedure
        return error.msg
    if error.errno == 3819:     # a CHECK constraint
        for constraint, text in CHECK_MESSAGES.items():
            if constraint in error.msg:
                return text
    if error.errno == 1062:     # a UNIQUE key
        for key, text in DUPLICATE_MESSAGES.items():
            if key in error.msg:
                return text
    if error.errno == 1406:     # longer than the column
        return "One of the values is too long."
    if error.errno == 1264:     # a number that does not fit in the column
        return "One of the numbers is too large or too small."
    raise error
