"""Registration, login, logout and access control."""

import mimetypes
import re
import time

import mysql.connector
import pytest
from conftest import PASSWORD, TEST_ENV, log_in, new_email, post

import online
from app import SETTINGS, auth, create_app
from app.auth import password_matches
from app.db import connect

STUDENT = "student.demo@vinuni.edu.vn"
STAFF = "staff.demo@vinuni.edu.vn"
LIBRARIAN = "librarian.demo@vinuni.edu.vn"
FAILED = "Wrong email or password."
WAIT = "Too many wrong passwords. Please wait a minute"


def register(client, email, name="Test User", password=PASSWORD, again=PASSWORD):
    return post(client, "/register", {"full_name": name, "email": email,
                                      "password": password, "password_again": again})


@pytest.fixture
def new_user(app):
    """The email of a newly registered student. Registering also logs in, so it uses another browser."""
    email = new_email()
    assert register(app.test_client(), email).location == "/"
    return email


# ---------- Login ----------

@pytest.mark.parametrize("email, name", [
    (STUDENT, "Demo Student (Student)"), (STAFF, "Demo Staff (Staff)"),
    (LIBRARIAN, "Demo Librarian (Librarian)")])
def test_demo_accounts_log_in(client, email, name):
    assert log_in(client, email).location == "/"
    assert name in client.get("/").text


@pytest.mark.parametrize("email, password", [
    (STUDENT, "wrong password"),
    (STUDENT, ""),
    ("nobody@vinuni.edu.vn", PASSWORD),
    ("nobody@vinuni.edu.vn", "no user has this password"),
    ("", ""),
    ("' OR '1'='1", PASSWORD),
    (f"{STUDENT}' -- ", "x"),
])
def test_failed_logins_look_the_same(client, email, password):
    response = log_in(client, email, password)
    assert response.status_code == 200 and FAILED in response.text
    assert client.get("/").status_code == 302


def test_after_a_wrong_password_only_the_password_is_missing(client):
    def field_with_the_keyboard(page):
        return re.findall(r'<input [^>]*id="(\w+)"[^>]*autofocus', page)
    assert field_with_the_keyboard(client.get("/login").text) == ["email"]
    page = log_in(client, STUDENT, "wrong password").text
    assert f'value="{STUDENT}"' in page and field_with_the_keyboard(page) == ["password"]


def test_after_five_wrong_passwords_a_user_has_to_wait(app, new_user, monkeypatch):
    """Every try can come from another browser, and the address can be written in another way."""
    clock = [1000.0]
    monkeypatch.setattr("app.auth.time.monotonic", lambda: clock[0])

    def answer(email, password="wrong password"):
        return log_in(app.test_client(), email, password)
    for email in (new_user, new_user.upper(), new_user, new_user.replace("e", "é"), new_user):
        assert FAILED in answer(email).text
    # Also with the right password, or a program would notice when it has found it
    refused = answer(new_user, PASSWORD)
    assert refused.status_code == 429 and WAIT in refused.text and FAILED not in refused.text
    assert answer(STUDENT, PASSWORD).location == "/", "nobody else has to wait"
    clock[0] += auth.PAUSE_SECONDS - 1
    assert WAIT in answer(new_user, PASSWORD).text
    clock[0] += 2
    assert answer(new_user, PASSWORD).location == "/"


def test_waiting_does_not_show_who_is_registered(app):
    for email in ("nobody@vinuni.edu.vn", ""):
        texts = [log_in(app.test_client(), email, "wrong password").text for _ in range(6)]
        assert [WAIT in text for text in texts] == [False] * 5 + [True]


def test_a_login_ends_after_twelve_hours(app, client, monkeypatch):
    """Also a copy of the login cookie is worthless then."""
    log_in(client, STUDENT)
    now = time.time()
    monkeypatch.setattr("app.auth.time.time", lambda: now + 12 * 3600 - 60)
    assert client.get("/").status_code == 200       # opening pages does not make it longer
    monkeypatch.setattr("app.auth.time.time", lambda: now + 12 * 3600 + 60)
    assert client.get("/").location == "/login?next=/"
    # A cookie from before this rule does not say when the login was
    with client.session_transaction() as cookie:
        cookie["user_id"] = 1
    assert client.get("/").location == "/login?next=/"


def test_login_page_says_how_many_rooms_are_free(client, make_user, open_all_day, open_from):
    text = "rooms are free right now"
    home = make_user().client.get("/").text
    number = re.search(rf"\d+ of \d+ {text}", home).group()
    assert number in client.get("/login").text
    open_from("00:00", "00:01")
    assert text not in client.get("/login").text, "the library is closed"


def test_a_shared_link_has_a_text_and_a_picture(client):
    page = client.get("/login", base_url="https://rooms.example").text
    tags = dict(re.findall(r'<meta (?:name|property)="([\w:]+)" content="([^"]+)">', page))
    assert tags["og:title"] and tags["og:description"] == tags["description"]
    assert tags["og:image"] == "https://rooms.example/static/img/preview.png"
    assert client.get("/static/img/preview.png").status_code == 200


@pytest.mark.parametrize("url", ["/login", "/register"])
def test_show_password_is_hidden_until_the_script_runs(client, url):
    assert '<label class="tick mb-2" id="show-password" hidden>' in client.get(url).text


def test_very_long_email_is_refused_politely(client):
    assert "too long" in log_in(client, "a" * 400).text


def test_inactive_user_cannot_log_in(client, new_user, admin_sql):
    admin_sql("UPDATE `User` SET status = 'Inactive' WHERE email = %s", (new_user,))
    assert FAILED in log_in(client, new_user).text


def test_deactivated_user_is_logged_out_at_once(client, new_user, admin_sql):
    log_in(client, new_user)
    assert client.get("/").status_code == 200
    admin_sql("UPDATE `User` SET status = 'Inactive' WHERE email = %s", (new_user,))
    assert client.get("/").location.startswith("/login")


def test_new_role_applies_at_once(client, new_user, admin_sql):
    log_in(client, new_user)
    assert client.get("/admin/").status_code == 403
    admin_sql("UPDATE `User` SET role = 'Librarian' WHERE email = %s", (new_user,))
    assert client.get("/admin/").status_code == 200


def test_damaged_password_in_the_database(client, new_user, admin_sql):
    admin_sql("UPDATE `User` SET password_hash = 'damaged' WHERE email = %s", (new_user,))
    assert FAILED in log_in(client, new_user).text


@pytest.mark.parametrize("stored_hash", [None, "", "abc", "a$b$c", "scrypt:x:y:z$salt$00"])
def test_damaged_hash_never_matches(stored_hash):
    assert password_matches(stored_hash, PASSWORD) is False


def test_login_starts_a_new_session(client):
    with client.session_transaction() as session:
        session["left_over"] = "from before"
    log_in(client, STUDENT)
    with client.session_transaction() as session:
        assert "left_over" not in session and "user_id" in session


@pytest.mark.parametrize("address, goes_to", [
    ("/admin/", "/admin/"),
    ("/search?date=2026-12-30%26start=10:00", "/search?date=2026-12-30&start=10:00"),
    ("https://example.com", "/"),
    ("//example.com", "/"),
    ("/%5Cexample.com", "/"),
    ("/%09/example.com", "/"),
    ("javascript:alert(1)", "/"),
])
def test_login_never_leaves_the_site(client, address, goes_to):
    assert log_in(client, STUDENT, url=f"/login?next={address}").location == goes_to


# ---------- A new password ----------

def change_password(client, old, new, again=None):
    return post(client, "/account", {"old_password": old, "password": new, "password_again": again or new})


@pytest.mark.parametrize("email", [STUDENT, LIBRARIAN])
def test_change_your_own_password(app, client, email):
    log_in(client, email)
    page = client.get("/account").text
    assert "My account" in page and email in page
    try:
        assert change_password(client, PASSWORD, "a better one").location == "/account"
        assert "Your password is changed." in client.get("/account").text
        assert FAILED in log_in(app.test_client(), email).text
        assert log_in(app.test_client(), email, "a better one").location == "/"
    finally:
        assert change_password(client, "a better one", PASSWORD).location == "/account"


@pytest.mark.parametrize("old, new, again, problem", [
    ("wrong password", "a better one", None, "This is not your password"),
    ("", "a better one", None, "This is not your password"),
    (PASSWORD, "short", None, "at least 8 characters"),
    (PASSWORD, "a better one", "another one", "two passwords are different")])
def test_a_refused_new_password_changes_nothing(app, client, new_user, old, new, again, problem):
    log_in(client, new_user)
    assert problem in change_password(client, old, new, again).text
    assert log_in(app.test_client(), new_user).location == "/"


def test_the_old_password_cannot_be_guessed_there_either(app, client, new_user):
    log_in(client, new_user)
    for _ in range(5):
        assert "This is not your password" in change_password(client, "guess", "a better one").text
    assert WAIT in change_password(client, PASSWORD, "a better one").text
    assert WAIT in log_in(app.test_client(), new_user).text


def test_the_account_page_needs_a_login(client):
    assert client.get("/account").location == "/login?next=/account"


def test_same_passwords_are_stored_differently(client, new_user, admin_sql):
    """Also after a change, because every new password gets a new random IV."""
    read = "SELECT password_hash, password_iv FROM `User` WHERE email = %s"
    before = admin_sql(read, (new_user,))[0]
    log_in(client, new_user)
    change_password(client, PASSWORD, PASSWORD)
    after = admin_sql(read, (new_user,))[0]
    assert before["password_iv"] != after["password_iv"] and before["password_hash"] != after["password_hash"]


# ---------- Registration ----------

def test_registering_also_logs_in(client):
    assert register(client, new_email(), name="Ngo Thi Mai").location == "/"
    page = client.get("/").text
    assert "Your account is ready, and you are logged in." in page and "Hello, Ngo Thi Mai" in page


def test_register_then_log_in(client, new_user, admin_sql):
    row = admin_sql("SELECT role, status, password_hash FROM `User` WHERE email = %s", (new_user,))[0]
    assert (row["role"], row["status"]) == ("Student", "Active")
    assert PASSWORD.encode() not in bytes(row["password_hash"])
    assert b"scrypt" not in bytes(row["password_hash"])     # the hash is encrypted
    assert log_in(client, new_user).location == "/"


def test_new_users_are_always_students(client, admin_sql):
    email = new_email()
    post(client, "/register", {"full_name": "Test User", "email": email, "password": PASSWORD,
                               "password_again": PASSWORD, "role": "Librarian"})
    assert admin_sql("SELECT role FROM `User` WHERE email = %s", (email,))[0]["role"] == "Student"


@pytest.mark.parametrize("change, message", [
    ({"email": "someone@gmail.com"}, "VinUni email address"),
    ({"email": "@vinuni.edu.vn"}, "VinUni email address"),
    ({"email": STUDENT}, "already registered"),
    ({"email": STUDENT.upper()}, "already registered"),
    ({"name": "   "}, "full name"),
    ({"name": "x" * 101}, "too long"),
    ({"password": "short", "again": "short"}, "at least 8 characters"),
    ({"again": "something else"}, "passwords are different"),
])
def test_registration_refused(client, change, message):
    response = register(client, **{"email": new_email(), **change})
    assert response.status_code == 200 and message in response.text


def test_names_are_escaped(client):
    email = new_email()
    register(client, email, name="<script>alert(1)</script>")
    log_in(client, email)
    page = client.get("/").text
    assert "<script>alert(1)" not in page and "&lt;script&gt;alert(1)" in page


# ---------- Access control ----------

@pytest.mark.parametrize("email, status", [(STUDENT, 403), (STAFF, 403), (LIBRARIAN, 200)])
def test_only_librarians_open_librarian_pages(client, email, status):
    log_in(client, email)
    assert client.get("/admin/").status_code == status


def test_logged_out_users_go_to_login(app, client):
    assert client.get("/").location == "/login?next=/"
    assert client.get("/admin/?person=an").location == "/login?next=/admin/?person%3Dan"
    # Every address of the app, found automatically, so a new page is tested too
    rules = [rule for rule in app.url_map.iter_rules() if not rule.endpoint.startswith(("auth.", "static"))]
    assert len(rules) >= 30
    for rule in rules:
        address = re.sub(r"<int:\w+>", "1", rule.rule)
        for method in rule.methods & {"GET", "POST"}:
            reply = client.get(address) if method == "GET" else post(client, address)
            assert (reply.location or "").startswith("/login?next="), (method, address)


def test_logout(client):
    log_in(client, STUDENT)
    assert client.get("/logout").status_code == 405     # a link cannot log a user out
    assert post(client, "/logout").location == "/login"
    assert client.get("/").status_code == 302


@pytest.mark.parametrize("url", ["/login", "/register", "/logout"])
def test_post_without_csrf_token_is_refused(client, url):
    response = client.post(url, data={"email": STUDENT, "password": PASSWORD})
    assert response.status_code == 400 and "form has expired" in response.text


def test_session_cookie_is_protected(client):
    cookie = log_in(client, STUDENT).headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_browser_keeps_no_copy_of_pages(client):
    log_in(client, STUDENT)
    assert client.get("/").headers["Cache-Control"] == "no-store"
    assert client.get("/static/style.css").headers["Cache-Control"] != "no-store"


def test_only_our_own_scripts_may_run(client):
    headers = client.get("/login").headers
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_scripts_and_styles_have_the_right_type():
    """Also on a Windows computer with other types in the registry."""
    for ending in (".js", ".css"):
        mimetypes.add_type("text/plain", ending)
    client = create_app(TEST_ENV).test_client()
    assert client.get("/static/app.js").mimetype == "text/javascript"
    assert client.get("/static/style.css").mimetype == "text/css"


def test_every_file_that_a_page_needs_exists(client):
    files = re.findall(r'(?:src|href)="(/static/[^"#]+)"', client.get("/login").text)
    assert "/static/img/tab-icon.svg" in files and "/static/app.js" in files
    assert [client.get(file).status_code for file in files] == [200] * len(files)


@pytest.mark.parametrize("url, code, title", [
    ("/no-such-page", 404, "This page does not exist"),
    ("/admin/", 403, "Your account cannot open this page"),
    ("/logout", 405, "This did not work"),
])
def test_error_pages_say_what_went_wrong(client, url, code, title):
    log_in(client, STUDENT)
    response = client.get(url)
    assert response.status_code == code
    assert f"<title>{title} ·" in response.text and f"<h1>{title}</h1>" in response.text


# ---------- Settings and errors ----------

@pytest.fixture
def start_with(app, tmp_path):
    """Start another copy of the app in which one setting is different."""
    def start(name, value):
        settings = {key: app.config[key] for key in SETTINGS} | {name: value}
        env_file = tmp_path / "other.env"
        env_file.write_text("".join(f"{key}={text}\n" for key, text in settings.items()))
        return create_app(env_file)
    return start


@pytest.mark.parametrize("name", ["PASSWORD_KEY", "SECRET_KEY", "DB_MEMBER_PASSWORD"])
@pytest.mark.parametrize("value", ["", "change-me"])
def test_app_refuses_to_start_without_a_setting(start_with, name, value):
    with pytest.raises(RuntimeError, match=name):
        start_with(name, value)


def test_app_connects_before_the_first_page(start_with):
    """Two first connections at the same time crash the driver. So the app makes the first one
    when it starts. That is why a wrong password stops it there."""
    with pytest.raises(mysql.connector.Error, match="Access denied"):
        start_with("DB_MEMBER_PASSWORD", "wrong")


def test_a_page_shares_its_connections_and_closes_them(make_user, monkeypatch):
    """Opening a connection is the slow part, above all online: about 60 to 100 ms. The report page
    has 13 queries. Only a procedure, like the search for free rooms, gets its own connection."""
    student, librarian, opened = make_user(), make_user("Librarian"), []

    def connect_and_remember(account):
        connection = connect(account)
        opened.append((account, connection))
        return connection
    monkeypatch.setattr("app.db.connect", connect_and_remember)

    for user, url, code, accounts in [
            (student, "/bookings", 200, ["member"]),
            (student, "/bookings/999999999", 404, ["member"]),
            (student, "/search?date=2030-01-01&start=10:00&end=11:00", 200, ["member", "member"]),
            (librarian, "/admin/reports/", 200, ["librarian", "member", "report"])]:
        opened.clear()
        assert user.client.get(url).status_code == code
        assert sorted(account for account, _ in opened) == accounts
        assert not any(connection.is_connected() for _, connection in opened)


def test_app_reads_the_settings_of_the_host_when_there_is_no_env_file(app, monkeypatch, tmp_path):
    for name in SETTINGS:
        monkeypatch.setenv(name, app.config[name])
    other = create_app(tmp_path / "no-such.env")
    assert other.config["DB_NAME"] == app.config["DB_NAME"]
    assert other.test_client().get("/login").status_code == 200


def test_env_file_wins_over_the_settings_of_the_host(monkeypatch):
    """So the tests can never reach another database because of a variable in the terminal."""
    monkeypatch.setenv("DB_NAME", "library_room_booking")
    assert create_app(TEST_ENV).config["DB_NAME"].endswith("_test")


def test_online_version_protects_the_login_and_stays_out_of_search_engines(monkeypatch):
    monkeypatch.setenv("ENV_FILE", str(TEST_ENV))
    response = online.create_online_app().test_client().get("/login", base_url="https://localhost")
    assert response.headers["X-Robots-Tag"] == "noindex"
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"      # only https
    cookie = response.headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_online_version_waits_until_mysql_is_ready(app, monkeypatch):
    answers = [mysql.connector.Error("Can't connect"), mysql.connector.Error("Can't connect"), app]

    def answer():
        if isinstance(answers[0], Exception):
            raise answers.pop(0)
        return answers[0]
    monkeypatch.setattr("online.create_app", answer)
    monkeypatch.setattr("online.time.sleep", lambda seconds: None)
    assert online.create_app_when_mysql_is_ready() is app and answers == [app]


def test_app_does_not_read_the_setup_account(app):
    assert "DB_USER" not in app.config and "DB_PASSWORD" not in app.config


def test_database_error_shows_no_details(client, monkeypatch, app):
    monkeypatch.setitem(app.config, "DB_NAME", "no_such_database")
    page = client.get("/login").text    # needs no database
    token = page.split('name="csrf_token" value="')[1].split('"')[0]
    response = client.post("/login", data={"email": STUDENT, "password": PASSWORD, "csrf_token": token})
    assert response.status_code == 500 and "Something went wrong" in response.text
    assert "no_such_database" not in response.text and "lib_member" not in response.text
