"""Shared test setup. The tests use their own database, library_test.

Create test.env first (a copy of .env with DB_NAME=library_test), then run:
    ENV_FILE=test.env ./database/reset_db.sh
    .venv/Scripts/python -m pytest        (macOS / Linux: .venv/bin/python)
"""

import re
import uuid
from pathlib import Path

import mysql.connector
import pytest
from dotenv import dotenv_values

from app import create_app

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


@pytest.fixture
def admin_sql():
    """Run SQL as lib_admin, to prepare data that a test needs."""
    env = dotenv_values(TEST_ENV, interpolate=False)
    connection = mysql.connector.connect(
        host=env["DB_HOST"], database=env["DB_NAME"], user="lib_admin",
        password=env["DB_ADMIN_PASSWORD"], autocommit=True, time_zone="+07:00")
    cursor = connection.cursor(dictionary=True)

    def run(sql, values=()):
        cursor.execute(sql, values)
        return cursor.fetchall() if cursor.with_rows else []

    yield run
    connection.close()


def new_email():
    return f"test.{uuid.uuid4().hex[:12]}@vinuni.edu.vn"


def post(client, url, data=None):
    """Send a form the way a browser does, with the CSRF token of a page."""
    page = client.get("/login", follow_redirects=True).text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    return client.post(url, data={**(data or {}), "csrf_token": token})


def log_in(client, email, password=PASSWORD, url="/login"):
    return post(client, url, {"email": email, "password": password})
