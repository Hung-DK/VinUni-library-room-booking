"""The home page: which rooms are free now, and for how long."""

from flask import Blueprint, g, render_template

from app.auth import login_required
from app.bookings import form_choices, my_bookings, next_free_hour
from app.db import query
from app.rooms import day_plan, get_settings, mysql_now

bp = Blueprint("home", __name__)


@bp.route("/")
@login_required
def index():
    settings, now = get_settings(), mysql_now()
    plan = day_plan(now, settings, now)
    rooms = query("SELECT room_id, room_name, floor, capacity, room_status, busy_until "
                  "FROM vw_room_status_now ORDER BY floor, room_name")
    for room in rooms:
        later = [b["start"] for b in plan["busy"].get(room["room_id"], []) if b["start"] > now]
        room["free_until"] = later[0] if later else None

    choices = form_choices(settings, now)
    current = [] if g.user["role"] == "Librarian" else \
        [booking for booking in my_bookings() if booking["is_current"]]
    return render_template("home.html", rooms=rooms, plan=plan, settings=settings, choices=choices,
                           values=next_free_hour(choices), next_booking=current[0] if current else None)
