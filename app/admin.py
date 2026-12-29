"""Librarian pages."""

from flask import Blueprint, render_template

from app.auth import role_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
@role_required("Librarian")
def librarians_only():
    """Runs before every page in this file, so no page can be left open by mistake."""


@bp.route("/")
def index():
    return render_template("admin/index.html")
