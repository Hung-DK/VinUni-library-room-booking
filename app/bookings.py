"""Search for rooms, book, change and cancel bookings, check in and out.

The stored procedures decide about every booking, and the pages show their
messages. Python only works out what a page offers or warns about.
"""

import json
from datetime import datetime, timedelta

import mysql.connector
from flask import (Blueprint, Response, abort, flash, g, redirect,
                   render_template, request, url_for)
from werkzeug.datastructures import MultiDict

from app import ics
from app.auth import check_role
from app.db import query, user_message
from app.rooms import (AMENITIES, bookable_days, bookings_made, day_plan, get_settings,
                       mysql_now, opening_hours, to_minutes, week_plan)

bp = Blueprint("bookings", __name__)

# What the search results may be sorted by. Anything else means capacity: the smallest
# rooms come first, so that small groups leave the large rooms to large groups.
SORT_COLUMNS = {"capacity": "Size", "room_name": "Name", "floor": "Floor"}

# With these refusals of sp_check_booking_rules, another room can help
ROOM_PROBLEMS = ["The room is already booked at this time",
                 "The group is larger than the room capacity",
                 "This room is not available for booking"]

# These refusals are about the other people: how the text of the problem begins
PEOPLE_PROBLEMS = ("Not registered", "Add each person only once", "The group is too small")

PAST_BOOKINGS_SHOWN = 20
PEOPLE_SHOWN = 8
ROOMS_SHOWN = 6

QUARTER, DAY = timedelta(minutes=15), timedelta(days=1)


class FormError(Exception):
    """A form value that cannot be sent to MySQL. The text is for the user."""


@bp.before_request
def members_only():
    """Runs before every page in this file. Librarians cannot book rooms."""
    return check_role("Student", "Staff")


# ---------- Reading and preparing forms ----------

def form_choices(settings, now):
    """The dates and times a form offers. They follow the settings and
    MySQL's clock, so nothing changes here when a librarian changes a rule."""
    # The lists are for every date: from the earliest opening to the latest closing time of the week
    opens = min(settings["open_time"], settings["weekend_open_time"])
    closes = max(settings["close_time"], settings["weekend_close_time"])
    times = [f"{minute // 60:02}:{minute % 60:02}" for minute in
             range(to_minutes(opens), to_minutes(closes) + 1, 15)]
    last_day = now + timedelta(days=int(settings["max_advance_days"]))
    longest = int(settings["max_duration_minutes"])
    return {"times": times, "now": now, "first_date": f"{now:%Y-%m-%d}",
            "last_date": f"{last_day:%Y-%m-%d}", "longest": longest,
            "smallest_group": settings["min_group_size"],
            # How long a time that we suggest is, in steps of 15 minutes:
            # one hour, or less if one hour is not allowed
            "steps": min(longest, 60) // 15}


def next_hour(choices, settings):
    """Suggest the next possible start today, or tomorrow morning, for one hour."""
    now = choices["now"]
    next_quarter = now - timedelta(minutes=now.minute % 15, seconds=now.second) + QUARTER
    opens, closes = opening_hours(now, settings)
    start = max(opens, next_quarter)
    if start >= closes:         # tomorrow can have other hours than today
        start, closes = opening_hours(now + DAY, settings)
    end = min(start + choices["steps"] * QUARTER, closes)
    return {"date": f"{start:%Y-%m-%d}", "start": f"{start:%H:%M}", "end": f"{end:%H:%M}"}


def in_the_way(block, start, end):
    """Does this block of the week calendar stop a booking? For "later" only the
    start of the booking counts, see week_plan() in rooms.py."""
    if block["kind"] == "later":
        return block["start"] < start
    return block["start"] < end and block["end"] > start


def first_free_hour(week, choices, date=None):
    """Suggest the first hour in which this room is free and the user has no other
    booking, on this date if there is one. None if there is no such hour."""
    times = [time for time in choices["times"] if week["opens"] <= to_minutes(time) <= week["closes"]]
    steps = choices["steps"]
    for day in week["days"]:
        if date and date != f"{day['date']:%Y-%m-%d}":
            continue
        for start, end in zip(times, times[steps:]):
            if not any(in_the_way(block, to_minutes(start), to_minutes(end)) for block in day["blocks"]):
                return {"date": f"{day['date']:%Y-%m-%d}", "start": start, "end": end}
    return None


def read_times(values):
    """The start and end of a form as two datetimes."""
    try:
        return [datetime.strptime(f"{values.get('date')} {values.get(name)}", "%Y-%m-%d %H:%M")
                for name in ("start", "end")]
    except ValueError:
        raise FormError("Please choose a date, a start time and an end time.")


def read_emails(text):
    """The addresses in the box for the other people. There can be spaces,
    commas, semicolons or line breaks between them."""
    return text.replace(",", " ").replace(";", " ").split()


def member_ids(emails):
    """Turn email addresses into user ids."""
    rows = query("SELECT j.email, u.user_id "
                 "FROM JSON_TABLE(%s, '$[*]' COLUMNS (email TEXT PATH '$')) AS j "
                 "LEFT JOIN `User` u ON u.email = j.email", (json.dumps(emails),))
    unknown = [row["email"] for row in rows if row["user_id"] is None]
    if unknown:
        raise FormError(f"Not registered: {', '.join(unknown)}. Check the spelling, or ask them to create "
                        f"an account here first: {url_for('auth.register', _external=True)}")
    return [row["user_id"] for row in rows]


def active_ban():
    """The end of the user's current ban, or None."""
    rows = query("SELECT end_date FROM Ban WHERE user_id = %s "
                 "AND start_date <= NOW() AND end_date > NOW()", (g.user["user_id"],))
    return rows[0]["end_date"] if rows else None


def has_booking_left(date, ban_end, made):
    """Can the user book another room on this date, for example "2026-12-31"? If not, the pages
    leave out their Book buttons. made is what bookings_made() in rooms.py returns."""
    full = [f"{day['day']}" for day in made if day["day_full"] or day["week_full"]]
    return not ban_end and date not in full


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


# ---------- Search ----------

def find_rooms(start, end, people, amenity_ids):
    return query("CALL sp_search_rooms(%s, %s, %s, %s)",
                 (start, end, people, json.dumps(amenity_ids)))


def free_rooms(start, end, people, amenity_ids):
    """The same, but a time that the procedure refuses has no free rooms."""
    try:
        return find_rooms(start, end, people, amenity_ids)
    except mysql.connector.Error as error:
        if error.errno != 1644:
            raise
        return []       # for example closed, in the past or too far ahead


def other_times(start, end, people, amenity_ids, step, tries, enough):
    """Move the time by step, again and again, until there are enough times
    with a free room."""
    found = []
    for number in range(1, tries + 1):
        moved = {"start": start + number * step, "end": end + number * step}
        rooms = free_rooms(moved["start"], moved["end"], people, amenity_ids)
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
    values = request.args if "date" in request.args else next_hour(choices, settings)
    amenity_ids = request.args.getlist("amenity", type=int)
    sort = request.args.get("sort")
    if sort not in SORT_COLUMNS:
        sort = "capacity"

    rooms = plan = problem = None    # rooms is None: the time was refused. An empty list: nothing found.
    nearest = []
    try:
        start, end = read_times(values)
        wanted = start, end, request.args.get("people", int(settings["min_group_size"]), type=int), amenity_ids
        rooms = find_rooms(*wanted)
        rooms.sort(key=lambda room: room[sort])
        plan = day_plan(start, settings, now, chosen=(start, end))
        if not rooms:
            nearest = nearest_times(*wanted)
    except FormError as error:
        problem = str(error)
    except mysql.connector.Error as error:
        problem = user_message(error)

    amenities = query("SELECT amenity_id, amenity_name FROM Amenity ORDER BY amenity_name")
    ban_end, made = active_ban(), bookings_made(bookable_days(settings, now))
    return render_template("bookings/search.html", choices=choices, values=values, rooms=rooms, plan=plan,
                           problem=problem, nearest=nearest, amenities=amenities, amenity_ids=amenity_ids, sort=sort,
                           sort_columns=SORT_COLUMNS, settings=settings, ban_end=ban_end, made=made,
                           can_book=has_booking_left(values["date"], ban_end, made))


# ---------- Book, edit, cancel ----------

def describe(booking):
    """For example "Room 3.06, Thursday 31 December, 15:00 to 16:30"."""
    start, end = booking["start_time"], booking["end_time"]
    return f"{booking['room_name']}, {start:%A %d %B}, {start:%H:%M} to {end:%H:%M}"


def save_booking(sql, first_values):
    """Send the booking form to a procedure, and return its answer. FormError
    tells why it was refused."""
    form = request.form
    start, end = read_times(form)
    # MySQL refuses a purpose of only spaces, but not of tabs or line breaks
    purpose = form.get("purpose", "").strip()
    try:
        members = member_ids(read_emails(form.get("members", "")))
        return query(sql, first_values + (form.get("room_id", type=int), start, end,
                                          purpose, json.dumps(members)))
    except mysql.connector.Error as error:
        raise FormError(user_message(error))


def other_rooms(problem):
    """If the form was refused because of the room: the rooms that are free at
    this time, the smallest first. None if another room does not help."""
    if problem not in ROOM_PROBLEMS or g.user["role"] == "Librarian":   # only members may search
        return None
    start, end = read_times(request.form)
    people = 1 + len(set(read_emails(request.form.get("members", ""))))
    rooms = sorted(free_rooms(start, end, people, []), key=lambda room: room["capacity"])
    return {"start": start, "end": end, "people": people, "rooms": rooms[:ROOMS_SHOWN]}


def show_booking_form(title, values, booking=None, back_url=None, problem=None):
    """booking and back_url are only for editing: the booking as it is now, and
    the page to return to. problem is why the form was refused."""
    settings, now = get_settings(), mysql_now()
    choices = form_choices(settings, now)
    # When editing, the room is shown even if it was closed after the booking
    rooms = query(f"SELECT r.room_id, r.room_name, r.floor, r.capacity, {AMENITIES} FROM Room r "
                  "WHERE r.status = 'Active' OR r.room_id = %s ORDER BY r.room_name",
                  (booking["room_id"] if booking else 0,))
    leave_out = booking["booking_id"] if booking else 0
    made = bookings_made(bookable_days(settings, now), leave_out)
    room_id, week, suggestion = values.get("room_id", type=int), None, None
    room = next((room for room in rooms if room["room_id"] == room_id), None)
    if room:
        week = week_plan(room_id, settings, now, made, leave_out)
        suggestion = first_free_hour(week, choices, values.get("date"))
        if suggestion and "date" not in values and suggestion["date"] != choices["first_date"]:
            flash("This room has no free hour for you today. The form shows the next one.", "warning")
    people_problem = problem if (problem or "").startswith(PEOPLE_PROBLEMS) else None
    # The user chose a room and a time before, for example in the calendar. Then one line about it is enough.
    is_chosen = (room and not booking and all(values.get(name) for name in ("date", "start", "end"))
                 and problem == people_problem)
    # The suggested time only counts where the link or form did not fill in something
    values = {**(suggestion or next_hour(choices, settings)), **values.to_dict()}
    return render_template("bookings/form.html", title=title, values=values, rooms=rooms, room=room,
                           week=week, settings=settings, choices=choices, booking=booking, back_url=back_url,
                           people=booked_with_before(), ban_end=active_ban(), made=made, problem=problem,
                           people_problem=people_problem, is_chosen=is_chosen, instead=other_rooms(problem))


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
    try:
        rows = save_booking("CALL sp_create_booking(%s, %s, %s, %s, %s, %s)", (g.user["user_id"],))
    except FormError as error:
        return show_booking_form("Book a room", request.form, problem=str(error))
    return redirect(url_for("bookings.booked", booking_id=rows[0]["booking_id"]))


def find_booking(booking_id):
    """One booking with its room and creator, or 404."""
    rows = query("""
        SELECT b.booking_id, b.user_id, b.room_id, r.room_name, r.floor, r.status AS room_status,
               b.start_time, b.end_time, b.purpose, b.status,
               c.full_name AS creator, c.email AS creator_email,
               b.status = 'Confirmed' AND b.start_time > NOW() AS can_change,
               b.start_time - INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'late_cancel_minutes') MINUTE AS cancel_until, NOW() AS now
        FROM Booking b
        JOIN Room r ON r.room_id = b.room_id
        JOIN `User` c ON c.user_id = b.user_id
        WHERE b.booking_id = %s""", (booking_id,))
    if not rows:
        abort(404)
    return rows[0]


def find_members(booking_id):
    """The other people in a booking. One row per person, not GROUP_CONCAT:
    that cuts a long list off after 1,024 characters."""
    return query("SELECT u.user_id, u.full_name, u.email FROM Booking_Member m "
                 "JOIN `User` u ON u.user_id = m.user_id "
                 "WHERE m.booking_id = %s ORDER BY u.email", (booking_id,))


def say_saved(text, booking):
    """The green message after a change. This website sends no messages, so a librarian has to
    tell the person who booked."""
    if g.user["role"] == "Librarian":
        text += f" Please tell {booking['creator']}: {booking['creator_email']}."
    flash(text, "success")


def edit_booking(booking, back_url):
    """The edit page. Librarians use it too, in admin.py."""
    if request.method == "GET":
        return show_booking_form("Edit booking", booking_values(booking), booking, back_url)
    try:
        save_booking("CALL sp_modify_booking(%s, %s, %s, %s, %s, %s, %s)",
                     (g.user["user_id"], booking["booking_id"]))
    except FormError as error:
        return show_booking_form("Edit booking", request.form, booking, back_url, problem=str(error))
    say_saved(f"The booking is changed: {describe(find_booking(booking['booking_id']))}.", booking)
    return redirect(back_url)


def cancel_booking(booking, back_url):
    """The cancel page. Librarians use it too, in admin.py."""
    if request.method == "GET":
        return render_template("bookings/cancel.html", booking=booking, back_url=back_url,
                               settings=get_settings())
    try:
        query("CALL sp_cancel_booking(%s, %s)", (g.user["user_id"], booking["booking_id"]))
        say_saved(f"The booking is cancelled: {describe(booking)}.", booking)
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
    return redirect(back_url)


def own_booking(booking_id):
    """A booking this user created. Anyone else gets 404."""
    booking = find_booking(booking_id)
    if booking["user_id"] != g.user["user_id"]:
        abort(404)
    return booking


@bp.route("/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
def edit(booking_id):
    return edit_booking(own_booking(booking_id), url_for("bookings.index"))


@bp.route("/bookings/<int:booking_id>/cancel", methods=["GET", "POST"])
def cancel(booking_id):
    return cancel_booking(own_booking(booking_id), url_for("bookings.index"))


@bp.route("/bookings/<int:booking_id>/leave", methods=["POST"])
def leave(booking_id):
    """For somebody who was added to a booking and does not come."""
    booking = my_booking(booking_id)
    try:
        query("CALL sp_leave_booking(%s, %s)", (g.user["user_id"], booking_id))
        flash(f"You left the group: {describe(booking)}. This website sends no messages, so please tell "
              f"{booking['creator']}.", "success")
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
    return redirect(url_for("bookings.index"))


# ---------- My bookings ----------

def my_bookings():
    """The bookings the user created or is a member of, oldest first.

    checkin_opens and checkin_closes are the times that sp_check_in uses. can_check_in
    only decides if a page shows the button: the procedure checks the time again.
    cancel_until is the last moment to cancel without a penalty.
    """
    user_id = g.user["user_id"]
    bookings = query(f"""
        SELECT b.booking_id, r.room_name, r.floor, r.capacity, {AMENITIES},
               b.start_time, b.end_time, b.purpose, b.status,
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
               b.start_time - INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'late_cancel_minutes') MINUTE AS cancel_until,
               b.status IN ('Confirmed', 'CheckedIn') AND b.end_time > NOW() AS is_current,
               NOW() AS now
        FROM (SELECT booking_id FROM Booking WHERE user_id = %s
              UNION
              SELECT booking_id FROM Booking_Member WHERE user_id = %s) AS mine
        JOIN Booking b ON b.booking_id = mine.booking_id
        JOIN Room r ON r.room_id = b.room_id
        JOIN `User` c ON c.user_id = b.user_id
        ORDER BY b.start_time""", (user_id, user_id, user_id))
    for booking in bookings:
        booking["can_check_in"] = (booking["status"] == "Confirmed" and
                                   booking["checkin_opens"] <= booking["now"] < booking["checkin_closes"])
    return bookings


def my_booking(booking_id):
    """One booking, for its creator or a member. Anyone else gets 404."""
    for booking in my_bookings():
        if booking["booking_id"] == booking_id:
            return booking
    abort(404)


def next_booking():
    """The booking that is now, or else the next one. None if there is none."""
    return next((row for row in my_bookings() if row["is_current"]), None)


@bp.route("/bookings")
def index():
    rows = my_bookings()
    current = [row for row in rows if row["is_current"]]
    past = [row for row in reversed(rows) if not row["is_current"]]
    return render_template("bookings/index.html", current=current,
                           past=past[:PAST_BOOKINGS_SHOWN], past_total=len(past),
                           settings=get_settings(), ban_end=active_ban())


@bp.route("/bookings/<int:booking_id>")
def booked(booking_id):
    """The page after booking a room: what is booked, and what happens next."""
    booking = my_booking(booking_id)
    if not booking["can_change"]:       # it has started or is cancelled: there is no "next"
        return redirect(url_for("bookings.index"))
    return render_template("bookings/booked.html", booking=booking)


@bp.route("/bookings/<int:booking_id>/calendar.ics")
def calendar_file(booking_id):
    """The booking as a file for the user's own calendar app."""
    booking = my_booking(booking_id)
    if not booking["is_current"]:
        abort(404)
    name = f"room-booking-{booking_id}.ics"
    return Response(ics.write(booking, mysql_now()), mimetype="text/calendar",
                    headers={"Content-Disposition": f"inline; filename={name}"})


# ---------- Check in and out ----------

@bp.route("/checkin")
@bp.route("/checkin/<code>")
def checkin(code=""):
    """The room's QR code opens this page. Opening it changes nothing: the
    user still has to press a button, which sends a POST."""
    return render_template("bookings/checkin.html", code=code, settings=get_settings(),
                           next_booking=next_booking())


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
