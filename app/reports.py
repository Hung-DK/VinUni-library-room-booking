"""The reports page: how much the rooms are used.

The numbers come from the reporting views in views.sql. This page reads them
as lib_report, a MySQL account that can read those views and nothing else.
"""

from datetime import date, datetime, timedelta

from flask import Blueprint, render_template, request

from app.auth import check_role
from app.db import query
from app.rooms import get_settings, hours_of, mysql_now

bp = Blueprint("reports", __name__, url_prefix="/admin/reports")

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@bp.before_request
def librarians_only():
    """Runs before every page in this file."""
    return check_role("Librarian")


def report(sql, values=()):
    return query(sql, values, account="report")


# ---------- The period ----------

def read_date(name):
    """A date from the address, or None if it is missing or wrong."""
    try:
        return datetime.strptime(request.args.get(name, ""), "%Y-%m-%d").date()
    except ValueError:
        return None


def read_period(today, earliest):
    """The first and last day of the report: at most a year, and by default
    the last 30 days. Today is only included if asked for, because it is not
    over yet: its low numbers would look like a drop. earliest is the day of
    the first booking."""
    last = read_date("to") or today - timedelta(days=1)
    last = min(last, today)             # not in the future
    last = max(last, earliest)          # not before the first booking
    first = read_date("from") or last - timedelta(days=29)
    first = min(first, last)            # not after the last day
    first = max(first, earliest, last - timedelta(days=365))
    return first, last


# ---------- The numbers ----------

def percent(part, whole):
    return float(100 * part / whole) if whole else 0


def minutes_open(day, rooms):
    """How many minutes can be booked on this day? rooms is one row of vw_room_open_minutes,
    or the sum of several rows."""
    return rooms["open_minutes" if day["usage_date"].weekday() < 5 else "weekend_open_minutes"]


def read_days(first, last, active):
    """One row per day. A day without any booking is not in the view, so it gets zeros.

    active has the open minutes of all active rooms together. So the used minutes are
    also only those in active rooms. The other numbers are about all bookings.
    """
    rows = {row["usage_date"]: row for row in report("""
        SELECT u.usage_date, SUM(u.total_bookings) AS bookings, SUM(u.used_bookings) AS used,
               SUM(u.cancellations) AS cancelled, SUM(u.no_shows) AS no_shows,
               SUM(IF(r.status = 'Active', u.used_minutes, 0)) AS used_minutes
        FROM vw_daily_room_usage u JOIN vw_room_open_minutes r ON r.room_id = u.room_id
        WHERE u.usage_date BETWEEN %s AND %s
        GROUP BY u.usage_date""", (first, last))}
    nothing = {"bookings": 0, "used": 0, "cancelled": 0, "no_shows": 0, "used_minutes": 0}
    dates = [first + timedelta(days=number) for number in range((last - first).days + 1)]
    days = [{"usage_date": day, **rows.get(day, nothing)} for day in dates]
    for day in days:
        day["open_minutes"] = minutes_open(day, active)
        day["occupancy"] = percent(day["used_minutes"], day["open_minutes"])
    return days


def add_up(days):
    """The four main numbers for a list of days."""
    bookings = sum(day["bookings"] for day in days)
    return {"bookings": bookings,
            "occupancy": percent(sum(day["used_minutes"] for day in days),
                                 sum(day["open_minutes"] for day in days)),
            "no_show_rate": percent(sum(day["no_shows"] for day in days), bookings),
            "cancel_rate": percent(sum(day["cancelled"] for day in days), bookings)}


def read_hours(days, rooms):
    """How busy is each hour of the week? {hour: [Monday, ..., Sunday]} in percent.

    100 means that all active rooms were used during the whole hour. There is None instead
    of a number if the library is closed, or if this weekday is not in the period.
    """
    used = {(row["weekday"], row["hour_of_day"]): row["used_minutes"] for row in report("""
        SELECT WEEKDAY(usage_date) AS weekday, hour_of_day, SUM(used_minutes) AS used_minutes
        FROM vw_hourly_usage WHERE usage_date BETWEEN %s AND %s
        GROUP BY weekday, hour_of_day""", (days[0]["usage_date"], days[-1]["usage_date"]))}
    settings = get_settings()
    week = [hours_of(weekday, settings) for weekday in range(7)]
    first, last = min(opens for opens, _ in week), max(closes for _, closes in week)
    weekdays = [day["usage_date"].weekday() for day in days]
    hours = {}
    for hour in range(first // 60, (last + 59) // 60):      # until 21:00 and until 20:15 both end with hour 20
        hours[hour] = []
        for weekday, (opens, closes) in enumerate(week):
            minutes = 60 * rooms * weekdays.count(weekday)      # for example of all Mondays from 8:00 to 9:00
            is_open = opens < 60 * hour + 60 and closes > 60 * hour
            hours[hour].append(percent(used.get((weekday, hour), 0), minutes) if minutes and is_open else None)
    return hours


def find_busiest(hours):
    """The busiest hour of the week, or None if no room was used."""
    values = [(value, weekday, hour) for hour, row in hours.items()
              for weekday, value in enumerate(row) if value]
    if not values:
        return None
    value, weekday, hour = max(values)
    return {"value": value, "weekday": WEEKDAYS[weekday], "hour": hour}


def read_rooms(days):
    """The active rooms, the most used first. A room that is not active any more
    is in the list only if it had bookings in this period."""
    rooms = report("""
        SELECT r.room_name, r.open_minutes, r.weekend_open_minutes,
               COALESCE(SUM(u.total_bookings), 0) AS bookings,
               COALESCE(SUM(u.no_shows), 0) AS no_shows,
               COALESCE(SUM(u.used_minutes), 0) AS used_minutes,
               RANK() OVER (ORDER BY COALESCE(SUM(u.used_minutes), 0) DESC) AS place
        FROM vw_room_open_minutes r
        LEFT JOIN vw_daily_room_usage u ON u.room_id = r.room_id AND u.usage_date BETWEEN %s AND %s
        WHERE r.status = 'Active' OR u.room_id IS NOT NULL
        GROUP BY r.room_id, r.room_name, r.open_minutes, r.weekend_open_minutes
        ORDER BY place, r.room_name""", (days[0]["usage_date"], days[-1]["usage_date"]))
    for room in rooms:
        room["occupancy"] = percent(room["used_minutes"], sum(minutes_open(day, room) for day in days))
    return rooms


def read_months(today, earliest):
    """The last 12 months. A month is not full if it is not over yet, or if the
    first booking (on the day "earliest") was after its first day."""
    months = report("SELECT * FROM vw_monthly_usage ORDER BY usage_year DESC, usage_month DESC LIMIT 12")
    for month in months:
        first_day = date(month["usage_year"], month["usage_month"], 1)
        month["first_day"] = first_day
        month["not_full"] = first_day < earliest or first_day == today.replace(day=1)
        # Only two full months can be compared
        month_before = (first_day - timedelta(days=1)).replace(day=1)
        if month["not_full"] or month_before < earliest:
            month["change_from_previous_month"] = None
    return months


def read_years(today, earliest):
    years = report("SELECT * FROM vw_yearly_usage ORDER BY usage_year DESC")
    for year in years:
        year["not_full"] = date(year["usage_year"], 1, 1) < earliest or year["usage_year"] == today.year
    return years


@bp.route("/")
def index():
    today = mysql_now().date()
    earliest = report("SELECT MIN(usage_date) AS day FROM vw_daily_room_usage")[0]["day"]
    earliest = min(earliest or today, today)
    first, last = read_period(today, earliest)

    # The active rooms, and the minutes in one day in which they can be booked together
    active = report("SELECT COUNT(*) AS rooms, COALESCE(SUM(open_minutes), 0) AS open_minutes, "
                    "COALESCE(SUM(weekend_open_minutes), 0) AS weekend_open_minutes "
                    "FROM vw_room_open_minutes WHERE status = 'Active'")[0]
    days = read_days(first, last, active)
    hours = read_hours(days, active["rooms"])

    # The same number of days just before, to compare with
    length = timedelta(days=len(days))
    before = None
    if first - length >= earliest:
        before = add_up(read_days(first - length, last - length, active))

    yesterday = today - timedelta(days=1)
    presets = {f"Last {number} days": yesterday - timedelta(days=number - 1) for number in (7, 30, 90)}
    return render_template("reports.html", today=today, yesterday=yesterday, earliest=earliest,
                           first=first, last=last, presets=presets, days=days,
                           totals=add_up(days), before=before,
                           hours=hours, weekdays=WEEKDAYS, busiest=find_busiest(hours),
                           rooms=read_rooms(days),
                           # The rest of the page is about all time, not about the chosen period
                           months=read_months(today, earliest),
                           years=read_years(today, earliest),
                           ban_threshold=get_settings()["ban_threshold"],
                           # The page shows 10 people. The 11th tells if the list ends in a tie.
                           penalties=report("SELECT * FROM vw_user_penalties "
                                            "ORDER BY penalty_rank, full_name LIMIT 11"))
