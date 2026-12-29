"""When is each room free? The day bars, and the week calendar of one room."""

from datetime import timedelta

from flask import Blueprint, abort, g, render_template, request

from app.auth import login_required
from app.db import query

bp = Blueprint("rooms", __name__)


def get_settings():
    rows = query("SELECT setting_key, setting_value FROM System_Setting")
    return {row["setting_key"]: row["setting_value"] for row in rows}


def to_minutes(text):
    """'08:30' becomes 510, the minutes since midnight."""
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def mysql_now():
    return query("SELECT NOW() AS now")[0]["now"]


def bookable_days(settings, now):
    """Every day that can be booked: today, as the time it is now, and then the
    start of each next day."""
    midnight = now.replace(hour=0, minute=0, second=0)
    return [now] + [midnight + timedelta(days=number)
                    for number in range(1, int(settings["max_advance_days"]) + 1)]


def day_plan(day, settings, now, chosen=None):
    """Everything the day bars need to draw one day.

    A bar goes from opening time (0%) to closing time (100%). chosen is the
    (start, end) the user searched for.
    """
    opens, closes = to_minutes(settings["open_time"]), to_minutes(settings["close_time"])

    def percent(minutes):
        return round(100 * (minutes - opens) / max(closes - opens, 1), 2)

    def block(start, end):
        left = percent(start.hour * 60 + start.minute)
        return {"left": left, "width": round(percent(end.hour * 60 + end.minute) - left, 2),
                "start": start, "end": end}

    first = day.replace(hour=0, minute=0, second=0, microsecond=0)
    busy = {}      # room_id -> its bookings on this day, in order
    for row in query("SELECT room_id, start_time, end_time FROM Booking "
                     "WHERE start_time >= %s AND start_time < %s "
                     "AND status IN ('Confirmed', 'CheckedIn') ORDER BY start_time",
                     (first, first + timedelta(days=1))):
        busy.setdefault(row["room_id"], []).append(block(row["start_time"], row["end_time"]))

    now_percent = percent(now.hour * 60 + now.minute)
    is_open = now.date() == day.date() and 0 <= now_percent < 100
    return {"busy": busy, "chosen": block(*chosen) if chosen else None,
            "now": now_percent if is_open else None,
            "hours": [(percent(60 * hour), f"{hour}:00") for hour in range(24)
                      if opens <= 60 * hour < closes and hour % 2 == 0]}


# ---------- The week calendar on the booking page ----------

def week_plan(room_id, settings, now, leave_out=0):
    """The calendar of one room: one column for every day that can be booked.

    A column goes from opening time (0%, at the top) to closing time (100%).
    leave_out is the booking that is being changed: its own time is free for it.
    """
    opens, closes = to_minutes(settings["open_time"]), to_minutes(settings["close_time"])

    def percent(minutes):
        return round(100 * (minutes - opens) / max(closes - opens, 1), 2)

    def block(kind, start, end, text):
        """A coloured part of a day. kind is its CSS class; start and end are
        minutes since midnight."""
        return {"kind": kind, "start": start, "end": end, "text": text,
                "top": percent(start), "height": round(percent(end) - percent(start), 2)}

    first = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = [{"date": day, "blocks": []} for day in bookable_days(settings, now)]

    # A booking can start between now and the same time on the last day. "later"
    # is about the start only: a booking may begin before it and end inside it.
    minute = now.hour * 60 + now.minute
    if minute >= opens:       # + 1, because the current minute has already begun
        days[0]["blocks"].append(block("past", opens, minute + 1, f"Times before {now:%H:%M} are over"))
    if minute < closes:
        days[-1]["blocks"].append(block("later", minute, closes, f"Times after {now:%H:%M} cannot be booked yet"))

    # The bookings of this room, and the user's own bookings in every room. The
    # user's own come last, so they are drawn on top.
    user_id = g.user["user_id"]
    rows = query("SELECT b.room_id, r.room_name, b.start_time, b.end_time, "
                 "b.user_id = %s OR EXISTS (SELECT * FROM Booking_Member m "
                 "    WHERE m.booking_id = b.booking_id AND m.user_id = %s) AS is_mine "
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
            block(kind, start.hour * 60 + start.minute, end.hour * 60 + end.minute, text))

    return {"days": days, "opens": opens, "closes": closes,
            "now": percent(minute) if opens <= minute < closes else None,
            "hours": [(percent(60 * hour), f"{hour}:00") for hour in range(25)
                      if opens <= 60 * hour <= closes]}


@bp.route("/rooms/calendar")
@login_required
def calendar():
    """Only the calendar, not a whole page. calendar.js puts it into the
    booking form when the user chooses another room."""
    room_id = request.args.get("room", type=int)
    if not query("SELECT room_id FROM Room WHERE room_id = %s", (room_id,)):
        abort(404)
    week = week_plan(room_id, get_settings(), mysql_now(), request.args.get("leave_out", 0, type=int))
    return render_template("bookings/_week.html", week=week)
