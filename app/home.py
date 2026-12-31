"""The home page: which rooms are free now, and for how long? And the calendar of all
rooms: when is each room free on one day, and which rooms are free at one time?"""

from datetime import timedelta

from flask import Blueprint, g, render_template, request

from app.auth import check_role
from app.bookings import QUARTER, active_ban, form_choices, has_booking_left, next_booking, next_hour
from app.db import query
from app.rooms import (AMENITIES, bookable_days, bookings_made, day_plan, get_settings, mysql_now,
                       opening_hours)

bp = Blueprint("home", __name__)

TIMES_SHOWN = 3         # on the card of a room


@bp.before_request
def logged_in_only():
    """Runs before every page in this file."""
    return check_role("Student", "Staff", "Librarian")


@bp.route("/")
def index():
    settings, now = get_settings(), mysql_now()
    choices = form_choices(settings, now)
    plan = day_plan(now, settings, now)
    opens, closes = opening_hours(now, settings)
    length = choices["steps"] * QUARTER
    rooms = query("SELECT r.room_id, r.room_name, r.floor, r.capacity, r.room_status, r.busy_until, "
                  f"{AMENITIES} FROM vw_room_status_now r ORDER BY r.floor, r.room_name")
    for room in rooms:
        bookings = plan["busy"].get(room["room_id"], [])
        room["is_free"] = room["room_status"] == "Available"
        room["free_until"] = next((b["start"] for b in bookings if b["start"] > now), None)
        room["times"] = free_places(bookings, opens, closes, now, closes, length, shortest=length)[:TIMES_SHOWN]
    # The room that can be booked soonest comes first. If two are equal: the one that is free now.
    rooms.sort(key=lambda room: (room["times"][0][0] if room["times"] else closes, not room["is_free"]))
    ban_end, made = active_ban(), bookings_made(bookable_days(settings, now))
    return render_template("home.html", rooms=rooms, plan=plan, settings=settings, choices=choices,
                           values=next_hour(choices, settings),
                           next_booking=None if g.user["role"] == "Librarian" else next_booking(),
                           ban_end=ban_end, made=made,
                           can_book_today=has_booking_left(choices["first_date"], ban_end, made))


# ---------- The calendar ----------

def free_or_booked(bookings, moment, closes):
    """Is a room free at this moment, and until when? bookings are the ones of this
    room on this day, in the order of their start."""
    for booking in bookings:
        if booking["start"] > moment:
            return True, min(booking["start"], closes)
        if booking["end"] > moment:
            return False, booking["end"]
    return True, closes


def free_places(bookings, opens, closes, first, last, length, shortest=timedelta(0)):
    """The free times that we suggest: in every hour one, which starts at the first quarter
    that is free. It ends after length, or when the room is not free any more. With
    shortest, a quarter only counts if the room stays free for this long.
    A booking can start after first and until last."""
    places = {}      # hour -> (start, end)
    start = opens
    while start < closes:
        is_free, until = free_or_booked(bookings, start, closes)
        if is_free and until - start >= shortest and first < start <= last and start.hour not in places:
            places[start.hour] = (start, min(start + length, until))
        start += QUARTER
    return list(places.values())


@bp.route("/calendar")
def calendar():
    settings, now = get_settings(), mysql_now()
    days = bookable_days(settings, now)
    # Anything in the address that is not one of these days means today
    day = next((day for day in days if f"{day:%Y-%m-%d}" == request.args.get("day")), now)
    opens, closes = opening_hours(day, settings)
    midnight = day.replace(hour=0, minute=0, second=0)
    hours = [midnight + timedelta(hours=number) for number in range(24)
             if opens <= midnight + timedelta(hours=number) < closes]
    # Anything that is not one of these hours means all day
    time = next((hour for hour in hours if f"{hour:%H:%M}" == request.args.get("time")), None)

    chosen = (time, min(time + timedelta(hours=1), closes)) if time else None
    plan = day_plan(day, settings, now, chosen, hour_step=1)
    rooms = query("SELECT room_id, room_name, floor, capacity FROM Room "
                  "WHERE status = 'Active' ORDER BY floor, room_name")
    length = form_choices(settings, now)["steps"] * QUARTER
    last = now + timedelta(days=int(settings["max_advance_days"]))
    groups = {"Free": [], "Free for a shorter time": [], "Booked": []} if time else {}      # title -> its rooms
    for room in rooms:
        title, room["place"] = f"Floor {room['floor']}", None      # all day: the booking form suggests a time
        if time:
            bookings = plan["busy"].get(room["room_id"], [])
            is_free, room["until"] = free_or_booked(bookings, time, closes)
            title = "Booked"
            if is_free:
                title = "Free" if room["until"] >= chosen[1] else "Free for a shorter time"
            # The link of the room: the chosen time, or the first free time after it
            places = free_places(bookings, opens, closes, now, last, length)
            room["place"] = next((place for place in places if place[0] >= time), None)
        groups.setdefault(title, []).append(room)
    ban_end, made = active_ban(), bookings_made(days)
    return render_template("calendar.html", rooms=rooms, groups=groups, plan=plan, settings=settings, now=now,
                           days=days, day=day, hours=hours, time=time, opens=opens, closes=closes,
                           ban_end=ban_end, made=made,
                           can_book=has_booking_left(f"{day:%Y-%m-%d}", ban_end, made))
