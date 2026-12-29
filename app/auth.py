"""Register, log in, log out, and decide who may open a page."""

import re
from functools import wraps

import mysql.connector
from flask import (Blueprint, abort, current_app, flash, g, redirect,
                   render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import query, user_message

bp = Blueprint("auth", __name__)

MIN_PASSWORD_LENGTH = 8

# Checked when the email is unknown, so that login takes equally long and the
# response time does not show which emails are registered.
DUMMY_HASH = generate_password_hash("no user has this password")


@bp.before_app_request
def load_user():
    """Read the user again on every request, so that a changed role or status
    applies at once. Only the id is stored in the session."""
    g.user = None
    if "user_id" not in session or request.endpoint == "static":
        return
    rows = query("SELECT user_id, full_name, email, role FROM `User` "
                 "WHERE user_id = %s AND status = 'Active'",
                 (session["user_id"],), account="member")
    if rows:
        g.user = rows[0]
    else:
        session.clear()


def role_required(*roles):
    """Allow only these roles. Others get 403; logged-out users go to login."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


login_required = role_required("Student", "Staff", "Librarian")


def password_matches(stored_hash, password):
    """A wrong PASSWORD_KEY gives an empty or damaged hash: a failed login."""
    try:
        return check_password_hash(stored_hash, password)
    except (AttributeError, ValueError):
        return False


def safe_next(address):
    """Where to go after login. Only pages of this site: a slash, then a letter
    or digit. This refuses https://other.site and //other.site."""
    if re.fullmatch(r"/([A-Za-z0-9][\w/?=&%+.:-]*)?", address, re.ASCII):
        return address
    return url_for("auth.home")


@bp.route("/")
@login_required
def home():
    return render_template("home.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("auth.home"))
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        try:
            rows = query("CALL sp_get_login(%s, %s)",
                         (email, current_app.config["PASSWORD_KEY"]), account="member")
        except mysql.connector.Error as error:
            flash(user_message(error), "danger")
            return render_template("auth/login.html")

        user = rows[0] if rows else None
        stored_hash = user["password_hash"] if user else DUMMY_HASH
        password_ok = password_matches(stored_hash, password)
        if user and password_ok and user["status"] == "Active":
            session.clear()     # start a new session, so nothing old is kept
            session["user_id"] = user["user_id"]
            return redirect(safe_next(request.args.get("next", "/")))
        # The same message in every case, so it does not show which emails exist
        flash("Wrong email or password.", "danger")
    return render_template("auth/login.html")


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("auth.home"))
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
                query("CALL sp_register_user(%s, %s, %s, %s)",
                      (name, email, generate_password_hash(password),
                       current_app.config["PASSWORD_KEY"]), account="member")
                flash("Your account is ready. Please log in.", "success")
                return redirect(url_for("auth.login"))
            except mysql.connector.Error as error:
                problem = user_message(error)
        flash(problem, "danger")
    return render_template("auth/register.html", min_length=MIN_PASSWORD_LENGTH)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You are logged out.", "success")
    return redirect(url_for("auth.login"))
