"""The home page: which rooms are free right now."""

from flask import Blueprint, render_template

from app.auth import login_required
from app.db import query

bp = Blueprint("home", __name__)


@bp.route("/")
@login_required
def index():
    rooms = query("SELECT room_name, floor, capacity, room_status, busy_until "
                  "FROM vw_room_status_now ORDER BY room_name")
    return render_template("home.html", rooms=rooms)
