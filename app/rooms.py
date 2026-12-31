"""When is each room free? The day bars, and the week calendar of one room."""

import json
from datetime import timedelta

from flask import Blueprint, abort, g, render_template, request

from app.auth import check_role
from app.db import query

bp = Blueprint("rooms", __name__)

# The equipment of a room, for example "TV screen, Whiteboard". For a query in which r is the room.
AMENITIES = """(SELECT GROUP_CONCAT(a.amenity_name ORDER BY a.amenity_name SEPARATOR ', ')
                FROM Room_Amenity ra JOIN Amenity a ON a.amenity_id = ra.amenity_id
                WHERE ra.room_id = r.room_id) AS amenities"""

# Is the user in this booking, as its creator or as a member? For a query in which b is the booking.
IS_MINE = """(b.user_id = %s OR EXISTS (SELECT * FROM Booking_Member m
              WHERE m.booking_id = b.booking_id AND m.user_id = %s)) AS is_mine"""


@bp.before_request
def logged_in_only():
    """Runs before every page in this file."""
    return check_role("Student", "Staff", "Librarian")


def get_settings():
    rows = query("SELECT setting_key, setting_value FROM System_Setting")
    return {row["setting_key"]: row["setting_value"] for row in rows}


def to_minutes(text):
    """'08:30' becomes 510, the minutes since midnight."""
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def minutes_of(moment):
    """The same for a datetime."""
    return moment.hour * 60 + moment.minute


def percent(minute, opens, closes):
    """Where this minute is on the way from opening time (0) to closing time (100)."""
    return round(100 * (minute - opens) / max(closes - opens, 1), 2)


def mysql_now():
    return query("SELECT NOW() AS now")[0]["now"]


def hours_of(weekday, settings):
    """When the library opens and closes on this weekday (0 is Monday), in minutes since
    midnight. In MySQL, fn_open_time and fn_close_time do the same."""
    keys = ("open_time", "close_time") if weekday < 5 else ("weekend_open_time", "weekend_close_time")
    return [to_minutes(settings[key]) for key in keys]


def opening_hours(day, settings):
    """When the library opens and closes on this day, as two datetimes."""
    midnight = day.replace(hour=0, minute=0, second=0)
    return [midnight + timedelta(minutes=minute) for minute in hours_of(day.weekday(), settings)]


def bookable_days(settings, now):
    """Every day that can be booked: today, as the time it is now, and then the
    start of each next day."""
    midnight = now.replace(hour=0, minute=0, second=0)
    return [now] + [midnight + timedelta(days=number)
                    for number in range(1, int(settings["max_advance_days"]) + 1)]


def bar_block(start, end, opens, closes):
    """A part of a day bar, for example one booking. If the opening hours have changed since
    then, a part of it can be outside of the bar. That part is cut off."""
    left, right = [min(max(percent(minutes_of(moment), opens, closes), 0), 100) for moment in (start, end)]
    return {"left": left, "width": round(right - left, 2),
            "start": start, "end": end, "minutes": (minutes_of(start), minutes_of(end))}


def day_plan(day, settings, now, chosen=None, hour_step=2):
    """Everything the day bars need to draw one day.

    A bar goes from opening time (0%) to closing time (100%). chosen is the
    (start, end) the user searched for. Every hour_step hours there is a line.
    """
    first = day.replace(hour=0, minute=0, second=0)
    user_id = g.user["user_id"]
    rows = query(f"SELECT b.room_id, b.start_time, b.end_time, {IS_MINE} FROM Booking b "
                 "WHERE b.start_time >= %s AND b.start_time < %s "
                 "AND b.status IN ('Confirmed', 'CheckedIn') ORDER BY b.start_time",
                 (user_id, user_id, first, first + timedelta(days=1)))
    opens, closes = hours_of(day.weekday(), settings)
    busy = {}      # room_id -> its bookings on this day, in order
    for row in rows:
        block = bar_block(row["start_time"], row["end_time"], opens, closes)
        busy.setdefault(row["room_id"], []).append({**block, "is_mine": row["is_mine"]})

    is_today = now.date() == day.date()
    is_last = (now + timedelta(days=int(settings["max_advance_days"]))).date() == day.date()
    clock = percent(minutes_of(now), opens, closes)
    inside = min(max(clock, 0), 100)      # before the library opens 0, after it closes 100
    return {"busy": busy, "has_mine": any(row["is_mine"] for row in rows),
            "opens": opens, "closes": closes, "minute": minutes_of(now),
            "chosen": bar_block(*chosen, opens, closes) if chosen else None,
            "now": clock if is_today and opens <= minutes_of(now) < closes else None,
            "past": inside if is_today else 0,          # everything before this is over
            "later": inside if is_last else 100,        # nothing can start after this yet
            "hours": [(percent(60 * hour, opens, closes), hour) for hour in range(0, 24, hour_step)
                      if opens <= 60 * hour < closes]}


def booking_map(day, rows, rooms, settings, now):
    """For librarians: all bookings of one day, with one row for each room. rows are the
    bookings, rooms is {room_id: name}.

    Two bookings at the same time are possible if one of them was cancelled. Then the row
    has two lanes, and each booking is in the first lane that is free.
    """
    opens, closes = hours_of(day.weekday(), settings)
    # The opening hours may have changed since a booking was made, so look at both
    opens = min([opens] + [minutes_of(row["start_time"]) for row in rows])
    closes = max([closes] + [minutes_of(row["end_time"]) for row in rows])
    lanes = {room_id: [] for room_id in rooms}      # room_id -> the end of the last booking in each lane
    blocks = {room_id: [] for room_id in rooms}
    for row in sorted(rows, key=lambda row: row["start_time"]):
        ends = lanes[row["room_id"]]
        lane = next((number for number, end in enumerate(ends) if end <= row["start_time"]), len(ends))
        ends[lane:lane + 1] = [row["end_time"]]
        left = percent(minutes_of(row["start_time"]), opens, closes)
        width = percent(minutes_of(row["end_time"]), opens, closes) - left
        blocks[row["room_id"]].append({**row, "lane": lane, "left": left, "width": round(width, 2)})
    return {"date": day,
            "rooms": [{"room_id": room_id, "room_name": name, "blocks": blocks[room_id],
                       "lanes": max(len(lanes[room_id]), 1)} for room_id, name in rooms.items()],
            "now": percent(minutes_of(now), opens, closes)
                   if day == now.date() and opens <= minutes_of(now) < closes else None,
            "hours": [(percent(60 * hour, opens, closes), hour) for hour in range(24)
                      if opens <= 60 * hour < closes]}


# ---------- The week calendar on the booking page ----------

def week_block(kind, start, end, text, opens, closes):
    """A coloured part of a day in a week calendar. kind is its CSS class; start and end
    are minutes since midnight."""
    top = percent(start, opens, closes)
    return {"kind": kind, "start": start, "end": end, "text": text,
            "top": top, "height": round(percent(end, opens, closes) - top, 2)}


def week_hours(opens, closes):
    """The full hours beside a week calendar."""
    return [(percent(60 * hour, opens, closes), f"{hour}:00") for hour in range(25)
            if opens <= 60 * hour <= closes]


def bookings_made(days, leave_out=0):
    """How much of the booking limits has the user used? One row for each day:
    day, monday, sunday, in_day and in_week (the bookings made on that day and
    in that week), day_full and week_full. leave_out is the booking that is being
    changed: it does not count.

    This only informs the user: sp_check_booking_rules decides, with the same function.
    """
    if g.user["role"] == "Librarian":       # they cannot book, so they have no limits
        return []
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
        (json.dumps([f"{day:%Y-%m-%d}" for day in days]), user_id, leave_out, user_id, leave_out))


def week_plan(room_id, settings, now, made, leave_out=0):
    """The calendar of one room: one column for every day that can be booked.

    All columns go from the earliest opening time of these days (0%, at the top) to the
    latest closing time (100%). made is what bookings_made() returns for these days.
    leave_out is the booking that is being changed: its own time is free for it.
    """
    first = now.replace(hour=0, minute=0, second=0)
    days = [{"date": day, "hours": opening_hours(day, settings), "blocks": []}
            for day in bookable_days(settings, now)]
    opens = min(minutes_of(day["hours"][0]) for day in days)
    closes = max(minutes_of(day["hours"][1]) for day in days)

    def block(kind, start, end, text):
        return week_block(kind, start, end, text, opens, closes)

    # A closed room is only shown if someone edits a booking that was made before
    if query("SELECT status FROM Room WHERE room_id = %s", (room_id,))[0]["status"] != "Active":
        for day in days:
            day["blocks"].append(block("limit", opens, closes, "This room cannot be booked at the moment"))

    # Days on which the user has no booking left. This block comes before the booked
    # times, so that they are drawn on top of it. For a librarian, made is empty.
    for day, limits in zip(days, made):
        if limits["day_full"] or limits["week_full"]:
            text = f"You have used all your bookings for this {'week' if limits['week_full'] else 'day'}"
            day["blocks"].append(block("limit", opens, closes, text))

    # On some days the library opens later or closes earlier, for example on a Saturday
    for day in days:
        day_opens, day_closes = [minutes_of(moment) for moment in day["hours"]]
        for start, end in ((opens, day_opens), (day_closes, closes)):
            if start < end:
                day["blocks"].append(block("closed", start, end, "The library is closed at this time"))

    # A booking can start between now and the same time on the last day. "later"
    # is about the start only: a booking may begin before it and end inside it.
    minute = minutes_of(now)
    if minute >= opens:       # + 1, because the current minute has already begun
        days[0]["blocks"].append(block("past", opens, minute + 1, f"Times before {now:%H:%M} are over"))
    if minute < closes:
        days[-1]["blocks"].append(block("later", minute, closes, f"Times after {now:%H:%M} cannot be booked yet"))

    # The bookings of this room, and the user's own bookings in every room. The
    # user's own come last, so they are drawn on top.
    user_id = g.user["user_id"]
    rows = query(f"SELECT b.room_id, r.room_name, b.start_time, b.end_time, {IS_MINE} "
                 "FROM Booking b JOIN Room r ON r.room_id = b.room_id "
                 "WHERE b.start_time >= %s AND b.start_time < %s "
                 "AND b.status IN ('Confirmed', 'CheckedIn') AND b.booking_id <> %s "
                 "HAVING b.room_id = %s OR is_mine ORDER BY is_mine, b.start_time",
                 (user_id, user_id, first, first + timedelta(days=len(days)), leave_out, room_id))
    for row in rows:
        start, end = row["start_time"], row["end_time"]
        text = f"{start:%H:%M} to {end:%H:%M}"
        text = f"Your booking in {row['room_name']}, {text}" if row["is_mine"] else f"Booked {text}"
        kind = ("busy " if row["room_id"] == room_id else "") + ("mine" if row["is_mine"] else "")
        days[(start - first).days]["blocks"].append(
            block(kind, minutes_of(start), minutes_of(end), text))

    return {"days": days, "opens": opens, "closes": closes,
            "now": percent(minute, opens, closes) if opens <= minute < closes else None,
            "hours": week_hours(opens, closes)}


def week_of_booking(booking, settings, now):
    """For librarians: the room of this booking from Monday to Sunday, only to look at.
    The booking itself is "chosen", the others are "busy"."""
    start = booking["start_time"].replace(hour=0, minute=0, second=0)
    monday = start - timedelta(days=start.weekday())
    rows = query("SELECT booking_id, start_time, end_time FROM Booking "
                 "WHERE room_id = %s AND start_time >= %s AND start_time < %s "
                 "AND (status IN ('Confirmed', 'CheckedIn', 'Completed') OR booking_id = %s) "
                 "ORDER BY booking_id = %s, start_time",      # this booking last, so it is on top
                 (booking["room_id"], monday, monday + timedelta(days=7),
                  booking["booking_id"], booking["booking_id"]))
    hours = [hours_of(weekday, settings) for weekday in range(7)]
    # The opening hours may have changed since a booking was made, so look at both
    opens = min([day[0] for day in hours] + [minutes_of(row["start_time"]) for row in rows])
    closes = max([day[1] for day in hours] + [minutes_of(row["end_time"]) for row in rows])

    days = []
    for weekday, (day_opens, day_closes) in enumerate(hours):
        blocks = [week_block("closed", first, last, "The library is closed at this time", opens, closes)
                  for first, last in ((opens, day_opens), (day_closes, closes)) if first < last]
        days.append({"date": monday + timedelta(days=weekday), "blocks": blocks})
    for row in rows:
        this = row["booking_id"] == booking["booking_id"]
        text = f"{row['start_time']:%H:%M} to {row['end_time']:%H:%M}"
        days[row["start_time"].weekday()]["blocks"].append(week_block(
            "chosen" if this else "busy", minutes_of(row["start_time"]), minutes_of(row["end_time"]),
            f"This booking, {text}" if this else f"Booked {text}", opens, closes))
    return {"days": days, "hours": week_hours(opens, closes), "today": now.date(),
            "now": percent(minutes_of(now), opens, closes) if opens <= minutes_of(now) < closes else None}


@bp.route("/rooms/calendar")
def calendar():
    """Only the calendar, not a whole page. calendar.js puts it into the
    booking form when the user chooses another room."""
    room_id = request.args.get("room", type=int)
    leave_out = request.args.get("leave_out", 0, type=int)
    rooms = query("SELECT r.room_name, r.floor, r.capacity, "
                  f"{AMENITIES} FROM Room r WHERE r.room_id = %s", (room_id,))
    if not rooms:
        abort(404)
    if leave_out and not query("SELECT booking_id FROM Booking WHERE booking_id = %s", (leave_out,)):
        abort(404)
    settings, now = get_settings(), mysql_now()
    made = bookings_made(bookable_days(settings, now), leave_out)
    return render_template("bookings/_week.html", room=rooms[0],
                           week=week_plan(room_id, settings, now, made, leave_out))
