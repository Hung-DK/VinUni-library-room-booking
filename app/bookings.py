"""Search for rooms, book, change and cancel bookings, check in and out.

There are no booking rules here. The stored procedures check them, and the
pages show the procedures' messages.
"""

import json
from datetime import datetime, timedelta

import mysql.connector
from flask import (Blueprint, Response, abort, flash, g, redirect,
                   render_template, request, url_for)
from werkzeug.datastructures import CombinedMultiDict, MultiDict

from app import ics
from app.auth import role_required
from app.db import query, user_message
from app.rooms import day_plan, get_settings, mysql_now, to_minutes, week_plan

bp = Blueprint("bookings", __name__)

# What the search results may be sorted by. Anything else means room_name.
SORT_COLUMNS = {"room_name": "Name", "floor": "Floor", "capacity": "Size"}

PAST_BOOKINGS_SHOWN = 20
PEOPLE_SHOWN = 8

QUARTER, DAY = timedelta(minutes=15), timedelta(days=1)


class FormError(Exception):
    """A form value that cannot be sent to MySQL. The text is for the user."""


@bp.before_request
@role_required("Student", "Staff")
def members_only():
    """Runs before every page in this file. Librarians cannot book rooms."""


# ---------- Reading and preparing forms ----------

def form_choices(settings, now):
    """The dates and times a form offers. They follow the settings and
    MySQL's clock, so nothing changes here when a librarian changes a rule."""
    times = [f"{minute // 60:02}:{minute % 60:02}" for minute in
             range(to_minutes(settings["open_time"]), to_minutes(settings["close_time"]) + 1, 15)]
    last_day = now + timedelta(days=int(settings["max_advance_days"]))
    return {"times": times, "now": now, "first_date": f"{now:%Y-%m-%d}",
            "last_date": f"{last_day:%Y-%m-%d}"}


def next_hour(choices):
    """Suggest the next possible start today, or tomorrow morning, for one hour."""
    times, now = choices["times"], choices["now"]
    later_today = [time for time in times[:-1] if time > f"{now:%H:%M}"]
    date = now if later_today else now + timedelta(days=1)
    start = later_today[0] if later_today else times[0]
    end = times[min(times.index(start) + 4, len(times) - 1)]
    return {"date": f"{date:%Y-%m-%d}", "start": start, "end": end}


def first_free_hour(week, times, date=None):
    """Suggest the first hour in which this room is free, on this date if there
    is one. None if there is no such hour."""
    for day in week["days"]:
        if date and date != f"{day['date']:%Y-%m-%d}":
            continue
        taken = [block for block in day["blocks"] if block["kind"] != "mine"]
        for start, end in zip(times, times[4:]):      # 4 steps of 15 minutes later
            if all(block["end"] <= to_minutes(start) or block["start"] >= to_minutes(end)
                   for block in taken):
                return {"date": f"{day['date']:%Y-%m-%d}", "start": start, "end": end}
    return None


def read_times(values):
    """The start and end of a form as two datetimes."""
    try:
        return [datetime.strptime(f"{values.get('date')} {values.get(name)}", "%Y-%m-%d %H:%M")
                for name in ("start", "end")]
    except ValueError:
        raise FormError("Please choose a date, a start time and an end time.")


def member_ids(text):
    """Turn email addresses, separated by spaces or line breaks, into user ids."""
    emails = text.replace(",", " ").split()
    rows = query("SELECT j.email, u.user_id "
                 "FROM JSON_TABLE(%s, '$[*]' COLUMNS (email TEXT PATH '$')) AS j "
                 "LEFT JOIN `User` u ON u.email = j.email", (json.dumps(emails),))
    unknown = [row["email"] for row in rows if row["user_id"] is None]
    if unknown:
        raise FormError(f"Not registered: {', '.join(unknown)}")
    return [row["user_id"] for row in rows]


def active_ban():
    """The end of the user's current ban, or None."""
    rows = query("SELECT end_date FROM Ban WHERE user_id = %s "
                 "AND start_date <= NOW() AND end_date > NOW()", (g.user["user_id"],))
    return rows[0]["end_date"] if rows else None


def booked_with_before():
    """The people this user added to their own bookings, the most frequent first.
    Someone else who added this user is not in the list."""
    return query("""
        SELECT u.full_name, u.email
        FROM Booking b
        JOIN Booking_Member m ON m.booking_id = b.booking_id
        JOIN `User` u ON u.user_id = m.user_id
        WHERE b.user_id = %s AND u.status = 'Active'
        GROUP BY u.user_id
        ORDER BY COUNT(*) DESC, MAX(b.start_time) DESC, u.full_name
        LIMIT %s""", (g.user["user_id"], PEOPLE_SHOWN))


def bookings_made(days, booking_id=0):
    """How much of the booking limits has the user used? One row for each day:
    day, monday, sunday, in_day and in_week (the bookings made on that day and
    in that week), day_full and week_full. booking_id is not counted: it is the
    booking that is being edited.

    This only informs the user: sp_check_booking_rules decides, with the same function.
    """
    user_id = g.user["user_id"]
    return query("""
        WITH days AS (
            SELECT day, day - INTERVAL WEEKDAY(day) DAY AS monday
            FROM JSON_TABLE(%s, '$[*]' COLUMNS (day DATE PATH '$')) AS j
        ), made AS (
            SELECT day, monday, monday + INTERVAL 6 DAY AS sunday,
                   fn_bookings_made(%s, day, 1, %s) AS in_day,
                   fn_bookings_made(%s, monday, 7, %s) AS in_week
            FROM days
        )
        SELECT made.*,
               in_day >= (SELECT setting_value FROM System_Setting
                          WHERE setting_key = 'max_bookings_per_day') AS day_full,
               in_week >= (SELECT setting_value FROM System_Setting
                           WHERE setting_key = 'max_bookings_per_week') AS week_full
        FROM made ORDER BY day""",
        (json.dumps([f"{day:%Y-%m-%d}" for day in days]), user_id, booking_id, user_id, booking_id))


# ---------- Search ----------

def find_rooms(start, end, people, amenity_ids):
    return query("CALL sp_search_rooms(%s, %s, %s, %s)",
                 (start, end, people, json.dumps(amenity_ids)))


def other_times(start, end, people, amenity_ids, step, tries, enough):
    """Move the time by step, again and again, until there are enough times
    with a free room. The procedure decides: a time it refuses is left out."""
    found = []
    for number in range(1, tries + 1):
        moved = {"start": start + number * step, "end": end + number * step}
        try:
            rooms = find_rooms(moved["start"], moved["end"], people, amenity_ids)
        except mysql.connector.Error as error:
            if error.errno != 1644:
                raise
            continue    # for example closed, in the past or too far ahead
        if rooms:
            found.append({**moved, "free": len(rooms)})
            if len(found) == enough:
                break
    return found


def nearest_times(*wanted):
    """For a search that finds nothing: the nearest earlier and later time, up to
    3 hours away, and the same time on the next days."""
    return (other_times(*wanted, step=-QUARTER, tries=12, enough=1)
            + other_times(*wanted, step=QUARTER, tries=12, enough=1)
            + other_times(*wanted, step=DAY, tries=7, enough=3))


@bp.route("/search")
def search():
    settings, now = get_settings(), mysql_now()
    choices = form_choices(settings, now)
    values = request.args if "date" in request.args else next_hour(choices)
    amenity_ids = request.args.getlist("amenity", type=int)
    sort = request.args.get("sort")
    if sort not in SORT_COLUMNS:
        sort = "room_name"

    rooms = plan = None    # None: no search yet. An empty list: nothing found.
    nearest = []
    if "date" in request.args:
        try:
            start, end = read_times(values)
            wanted = start, end, request.args.get("people", 1, type=int), amenity_ids
            rooms = find_rooms(*wanted)
            rooms.sort(key=lambda room: room[sort])
            plan = day_plan(start, settings, now, chosen=(start, end))
            if not rooms:
                nearest = nearest_times(*wanted)
        except FormError as problem:
            flash(str(problem), "danger")
        except mysql.connector.Error as error:
            flash(user_message(error), "danger")

    amenities = query("SELECT amenity_id, amenity_name FROM Amenity ORDER BY amenity_name")
    return render_template("bookings/search.html", choices=choices, values=values, rooms=rooms, plan=plan,
                           nearest=nearest, amenities=amenities, amenity_ids=amenity_ids, sort=sort,
                           sort_columns=SORT_COLUMNS, settings=settings, ban_end=active_ban())


# ---------- Book, edit, cancel ----------

def save_booking(sql, first_values):
    """Send the booking form to a procedure. If it is refused, show why."""
    form = request.form
    try:
        start, end = read_times(form)
        members = member_ids(form.get("members", ""))
        # MySQL refuses a purpose of only spaces, but not of tabs or line breaks
        purpose = form.get("purpose", "").strip()
        query(sql, first_values + (form.get("room_id", type=int), start, end,
                                   purpose, json.dumps(members)))
        return True
    except FormError as problem:
        flash(str(problem), "danger")
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
    return False


def show_booking_form(title, values, booking=None, back_url=None):
    """booking and back_url are only for editing: the booking as it is now,
    and the page to return to."""
    settings, now = get_settings(), mysql_now()
    choices = form_choices(settings, now)
    # When editing, the room is shown even if it was closed after the booking
    rooms = query("SELECT room_id, room_name, floor, capacity FROM Room "
                  "WHERE status = 'Active' OR room_id = %s ORDER BY room_name",
                  (booking["room_id"] if booking else 0,))
    room_id, week, suggestion = values.get("room_id", type=int), None, None
    if room_id in [room["room_id"] for room in rooms]:
        week = week_plan(room_id, settings, now, booking["booking_id"] if booking else 0)
        suggestion = first_free_hour(week, choices["times"], values.get("date"))
    # Suggest a time for what the link or form did not fill in
    values = CombinedMultiDict([values, MultiDict(suggestion or next_hour(choices))])
    made = []       # how much of the limits is used. Librarians have no limits.
    if g.user["role"] != "Librarian":
        days = [now + timedelta(days=number) for number in range(int(settings["max_advance_days"]) + 1)]
        made = bookings_made(days, booking["booking_id"] if booking else 0)
    return render_template("bookings/form.html", title=title, values=values, rooms=rooms, week=week,
                           settings=settings, choices=choices, booking=booking, back_url=back_url,
                           people=booked_with_before(), made=made)


def booking_values(booking):
    """The values for the booking form that describe this booking."""
    members = find_members(booking["booking_id"])
    return MultiDict({
        "room_id": booking["room_id"], "date": f"{booking['start_time']:%Y-%m-%d}",
        "start": f"{booking['start_time']:%H:%M}", "end": f"{booking['end_time']:%H:%M}",
        "purpose": booking["purpose"], "members": "\n".join(row["email"] for row in members)})


def next_same_weekday(start, now, days_ahead):
    """When to suggest the time of an old booking again: on the next same weekday.

    If that is more than days_ahead away, it cannot be booked yet. Then it is
    the first day on which this time is not over: today or tomorrow.
    """
    first = now.replace(hour=start.hour, minute=start.minute, second=0)
    if first <= now:
        first += timedelta(days=1)
    same_weekday = first + timedelta(days=(start.weekday() - first.weekday()) % 7)
    return same_weekday if same_weekday <= now + timedelta(days=days_ahead) else first


def book_again(booking):
    """The form for a new booking, filled in like an old one. It books nothing yet."""
    values = booking_values(booking)
    date = next_same_weekday(booking["start_time"], mysql_now(), int(get_settings()["max_advance_days"]))
    values["date"] = f"{date:%Y-%m-%d}"
    if booking["room_status"] != "Active":
        flash(f"{booking['room_name']} cannot be booked at the moment. Please choose another room.", "warning")
        values["room_id"] = ""
    return show_booking_form("Book a room", values)


@bp.route("/bookings/new", methods=["GET", "POST"])
def new():
    if request.method == "GET":
        if "again" in request.args:
            return book_again(own_booking(request.args.get("again", type=int)))
        return show_booking_form("Book a room", request.args)
    if save_booking("CALL sp_create_booking(%s, %s, %s, %s, %s, %s)", (g.user["user_id"],)):
        flash("Your room is booked.", "success")
        return redirect(url_for("bookings.index"))
    return show_booking_form("Book a room", request.form)


def find_booking(booking_id):
    """One booking with its room and creator, or 404."""
    rows = query("""
        SELECT b.booking_id, b.user_id, b.room_id, r.room_name, r.floor, r.status AS room_status,
               b.start_time, b.end_time, b.purpose, b.status, b.created_at,
               c.full_name AS creator, c.email AS creator_email,
               b.status = 'Confirmed' AND b.start_time > NOW() AS can_change,
               b.start_time < NOW() + INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'late_cancel_minutes') MINUTE AS is_late
        FROM Booking b
        JOIN Room r ON r.room_id = b.room_id
        JOIN `User` c ON c.user_id = b.user_id
        WHERE b.booking_id = %s""", (booking_id,))
    return rows[0] if rows else abort(404)


def find_members(booking_id):
    """The other people in a booking. One row per person, not GROUP_CONCAT:
    that cuts a long list off after 1,024 characters."""
    return query("SELECT u.user_id, u.full_name, u.email FROM Booking_Member m "
                 "JOIN `User` u ON u.user_id = m.user_id "
                 "WHERE m.booking_id = %s ORDER BY u.email", (booking_id,))


def edit_booking(booking, back_url):
    """The edit page. Librarians use it too, in admin.py."""
    if request.method == "POST":
        if save_booking("CALL sp_modify_booking(%s, %s, %s, %s, %s, %s, %s)",
                        (g.user["user_id"], booking["booking_id"])):
            flash("The booking is changed.", "success")
            return redirect(back_url)
        return show_booking_form("Edit booking", request.form, booking, back_url)
    return show_booking_form("Edit booking", booking_values(booking), booking, back_url)


def cancel_booking(booking, back_url):
    """The cancel page. Librarians use it too, in admin.py."""
    if request.method == "GET":
        return render_template("bookings/cancel.html", booking=booking, back_url=back_url,
                               settings=get_settings())
    try:
        query("CALL sp_cancel_booking(%s, %s)", (g.user["user_id"], booking["booking_id"]))
        flash("The booking is cancelled.", "success")
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
    return redirect(back_url)


def own_booking(booking_id):
    """A booking this user created. Anyone else gets 404."""
    booking = find_booking(booking_id)
    return booking if booking["user_id"] == g.user["user_id"] else abort(404)


@bp.route("/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
def edit(booking_id):
    return edit_booking(own_booking(booking_id), url_for("bookings.index"))


@bp.route("/bookings/<int:booking_id>/cancel", methods=["GET", "POST"])
def cancel(booking_id):
    return cancel_booking(own_booking(booking_id), url_for("bookings.index"))


# ---------- My bookings ----------

def my_bookings():
    """The bookings the user created or is a member of, oldest first.

    checkin_opens and checkin_closes are the times that sp_check_in uses.
    """
    user_id = g.user["user_id"]
    return query("""
        SELECT b.booking_id, r.room_name, r.floor, b.start_time, b.end_time, b.purpose, b.status,
               c.full_name AS creator, b.user_id = %s AS is_creator,
               (SELECT GROUP_CONCAT(u.full_name ORDER BY u.full_name SEPARATOR ', ')
                FROM Booking_Member m JOIN `User` u ON u.user_id = m.user_id
                WHERE m.booking_id = b.booking_id) AS members,
               b.status = 'Confirmed' AND b.start_time > NOW() AS can_change,
               DATE(b.start_time) = CURDATE() AS is_today,
               b.start_time - INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'checkin_open_minutes') MINUTE AS checkin_opens,
               b.start_time + INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'noshow_grace_minutes') MINUTE AS checkin_closes,
               b.status IN ('Confirmed', 'CheckedIn') AND b.end_time > NOW() AS is_current
        FROM (SELECT booking_id FROM Booking WHERE user_id = %s
              UNION
              SELECT booking_id FROM Booking_Member WHERE user_id = %s) AS mine
        JOIN Booking b ON b.booking_id = mine.booking_id
        JOIN Room r ON r.room_id = b.room_id
        JOIN `User` c ON c.user_id = b.user_id
        ORDER BY b.start_time""", (user_id, user_id, user_id))


@bp.route("/bookings")
def index():
    rows = my_bookings()
    current = [row for row in rows if row["is_current"]]
    past = [row for row in reversed(rows) if not row["is_current"]]
    return render_template("bookings/index.html", current=current,
                           past=past[:PAST_BOOKINGS_SHOWN], past_total=len(past),
                           settings=get_settings(), ban_end=active_ban())


@bp.route("/bookings/<int:booking_id>/calendar.ics")
def calendar_file(booking_id):
    """A current booking for the calendar app of its creator or a member."""
    for booking in my_bookings():
        if booking["booking_id"] == booking_id and booking["is_current"]:
            name = f"room-booking-{booking_id}.ics"
            return Response(ics.write(booking, mysql_now()), mimetype="text/calendar",
                            headers={"Content-Disposition": f"inline; filename={name}"})
    abort(404)


# ---------- Check in and out ----------

@bp.route("/checkin")
@bp.route("/checkin/<code>")
def checkin(code=""):
    """The room's QR code opens this page. Opening it changes nothing: the
    user still has to press a button, which sends a POST."""
    return render_template("bookings/checkin.html", code=code, settings=get_settings())


def send_code(sql, message):
    """Send the room's code to a procedure, which finds the user's booking."""
    code = request.form.get("code", "").strip()
    try:
        booking_id = query(sql, (g.user["user_id"], code))[0]["booking_id"]
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
        return checkin(code)
    booking = query("SELECT r.room_name, b.end_time FROM Booking b "
                    "JOIN Room r ON r.room_id = b.room_id WHERE b.booking_id = %s",
                    (booking_id,))[0]
    flash(message.format(room=booking["room_name"], end=f"{booking['end_time']:%H:%M}"), "success")
    return redirect(url_for("bookings.index"))


@bp.route("/checkin", methods=["POST"])
def check_in():
    return send_code("CALL sp_check_in(%s, %s)", "You are checked in to {room} until {end}.")


@bp.route("/checkout", methods=["POST"])
def check_out():
    return send_code("CALL sp_check_out(%s, %s)", "You are checked out of {room}. Thank you!")
