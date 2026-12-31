"""Shared test setup. The tests use their own database, library_test.

Create test.env first (a copy of .env with DB_NAME=library_test), then run:
    ENV_FILE=test.env ./database/reset_db.sh
    .venv/Scripts/python -m pytest        (macOS / Linux: .venv/bin/python)
"""

import html
import re
import time
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import mysql.connector
import pytest
from dotenv import dotenv_values

from app import auth, create_app

ROOT = Path(__file__).parent.parent
TEST_ENV = ROOT / "test.env"
PASSWORD = "vinuni123"      # the demo password in the sample data


def pytest_sessionstart():
    """Never run the tests on the real database."""
    if not TEST_ENV.exists():
        pytest.exit("test.env not found. See the top of tests/conftest.py.", 1)
    test_name = dotenv_values(TEST_ENV)["DB_NAME"]
    if test_name == dotenv_values(ROOT / ".env").get("DB_NAME") or not test_name.endswith("_test"):
        pytest.exit(f"Refusing to test on '{test_name}': use a separate database ending in _test.", 1)


@pytest.fixture(scope="session")
def app():
    return create_app(TEST_ENV)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def no_wrong_passwords_before():
    """The wrong passwords of one test must not make a user of the next test wait."""
    auth.wrong_passwords.clear()


@pytest.fixture(scope="session")
def admin_sql():
    """Run SQL as lib_admin, to prepare data that a test needs."""
    env = dotenv_values(TEST_ENV, interpolate=False)
    connection = mysql.connector.connect(
        host=env["DB_HOST"], database=env["DB_NAME"], user="lib_admin",
        password=env["DB_ADMIN_PASSWORD"], autocommit=True, time_zone="+07:00")
    cursor = connection.cursor(dictionary=True)

    def run(sql, values=()):
        try:
            cursor.execute(sql, values)
        except mysql.connector.Error as error:
            # Some tests book a room for a few minutes from now. Late in the evening that
            # booking would end on the next day, and the database refuses it.
            if "chk_booking_same_day" in str(error) and run("SELECT HOUR(NOW()) >= 20 AS late")[0]["late"]:
                pytest.skip("too close to midnight for this test")
            raise
        rows = cursor.fetchall() if cursor.with_rows else []
        while cursor.nextset():     # a CALL sends one more, empty result
            pass
        return rows

    yield run
    connection.close()


@pytest.fixture(scope="session", autouse=True)
def same_hours_every_day(admin_sql):
    """Many tests use tomorrow or the day after, and expect that the library is open from 8:00 to
    21:00. They must also pass if that day is a Saturday. So during all tests, the weekend has the
    same hours as the other days. The tests about the weekend use the fixture short_weekend."""
    before = admin_sql("SELECT setting_key, setting_value FROM System_Setting WHERE setting_key LIKE 'weekend%'")
    for key, value in (("weekend_open_time", "08:00"), ("weekend_close_time", "21:00")):
        admin_sql("UPDATE System_Setting SET setting_value = %s WHERE setting_key = %s", (value, key))
    yield
    for row in before:
        admin_sql("UPDATE System_Setting SET setting_value = %s WHERE setting_key = %s",
                  (row["setting_value"], row["setting_key"]))


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def make_user(app, admin_sql):
    """Create users. Each one has an id, an email and a logged-in browser."""
    def make(role="Student"):
        email = new_email()
        user = SimpleNamespace(email=email, name=f"Name of {email[:17]}", client=app.test_client())
        admin_sql("INSERT INTO `User` (full_name, email, password_hash, password_iv, role) "
                  "VALUES (%s, %s, 'none', REPEAT('0', 16), %s)",
                  (user.name, user.email, role))
        user.id = admin_sql("SELECT user_id FROM `User` WHERE email = %s", (user.email,))[0]["user_id"]
        with user.client.session_transaction() as session:
            session["user_id"], session["login_at"] = user.id, time.time()
        return user
    return make


@pytest.fixture
def room(admin_sql):
    """A new room for 4 people that nobody has booked."""
    code = uuid.uuid4().hex[:8].upper()
    admin_sql("INSERT INTO Room (room_name, floor, capacity, checkin_code) VALUES (%s, 9, 4, %s)",
              (f"Test room {code}", code))
    room_id = admin_sql("SELECT room_id FROM Room WHERE checkin_code = %s", (code,))[0]["room_id"]
    yield SimpleNamespace(id=room_id, name=f"Test room {code}", code=code)
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room_id,))


@pytest.fixture
def setting(admin_sql):
    """Change a booking rule for one test, then put it back."""
    before = {}

    def change(key, value):
        rows = admin_sql("SELECT setting_value FROM System_Setting WHERE setting_key = %s", (key,))
        before.setdefault(key, rows[0]["setting_value"])
        admin_sql("UPDATE System_Setting SET setting_value = %s WHERE setting_key = %s", (value, key))

    yield change
    for key, value in before.items():
        admin_sql("UPDATE System_Setting SET setting_value = %s WHERE setting_key = %s", (value, key))


@pytest.fixture
def ban(admin_sql):
    """Ban a user from booking, for this number of days from now. -1: until yesterday."""
    def insert(user, days=7):
        admin_sql("INSERT INTO Ban (user_id, start_date, end_date, reason) VALUES "
                  "(%s, NOW() - INTERVAL 8 DAY, NOW() - INTERVAL 8 DAY + INTERVAL %s DAY, '3 penalties')",
                  (user.id, 8 + days))
    return insert


@pytest.fixture
def open_from(setting):
    """Change when the library opens and closes, on every day of the week."""
    def change(opens, closes):
        for prefix in ("", "weekend_"):
            setting(f"{prefix}open_time", opens)
            setting(f"{prefix}close_time", closes)
    return change


@pytest.fixture
def open_all_day(open_from):
    open_from("00:00", "23:59")


@pytest.fixture
def short_weekend(setting):
    """On Saturday and Sunday the library is open from 9:00 to 17:00, as in schema.sql."""
    setting("weekend_open_time", "09:00")
    setting("weekend_close_time", "17:00")


@pytest.fixture
def saturday(now, setting, short_weekend):
    """The next Saturday after today. All of it can be booked."""
    setting("max_advance_days", "14")
    return now + timedelta(days=(4 - now.weekday()) % 7 + 1)


def text_of(page):
    """The visible text of a page, or of a part of it, with single spaces."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def new_email():
    return f"test.{uuid.uuid4().hex[:12]}@vinuni.edu.vn"


def post(client, url, data=None):
    """Send a form the way a browser does, with the CSRF token of a page."""
    page = client.get("/login", follow_redirects=True).text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    return client.post(url, data={**(data or {}), "csrf_token": token})


def log_in(client, email, password=PASSWORD, url="/login"):
    return post(client, url, {"email": email, "password": password})
