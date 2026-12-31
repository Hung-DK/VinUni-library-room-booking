"""Librarian pages: bookings, rooms, amenities, users and settings."""

import json
import re
import secrets
from datetime import datetime, timedelta
from math import ceil

import mysql.connector
import segno
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from app.auth import check_role, set_password
from app.bookings import (cancel_booking, edit_booking, find_booking,
                          find_members)
from app.db import query, transaction, user_message
from app.rooms import AMENITIES, booking_map, get_settings, mysql_now, week_of_booking

bp = Blueprint("admin", __name__, url_prefix="/admin")

PAGE_SIZE = 25
MAP_DAYS = 7        # the map of the bookings has at most this many days

BOOKING_STATUSES = {"Confirmed": "Confirmed", "CheckedIn": "Checked in", "Completed": "Completed",
                    "Cancelled": "Cancelled", "NoShow": "No-show"}
ROLES = ("Student", "Staff", "Librarian")
STATUSES = ("Active", "Inactive")       # of a room or a user

# What the room list may be sorted by. Anything else means room_name.
ROOM_SORT = {"room_name": "Name", "floor": "Floor", "capacity": "Size", "upcoming DESC": "Most bookings"}

# No 0 and O, or 1, I and L: they are easy to mix up when typing
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

# The settings that are numbers: lowest value, highest value, step
NUMBER_SETTINGS = {
    "max_duration_minutes": (15, 780, 15),
    "max_advance_days": (0, 60, 1),
    "min_group_size": (1, 10, 1),
    "max_bookings_per_day": (1, 20, 1),
    "max_bookings_per_week": (1, 50, 1),
    "checkin_open_minutes": (0, 60, 1),
    "noshow_grace_minutes": (1, 60, 1),
    "late_cancel_minutes": (0, 1440, 1),
    "ban_threshold": (1, 20, 1),
    "ban_window_days": (1, 365, 1),
    "ban_days": (1, 365, 1),
}
TIME_SETTINGS = ("open_time", "close_time", "weekend_open_time", "weekend_close_time")


@bp.before_request
def librarians_only():
    """Runs before every page in this file, so no page can be left open by mistake."""
    return check_role("Librarian")


def join_conditions(conditions):
    """Turn a list of (SQL text, values) into one SQL text and one list of values.

    The SQL texts are always written in this file. What the user typed is only
    in the values.
    """
    texts, values = ["TRUE"], []        # TRUE, because the list of conditions can be empty
    for text, some_values in conditions:
        texts.append(text)
        values.extend(some_values)
    return " AND ".join(texts), values


def read_page(sql, conditions, order):
    """Run a list query, 25 rows at a time.

    The order is always written in this file, like the conditions. The query
    must return COUNT(*) OVER () AS total.
    """
    page = min(max(request.args.get("page", 1, type=int), 1), 10_000)
    where, values = join_conditions(conditions)

    def read(number):
        return query(f"{sql} WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s",
                     (*values, PAGE_SIZE, (number - 1) * PAGE_SIZE))

    rows = read(page)
    if not rows and page > 1:       # the list has fewer pages now than when the link was made
        page = 1
        rows = read(page)
    total = rows[0]["total"] if rows else 0
    return rows, {"number": page, "last": ceil(total / PAGE_SIZE), "total": total}


# ---------- Bookings ----------

def read_day(name, default):
    """A day from the address, or None if the field is empty: then there is no limit."""
    if name not in request.args:
        return default
    try:
        return datetime.strptime(request.args[name], "%Y-%m-%d").date()
    except ValueError:
        return None


@bp.route("/")
def index():
    """The bookings of a period, as a map or as a list. Without dates in the address, it
    shows today. A period of more than MAP_DAYS days is always a list."""
    now = mysql_now()
    today = now.date()
    # The same days as on the reports page: "Last 7 days" ends yesterday
    periods = {"Today": (today, today), "Next 7 days": (today, today + timedelta(days=6)),
               "Last 7 days": (today - timedelta(days=7), today - timedelta(days=1)), "All days": (None, None)}
    # The periods, the tabs and the two views are buttons of the form with the filters, so what is chosen there
    # is sent too. A button counts more than the dates and the status in the form.
    first, last = periods.get(request.args.get("period")) or (read_day("from", today), read_day("to", today))
    if first and last and first > last:
        first, last = last, first
    filters = {"from": first or "", "to": last or "",
               "room": request.args.get("room", type=int),
               "status": request.args.get("tab", request.args.get("status")),
               "person": request.args.get("person", "").strip(),
               "view": "list" if request.args.get("show", request.args.get("view")) == "list" else "map"}
    if filters["status"] not in BOOKING_STATUSES:
        filters["status"] = ""
    fits_map = bool(first and last and (last - first).days < MAP_DAYS)
    conditions = []
    if first:
        conditions.append(("b.start_time >= %s", (first,)))
    if last:        # all of the last day
        conditions.append(("b.start_time <= TIMESTAMP(%s, '23:59:59')", (last,)))
    if filters["room"]:
        conditions.append(("b.room_id = %s", (filters["room"],)))
    if filters["person"]:
        conditions.append(("(INSTR(c.full_name, %s) > 0 OR INSTR(c.email, %s) > 0)",
                           (filters["person"], filters["person"])))

    # Every status is a tab with its number of bookings, so count before choosing one
    where, values = join_conditions(conditions)
    counts = {row["status"]: row["number"] for row in query(f"""
        SELECT b.status, COUNT(*) AS number
        FROM Booking b
        JOIN `User` c ON c.user_id = b.user_id
        WHERE {where}
        GROUP BY b.status""", values)}
    counts[""] = sum(counts.values())       # the tab "All"
    if filters["status"]:
        conditions.append(("b.status = %s", (filters["status"],)))
    sql = """
        SELECT b.booking_id, b.room_id, r.room_name, b.start_time, b.end_time, b.purpose, b.status,
               c.full_name AS creator, COUNT(*) OVER () AS total
        FROM Booking b
        JOIN Room r ON r.room_id = b.room_id
        JOIN `User` c ON c.user_id = b.user_id"""
    rooms = query("SELECT room_id, room_name, status FROM Room ORDER BY room_name")
    as_map = fits_map and filters["view"] == "map"
    if as_map:      # all bookings of these days, without pages
        where, values = join_conditions(conditions)
        bookings = query(f"{sql} WHERE {where}", values)
        page = {"number": 1, "last": 1, "total": len(bookings)}
    else:
        bookings, page = read_page(sql, conditions,
                                   f"{'' if first else 'DATE(b.start_time) DESC, '}b.start_time, r.room_name")
    days = {}       # both views have one part for every day: day -> its bookings
    for row in bookings:
        days.setdefault(row["start_time"].date(), []).append(row)
    maps = []
    if as_map:
        # The chosen room, or every room that is open or has a booking in these days
        used = {row["room_id"] for row in bookings}
        shown = {room["room_id"]: room["room_name"] for room in rooms
                 if (room["room_id"] == filters["room"] if filters["room"]
                     else room["status"] == "Active" or room["room_id"] in used)}
        settings = get_settings()
        maps = [booking_map(day, days[day], shown, settings, now) for day in sorted(days)]
    return render_template("admin/bookings.html", days=days, maps=maps, as_map=as_map,
                           fits_map=fits_map, map_days=MAP_DAYS, page=page, filters=filters,
                           first=first, last=last, today=today, periods=periods, rooms=rooms,
                           tabs={"": "All", **BOOKING_STATUSES}, counts=counts)


def next_statuses(booking):
    """The statuses that a librarian can give this booking now: {"NoShow": "No-show", ...}.
    sp_set_booking_status decides, with the same function."""
    names = query("SELECT fn_next_statuses(%s, %s, %s) AS names",
                  (booking["status"], booking["start_time"], booking["end_time"]))[0]["names"]
    return {name: text for name, text in BOOKING_STATUSES.items() if name in names.split(",")}


@bp.route("/bookings/<int:booking_id>")
def booking(booking_id):
    checkin = query("SELECT ci.checkin_time, ci.checkout_time, u.full_name FROM CheckIn ci "
                    "JOIN `User` u ON u.user_id = ci.checked_in_by WHERE ci.booking_id = %s",
                    (booking_id,))
    penalty = query("SELECT reason, created_at FROM Penalty WHERE booking_id = %s", (booking_id,))
    # changed_by is NULL when the scheduled event made the change
    history = query("SELECT l.new_status, l.changed_at, l.details, u.full_name FROM Booking_Log l "
                    "LEFT JOIN `User` u ON u.user_id = l.changed_by "
                    "WHERE l.booking_id = %s ORDER BY l.changed_at, l.log_id", (booking_id,))
    found = find_booking(booking_id)
    return render_template("admin/booking.html", booking=found,
                           week=week_of_booking(found, get_settings(), mysql_now()),
                           next_statuses=next_statuses(found),
                           members=find_members(booking_id), history=history,
                           checkin=checkin[0] if checkin else None,
                           penalty=penalty[0] if penalty else None)


@bp.route("/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
def edit(booking_id):
    return edit_booking(find_booking(booking_id), url_for("admin.booking", booking_id=booking_id))


@bp.route("/bookings/<int:booking_id>/cancel", methods=["GET", "POST"])
def cancel(booking_id):
    return cancel_booking(find_booking(booking_id), url_for("admin.booking", booking_id=booking_id))


@bp.route("/bookings/<int:booking_id>/status", methods=["POST"])
def set_status(booking_id):
    found, status = find_booking(booking_id), request.form.get("status", "")
    try:
        query("CALL sp_set_booking_status(%s, %s, %s)", (g.user["user_id"], found["booking_id"], status))
        flash(f"The status is now {BOOKING_STATUSES[status]}.", "success")
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
    return redirect(url_for("admin.booking", booking_id=booking_id))


# ---------- Rooms ----------

@bp.route("/rooms")
def rooms():
    filters = {"name": request.args.get("name", "").strip(),
               "status": request.args.get("status", ""),
               "sort": request.args.get("sort")}
    if filters["sort"] not in ROOM_SORT:
        filters["sort"] = "room_name"
    conditions = []
    if filters["name"]:
        conditions.append(("INSTR(r.room_name, %s) > 0", (filters["name"],)))
    if filters["status"] in STATUSES:
        conditions.append(("r.status = %s", (filters["status"],)))

    rows, page = read_page(f"""
        SELECT r.room_id, r.room_name, r.floor, r.capacity, r.status, {AMENITIES},
               (SELECT COUNT(*) FROM Booking b WHERE b.room_id = r.room_id
                AND b.status = 'Confirmed' AND b.start_time > NOW()) AS upcoming,
               COUNT(*) OVER () AS total
        FROM Room r""", conditions, f"{filters['sort']}, room_name")
    return render_template("admin/rooms.html", rooms=rows, page=page, filters=filters,
                           sort_columns=ROOM_SORT, statuses=STATUSES)


def save_room(room_id=None):
    """Save the room form, for a new room if there is no room_id. If it is refused, show why."""
    form = request.form
    name, status = form.get("room_name", "").strip(), form.get("status")
    floor, capacity = form.get("floor", type=int), form.get("capacity", type=int)
    if not name or floor is None or capacity is None or status not in STATUSES:
        flash("Please fill in the name, the floor and the number of people.", "danger")
        return False
    try:
        with transaction() as execute:
            if room_id:
                execute("UPDATE Room SET room_name = %s, floor = %s, capacity = %s, status = %s "
                        "WHERE room_id = %s", (name, floor, capacity, status, room_id))
            else:
                code = "".join(secrets.choice(CODE_LETTERS) for _ in range(6))
                execute("INSERT INTO Room (room_name, floor, capacity, status, checkin_code) "
                        "VALUES (%s, %s, %s, %s, %s)", (name, floor, capacity, status, code))
                room_id = execute("SELECT LAST_INSERT_ID() AS id")[0]["id"]
            execute("DELETE FROM Room_Amenity WHERE room_id = %s", (room_id,))
            execute("INSERT INTO Room_Amenity (room_id, amenity_id) SELECT %s, amenity_id "
                    "FROM Amenity WHERE amenity_id MEMBER OF (CAST(%s AS JSON))",
                    (room_id, json.dumps(form.getlist("amenity", type=int))))
        flash(f"{name} is saved.", "success")
        return True
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
        return False


def show_room_form(values, chosen, room=None):
    amenities = query("SELECT amenity_id, amenity_name FROM Amenity ORDER BY amenity_name")
    return render_template("admin/room.html", values=values, chosen=chosen, room=room,
                           amenities=amenities, statuses=STATUSES)


@bp.route("/rooms/new", methods=["GET", "POST"])
def new_room():
    if request.method == "POST" and save_room():
        return redirect(url_for("admin.rooms"))
    return show_room_form(request.form, request.form.getlist("amenity", type=int))


@bp.route("/rooms/<int:room_id>", methods=["GET", "POST"])
def room(room_id):
    rows = query("SELECT r.*, COUNT(b.booking_id) AS bookings, "
                 "COALESCE(SUM(b.status = 'Confirmed' AND b.start_time > NOW()), 0) AS upcoming "
                 "FROM Room r LEFT JOIN Booking b ON b.room_id = r.room_id "
                 "WHERE r.room_id = %s GROUP BY r.room_id", (room_id,))
    if not rows:
        abort(404)
    if request.method == "POST":
        if save_room(room_id):
            return redirect(url_for("admin.rooms"))
        return show_room_form(request.form, request.form.getlist("amenity", type=int), rows[0])
    chosen = query("SELECT amenity_id FROM Room_Amenity WHERE room_id = %s", (room_id,))
    return show_room_form(rows[0], [row["amenity_id"] for row in chosen], rows[0])


@bp.route("/rooms/<int:room_id>/delete", methods=["POST"])
def delete_room(room_id):
    try:
        query("DELETE FROM Room WHERE room_id = %s", (room_id,))
        flash("The room is deleted.", "success")
    except mysql.connector.Error as error:
        if error.errno != 1451:     # a foreign key: bookings point to this room
            raise
        flash("This room has bookings, so it cannot be deleted. Make it inactive instead.", "danger")
    return redirect(url_for("admin.rooms"))


@bp.route("/rooms/qr")
@bp.route("/rooms/<int:room_id>/qr")
def qr(room_id=None):
    """Posters to print: one room, or every active room."""
    if room_id is None:
        rows = query("SELECT room_name, floor, checkin_code FROM Room "
                     "WHERE status = 'Active' ORDER BY floor, room_name")
    else:
        rows = query("SELECT room_name, floor, checkin_code FROM Room WHERE room_id = %s", (room_id,))
    if not rows:
        abort(404)
    for row in rows:
        link = url_for("bookings.checkin", code=row["checkin_code"], _external=True)
        row["image"] = segno.make(link).svg_data_uri(scale=8)
    only_here = request.host.split(":")[0] in ("localhost", "127.0.0.1")
    return render_template("admin/qr.html", rooms=rows, only_here=only_here, host=request.host)


# ---------- Amenities ----------

@bp.route("/amenities")
def amenities():
    rows = query("SELECT a.amenity_id, a.amenity_name, COUNT(ra.room_id) AS rooms "
                 "FROM Amenity a LEFT JOIN Room_Amenity ra ON ra.amenity_id = a.amenity_id "
                 "GROUP BY a.amenity_id, a.amenity_name ORDER BY a.amenity_name")
    return render_template("admin/amenities.html", amenities=rows)


def save_amenity(sql, values=()):
    """Add or rename. The name comes first in the SQL."""
    name = request.form.get("amenity_name", "").strip()
    if not name:
        flash("Please enter a name.", "danger")
    else:
        try:
            query(sql, (name, *values))
            flash(f"{name} is saved.", "success")
        except mysql.connector.Error as error:
            flash(user_message(error), "danger")
    return redirect(url_for("admin.amenities"))


@bp.route("/amenities", methods=["POST"])
def add_amenity():
    return save_amenity("INSERT INTO Amenity (amenity_name) VALUES (%s)")


@bp.route("/amenities/<int:amenity_id>", methods=["POST"])
def rename_amenity(amenity_id):
    return save_amenity("UPDATE Amenity SET amenity_name = %s WHERE amenity_id = %s", (amenity_id,))


@bp.route("/amenities/<int:amenity_id>/delete", methods=["POST"])
def delete_amenity(amenity_id):
    # ON DELETE CASCADE also removes it from the rooms that had it
    query("DELETE FROM Amenity WHERE amenity_id = %s", (amenity_id,))
    flash("The amenity is deleted.", "success")
    return redirect(url_for("admin.amenities"))


# ---------- Users ----------

CURRENT_BAN = "ban.user_id = u.user_id AND ban.start_date <= NOW() AND ban.end_date > NOW()"


@bp.route("/users")
def users():
    filters = {"person": request.args.get("person", "").strip(),
               "role": request.args.get("role", ""),
               "status": request.args.get("status", "")}
    conditions = []
    if filters["person"]:
        conditions.append(("(INSTR(u.full_name, %s) > 0 OR INSTR(u.email, %s) > 0)",
                           (filters["person"], filters["person"])))
    if filters["role"] in ROLES:
        conditions.append(("u.role = %s", (filters["role"],)))
    if filters["status"] in STATUSES:
        conditions.append(("u.status = %s", (filters["status"],)))
    if filters["status"] == "Banned":
        conditions.append((f"EXISTS (SELECT 1 FROM Ban ban WHERE {CURRENT_BAN})", ()))

    rows, page = read_page(f"""
        SELECT u.user_id, u.full_name, u.email, u.role, u.status,
               (SELECT MAX(ban.end_date) FROM Ban ban WHERE {CURRENT_BAN}) AS banned_until,
               COUNT(*) OVER () AS total
        FROM `User` u""", conditions, "u.full_name, u.user_id")
    return render_template("admin/users.html", users=rows, page=page, filters=filters,
                           roles=ROLES, statuses=(*STATUSES, "Banned"))


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
def user(user_id):
    rows = query("SELECT u.user_id, u.full_name, u.email, u.role, u.status, "
                 "(SELECT COUNT(*) FROM Booking b WHERE b.user_id = u.user_id "
                 " AND b.status = 'Confirmed' AND b.start_time > NOW()) AS upcoming "
                 "FROM `User` u WHERE u.user_id = %s", (user_id,))
    if not rows:
        abort(404)
    if request.method == "POST":
        role, status = request.form.get("role"), request.form.get("status")
        if role not in ROLES or status not in STATUSES:
            abort(400)
        if user_id == g.user["user_id"]:
            flash("You cannot change your own account. Ask another librarian.", "danger")
        else:
            with transaction() as execute:      # it also tells the database who does this, for Admin_Log
                execute("UPDATE `User` SET role = %s, status = %s WHERE user_id = %s", (role, status, user_id))
            flash(f"{rows[0]['full_name']} is saved.", "success")
        return redirect(url_for("admin.user", user_id=user_id))

    bans = query("SELECT start_date, end_date, reason, start_date <= NOW() AND end_date > NOW() AS is_current "
                 "FROM Ban WHERE user_id = %s ORDER BY start_date DESC", (user_id,))
    penalties = query("SELECT p.reason, p.created_at, b.booking_id, b.start_time, r.room_name "
                      "FROM Penalty p JOIN Booking b ON b.booking_id = p.booking_id "
                      "JOIN Room r ON r.room_id = b.room_id "
                      "WHERE b.user_id = %s ORDER BY p.created_at DESC", (user_id,))
    changes = query("SELECT l.old_value, l.new_value, l.changed_at, c.full_name FROM Admin_Log l "
                    "LEFT JOIN `User` c ON c.user_id = l.changed_by "
                    "WHERE l.user_id = %s ORDER BY l.log_id DESC", (user_id,))
    return render_template("admin/user.html", user=rows[0], bans=bans, penalties=penalties, changes=changes,
                           roles=ROLES, statuses=STATUSES)


@bp.route("/users/<int:user_id>/lift-ban", methods=["POST"])
def lift_ban(user_id):
    try:
        query("CALL sp_lift_ban(%s, %s)", (g.user["user_id"], user_id))
        flash("The ban is lifted. This user can book again.", "success")
    except mysql.connector.Error as error:
        flash(user_message(error), "danger")
    return redirect(url_for("admin.user", user_id=user_id))


@bp.route("/users/<int:user_id>/password", methods=["POST"])
def new_password(user_id):
    """For somebody who forgot the password. Nobody can read the old one, so there is a new one."""
    rows = query("SELECT full_name FROM `User` WHERE user_id = %s", (user_id,))
    if not rows:
        abort(404)
    if user_id == g.user["user_id"]:
        flash("You can change your own password under your name at the top of the page.", "danger")
    else:
        password = "".join(secrets.choice(CODE_LETTERS) for _ in range(10))
        set_password(user_id, password)
        flash(f"The new password of {rows[0]['full_name']} is {password}. You see it only once, so please "
              "pass it on now. It can be changed after the login.", "success")
    return redirect(url_for("admin.user", user_id=user_id))


# ---------- Settings ----------

def setting_problems(values, names):
    """Everything that is wrong with the new settings.

    MySQL stores settings as text, so it cannot refuse a typing mistake. It
    would count as 0, and could block every booking.
    """
    problems = []
    for key, (low, high, step) in NUMBER_SETTINGS.items():
        number = int(values[key]) if re.fullmatch(r"[0-9]{1,4}", values[key]) else -1
        if not low <= number <= high or number % step:
            steps = f", in steps of {step}" if step > 1 else ""
            problems.append(f"{names[key]}: enter a number from {low} to {high}{steps}.")
    for key in TIME_SETTINGS:
        if not re.fullmatch(r"([01][0-9]|2[0-3]):(00|15|30|45)", values[key]):
            problems.append(f"{names[key]}: enter a time on a 15-minute mark.")
    if not problems:
        if values["open_time"] >= values["close_time"]:
            problems.append("The library must open before it closes.")
        if values["weekend_open_time"] >= values["weekend_close_time"]:
            problems.append("On Saturday and Sunday too, the library must open before it closes.")
        if int(values["max_bookings_per_week"]) < int(values["max_bookings_per_day"]):
            problems.append("The weekly limit cannot be lower than the daily limit.")
    return problems


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    rows = query("SELECT setting_key, setting_value, description FROM System_Setting")
    names = {row["setting_key"]: row["description"] for row in rows}
    values = {row["setting_key"]: row["setting_value"] for row in rows}
    if request.method == "POST":
        values = {key: request.form.get(key, "").strip() for key in names}
        problems = setting_problems(values, names)
        for problem in problems:
            flash(problem, "danger")
        if not problems:
            with transaction() as execute:
                for key, value in values.items():
                    execute("UPDATE System_Setting SET setting_value = %s WHERE setting_key = %s",
                            (value, key))
            flash("The settings are saved.", "success")
            return redirect(url_for("admin.settings"))
    changes = query("SELECT l.setting_key, l.old_value, l.new_value, l.changed_at, c.full_name "
                    "FROM Admin_Log l LEFT JOIN `User` c ON c.user_id = l.changed_by "
                    "WHERE l.setting_key IS NOT NULL ORDER BY l.log_id DESC LIMIT 10")
    return render_template("admin/settings.html", names=names, values=values, changes=changes,
                           number_settings=NUMBER_SETTINGS)
