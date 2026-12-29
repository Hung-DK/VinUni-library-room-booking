"""The home page: which rooms are free now and for how long, or on another day."""

from flask import Blueprint, g, render_template, request

from app.auth import login_required
from app.bookings import active_ban, form_choices, my_bookings, next_hour
from app.db import query
from app.rooms import (bookable_days, bookings_made, day_plan, get_settings, minutes_of,
                       mysql_now, to_minutes)

bp = Blueprint("home", __name__)


def free_minutes(bookings, settings):
    """How long a room is free on one day: the opening hours minus its bookings."""
    opens, closes = to_minutes(settings["open_time"]), to_minutes(settings["close_time"])
    free = closes - opens
    for booking in bookings:
        start, end = minutes_of(booking["start"]), minutes_of(booking["end"])
        # A booking can reach outside the opening hours, if these were changed later
        free -= max(min(end, closes) - max(start, opens), 0)
    return free


@bp.route("/")
@login_required
def index():
    settings, now = get_settings(), mysql_now()
    choices = form_choices(settings, now)
    days = bookable_days(settings, now)
    # Anything in the address that is not one of these days means today
    day = next((day for day in days if f"{day:%Y-%m-%d}" == request.args.get("day")), now)

    plan = day_plan(day, settings, now)
    rooms = query("SELECT room_id, room_name, floor, capacity, room_status, busy_until "
                  "FROM vw_room_status_now ORDER BY floor, room_name")
    for room in rooms:
        bookings = plan["busy"].get(room["room_id"], [])
        later = [b["start"] for b in bookings if b["start"] > now]
        room["free_until"] = later[0] if later else None
        room["free_minutes"] = free_minutes(bookings, settings)

    current = [] if g.user["role"] == "Librarian" else \
        [booking for booking in my_bookings() if booking["is_current"]]
    return render_template("home.html", rooms=rooms, plan=plan, settings=settings, choices=choices,
                           days=days, day=day, is_today=day == now,
                           open_minutes=free_minutes([], settings),
                           # Suggest a time on the chosen day
                           values=next_hour({**choices, "now": day}),
                           next_booking=current[0] if current else None,
                           ban_end=active_ban(), made=bookings_made(days))
