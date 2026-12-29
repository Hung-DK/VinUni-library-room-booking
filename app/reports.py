"""The reports page: how much the rooms are used.

The numbers come from the reporting views in views.sql. This page reads them
as lib_report, a MySQL account that can read those views and nothing else.
"""

from datetime import datetime, timedelta

from flask import Blueprint, render_template, request

from app.auth import role_required
from app.db import query
from app.rooms import mysql_now

bp = Blueprint("reports", __name__, url_prefix="/admin/reports")


@bp.before_request
@role_required("Librarian")
def librarians_only():
    """Runs before every page in this file."""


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
    over yet: its low numbers would look like a drop."""
    last = max(min(read_date("to") or today - timedelta(days=1), today), earliest)
    first = min(read_date("from") or last - timedelta(days=29), last)
    return max(first, earliest, last - timedelta(days=365)), last


# ---------- The numbers ----------

def percent(part, whole):
    return 100 * part / whole if whole else 0


def read_days(first, last, open_minutes):
    """One row per day. A day without any booking is not in the view, so it gets zeros."""
    rows = {row["usage_date"]: row for row in report("""
        SELECT usage_date, SUM(total_bookings) AS bookings, SUM(used_bookings) AS used,
               SUM(cancellations) AS cancelled, SUM(no_shows) AS no_shows,
               SUM(used_minutes) AS used_minutes
        FROM vw_daily_room_usage WHERE usage_date BETWEEN %s AND %s
        GROUP BY usage_date""", (first, last))}
    nothing = {"bookings": 0, "used": 0, "cancelled": 0, "no_shows": 0, "used_minutes": 0}
    dates = [first + timedelta(days=number) for number in range((last - first).days + 1)]
    days = [{"usage_date": date, **rows.get(date, nothing)} for date in dates]
    for day in days:
        day["occupancy"] = percent(day["used_minutes"], open_minutes)
    return days


def add_up(days, open_minutes):
    """The four main numbers for a list of days."""
    bookings = sum(day["bookings"] for day in days)
    return {"bookings": bookings,
            "occupancy": percent(sum(day["used_minutes"] for day in days), open_minutes * len(days)),
            "no_show_rate": percent(sum(day["no_shows"] for day in days), bookings),
            "cancel_rate": percent(sum(day["cancelled"] for day in days), bookings)}


@bp.route("/")
def index():
    today = mysql_now().date()
    earliest = report("SELECT MIN(usage_date) AS day FROM vw_daily_room_usage")[0]["day"]
    earliest = min(earliest or today, today)
    first, last = read_period(today, earliest)

    # The minutes in one day in which all rooms together can be booked
    open_minutes = report("SELECT SUM(open_minutes) AS total FROM vw_room_open_minutes")[0]["total"] or 0
    days = read_days(first, last, open_minutes)

    # The same number of days just before, to compare with
    length = timedelta(days=len(days))
    before = None
    if first - length >= earliest:
        before = add_up(read_days(first - length, last - length, open_minutes), open_minutes)

    yesterday = today - timedelta(days=1)
    presets = {f"Last {number} days": yesterday - timedelta(days=number - 1) for number in (7, 30, 90)}
    return render_template("reports.html", today=today, yesterday=yesterday, earliest=earliest,
                           first=first, last=last, presets=presets, days=days,
                           totals=add_up(days, open_minutes), before=before)
