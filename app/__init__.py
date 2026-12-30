"""Create the Flask app: settings, pages, CSRF protection and error pages."""

import mimetypes
import os
from pathlib import Path

from dotenv import dotenv_values
from flask import Flask, render_template, request
from flask_wtf.csrf import CSRFProtect
from werkzeug.exceptions import HTTPException

from app import admin, auth, bookings, home, reports, rooms
from app.db import close_connections, connect

# The settings the app uses. DB_USER and DB_PASSWORD are left out on purpose:
# that account is for setup only, so the app never even reads its password.
SETTINGS = ("SECRET_KEY", "PASSWORD_KEY", "DB_HOST", "DB_NAME",
            "DB_MEMBER_PASSWORD", "DB_LIBRARIAN_PASSWORD", "DB_REPORT_PASSWORD")

# What went wrong, and what the user can do
ERROR_TEXT = {
    400: ("This form has expired", "Go back, reload the page and try again."),
    403: ("Your account cannot open this page", "Some pages are only for librarians, and some only for "
          "students and staff. Maybe you need to log in with another account."),
    404: ("This page does not exist", "Please check the address, or start again from the home page."),
    500: ("Something went wrong", "It is not your fault. Please try again later."),
}


def read_settings(env_file):
    """Read the settings, and refuse to start if one is empty or still the example."""
    # interpolate=False: a $ in a password is just a character
    # Online there is no .env file: the host passes the settings as environment variables.
    values = dotenv_values(env_file, interpolate=False) or os.environ
    missing = [name for name in SETTINGS
               if not values.get(name) or values[name].startswith("change-me")]
    if missing:
        raise RuntimeError(
            f"Set {', '.join(missing)} in {env_file}. To make a value, run: "
            'python -c "import secrets; print(secrets.token_hex(32))"')
    return {name: values[name] for name in SETTINGS}


def show_error(error):
    title, text = ERROR_TEXT.get(error.code, ("This did not work", "Go back and try again."))
    return render_template("error.html", code=error.code, title=title, text=text), error.code


def add_security_headers(response):
    """Tell the browser what our pages may do."""
    # Only load scripts and styles from this site (Bootstrap's icons are data:
    # images), and never show our pages inside a frame of another site.
    response.headers["Content-Security-Policy"] = \
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    # After a logout on a shared computer, Back must not show the old pages.
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


def create_app(env_file=None):
    # Python on Windows reads file types from the registry, where other programs can
    # change them. With a wrong type, the browser refuses our scripts and styles.
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")

    app = Flask(__name__)
    env_file = env_file or os.environ.get("ENV_FILE") or Path(app.root_path).parent / ".env"
    app.config.update(read_settings(env_file))
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      WTF_CSRF_TIME_LIMIT=None)   # a form stays valid until logout

    # Connect once before anybody opens a page. The driver prepares itself during its first
    # connection, and Python crashes if two people need that first connection at the same time.
    # This also shows a wrong password, or a MySQL that is not running, at the start.
    with app.app_context():
        connect("member").close()

    app.register_blueprint(auth.bp)
    app.register_blueprint(home.bp)
    app.register_blueprint(rooms.bp)
    app.register_blueprint(bookings.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(reports.bp)
    CSRFProtect(app)   # every POST needs the token from our own form

    app.after_request(add_security_headers)
    app.teardown_appcontext(close_connections)

    # Also covers unexpected errors: Flask logs them and turns them into a 500.
    app.register_error_handler(HTTPException, show_error)
    return app
