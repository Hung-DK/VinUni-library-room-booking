"""When is each room free? Used by the home page and the room search."""

from datetime import timedelta

from app.db import query


def get_settings():
    rows = query("SELECT setting_key, setting_value FROM System_Setting")
    return {row["setting_key"]: row["setting_value"] for row in rows}


def to_minutes(text):
    """'08:30' becomes 510, the minutes since midnight."""
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def mysql_now():
    return query("SELECT NOW() AS now")[0]["now"]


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
