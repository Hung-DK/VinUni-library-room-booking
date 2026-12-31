"""Register, log in, log out, and decide who may open a page."""

import re
import time
from collections import deque

import mysql.connector
from flask import (Blueprint, abort, current_app, flash, g, redirect,
                   render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import query, user_message

bp = Blueprint("auth", __name__)

MIN_PASSWORD_LENGTH = 8
LOGIN_SECONDS = 12 * 60 * 60        # then everybody has to log in again, also somebody with a copied cookie

# After 5 wrong passwords within a minute, a user has to wait. Otherwise a program could try
# thousands of them. This list is in memory, so it is empty again after a restart of the app.
MAX_WRONG_PASSWORDS, PAUSE_SECONDS = 5, 60
wrong_passwords = deque(maxlen=10_000)      # (who, when)

# Checked when the email is unknown, so that login takes equally long and the
# response time does not show which emails are registered.
DUMMY_HASH = generate_password_hash("no user has this password")


@bp.before_app_request
def load_user():
    """Read the user again on every request, so that a changed role or status
    applies at once. Only the id and the time of the login are stored in the session."""
    g.user = None
    if "user_id" not in session or request.endpoint == "static":
        return
    rows = query("SELECT user_id, full_name, role FROM `User` "
                 "WHERE user_id = %s AND status = 'Active'",
                 (session["user_id"],), account="member")
    if rows and time.time() - session.get("login_at", 0) < LOGIN_SECONDS:
        g.user = rows[0]
    else:
        session.clear()


def check_role(*roles):
    """Allow only these roles. Others get 403; logged-out users go to login.

    Every file with pages calls this in a before_request function. If such a
    function returns something, Flask sends that and does not open the page."""
    if g.user is None:
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
    if g.user["role"] not in roles:
        abort(403)


def password_matches(stored_hash, password):
    """A wrong PASSWORD_KEY gives an empty or damaged hash: a failed login."""
    try:
        return check_password_hash(stored_hash, password)
    except (AttributeError, ValueError):
        return False


def must_wait(who):
    """Were there too many wrong passwords for this user in the last minute?"""
    since = time.monotonic() - PAUSE_SECONDS
    return sum(name == who and when > since for name, when in list(wrong_passwords)) >= MAX_WRONG_PASSWORDS


def start_session(user_id):
    session.clear()     # start a new session, so nothing old is kept
    session["user_id"] = user_id
    session["login_at"] = time.time()


def free_now():
    """For the login page: how many rooms are free now? None if the library is closed, or if
    MySQL does not answer: this number is not worth an error page."""
    from app.rooms import get_settings, mysql_now, opening_hours    # not at the top: rooms.py imports this file
    try:
        now = mysql_now()
        opens, closes = opening_hours(now, get_settings())
        if not opens <= now < closes:
            return None
        return query("SELECT COUNT(*) AS rooms, SUM(room_status = 'Available') AS free FROM vw_room_status_now")[0]
    except mysql.connector.Error:
        return None


def show_login_page():
    return render_template("auth/login.html", free_now=free_now())


def safe_next(address):
    """Where to go after login. Only pages of this site: a slash, then a letter
    or digit. This refuses https://other.site and //other.site."""
    if re.fullmatch(r"/([A-Za-z0-9][\w/?=&%+.:-]*)?", address, re.ASCII):
        return address
    return url_for("home.index")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("home.index"))
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        try:
            rows = query("CALL sp_get_login(%s, %s)",
                         (email, current_app.config["PASSWORD_KEY"]), account="member")
        except mysql.connector.Error as error:
            flash(user_message(error), "danger")
            return show_login_page()

        user = rows[0] if rows else None
        # Count for the user and not for the address: MySQL also finds it with other capital letters
        who = user["user_id"] if user else email.lower()
        if must_wait(who):      # also with the right password, or this would tell which one is right
            flash("Too many wrong passwords. Please wait a minute, then try again.", "danger")
            return show_login_page(), 429
        stored_hash = user["password_hash"] if user else DUMMY_HASH
        password_ok = password_matches(stored_hash, password)
        if user and password_ok and user["status"] == "Active":
            start_session(user["user_id"])
            return redirect(safe_next(request.args.get("next", "/")))
        wrong_passwords.append((who, time.monotonic()))
        # The same message in every case, so it does not show which emails exist
        flash("Wrong email or password.", "danger")
    return show_login_page()


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("home.index"))
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        if not name:
            problem = "Please enter your full name."
        elif len(password) < MIN_PASSWORD_LENGTH:
            problem = f"The password needs at least {MIN_PASSWORD_LENGTH} characters."
        elif password != request.form.get("password_again"):
            problem = "The two passwords are different."
        else:
            try:
                rows = query("CALL sp_register_user(%s, %s, %s, %s)",
                             (name, email, generate_password_hash(password),
                              current_app.config["PASSWORD_KEY"]), account="member")
                start_session(rows[0]["user_id"])
                flash("Your account is ready, and you are logged in.", "success")
                return redirect(url_for("home.index"))
            except mysql.connector.Error as error:
                problem = user_message(error)
        flash(problem, "danger")
    return render_template("auth/register.html", min_length=MIN_PASSWORD_LENGTH)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You are logged out.", "success")
    return redirect(url_for("auth.login"))
