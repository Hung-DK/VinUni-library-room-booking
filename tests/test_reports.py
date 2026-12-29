"""The reports page.

The tests calculate every number again in Python from the bookings in the
tables. They do not use the views, so a mistake in a view is found too.
"""

import html
import re
from datetime import timedelta

import pytest


@pytest.fixture
def today(admin_sql):
    return admin_sql("SELECT CURDATE() AS day")[0]["day"]


@pytest.fixture
def bookings(admin_sql):
    return admin_sql("SELECT booking_id, user_id, room_id, start_time, end_time, status FROM Booking")


@pytest.fixture
def open_minutes(admin_sql):
    """In one day, all active rooms together: open from 8:00 to 21:00 is 780 minutes."""
    return 780 * admin_sql("SELECT COUNT(*) AS n FROM Room WHERE status = 'Active'")[0]["n"]


@pytest.fixture
def read_report(make_user):
    """Open the reports page as a librarian."""
    client = make_user("Librarian").client

    def read(first="", last=""):
        reply = client.get("/admin/reports/", query_string={"from": first, "to": last})
        assert reply.status_code == 200
        return reply.text
    return read


def text_of(part):
    """The visible text of a piece of HTML, with single spaces."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", part)).split())


def table(page, table_id):
    """The rows of a table on the page, each one a list of texts."""
    body = re.search(rf'id="{table_id}".*?<tbody>(.*?)</tbody>', page, re.S).group(1)
    return [[text_of(cell) for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
            for row in re.findall(r"<tr>(.*?)</tr>", body, re.S)]


def tiles(page):
    """The main numbers on the page: {name: text}."""
    return {text_of(name): text_of(value) for name, value in
            re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", page, re.S)}


def between(bookings, first, last):
    return [b for b in bookings if first <= b["start_time"].date() <= last]


def count(bookings, *statuses):
    return sum(b["status"] in statuses for b in bookings)


def used_minutes(bookings):
    return sum((b["end_time"] - b["start_time"]).seconds // 60 for b in bookings
               if b["status"] in ("CheckedIn", "Completed"))


def percent(part, whole):
    return f"{100 * part / whole:.1f}%"


# ---------- The period ----------

def shows_period(page, first, last):
    return f"{first:%d %B %Y} to {last:%d %B %Y}: {(last - first).days + 1} day" in text_of(page)


def test_starts_with_the_last_30_full_days(read_report, today):
    page = read_report()
    assert shows_period(page, today - timedelta(days=30), today - timedelta(days=1))
    assert "Today is not over yet" not in page


def test_chosen_period(read_report, today):
    first, last = today - timedelta(days=20), today - timedelta(days=11)
    page = read_report(first, last)
    assert shows_period(page, first, last) and len(table(page, "days")) == 10
    assert shows_period(read_report(last, last), last, last)
    assert "Today is not over yet" in read_report(first, today)


def test_odd_periods_are_corrected(read_report, today, bookings):
    yesterday, earliest = today - timedelta(days=1), min(b["start_time"] for b in bookings).date()
    for first, last, expected in [
            ("x", "2026-02-31", (yesterday - timedelta(days=29), yesterday)),       # not dates
            (yesterday, yesterday - timedelta(days=5), (yesterday - timedelta(days=5),) * 2),   # wrong order
            (today + timedelta(days=5), today + timedelta(days=9), (today, today)),     # in the future
            ("0001-01-01", yesterday, (earliest, yesterday)),       # before the first booking
            ("0001-01-01", "0001-01-01", (earliest, earliest))]:
        assert shows_period(read_report(first, last), *expected), (first, last)


# ---------- The numbers ----------

def test_numbers_per_day(read_report, today, bookings, open_minutes):
    rows = table(read_report(), "days")
    assert len(rows) == 30
    for row, number in zip(rows, range(30, 0, -1)):
        date = today - timedelta(days=number)
        day = between(bookings, date, date)
        assert row == [f"{date:%a %d %b}", str(len(day)), str(count(day, "CheckedIn", "Completed")),
                       str(count(day, "Cancelled")), str(count(day, "NoShow")),
                       percent(used_minutes(day), open_minutes)]


def test_main_numbers(read_report, today, bookings, open_minutes):
    """The last 10 days, compared with the 10 days before them."""
    now = between(bookings, today - timedelta(days=10), today - timedelta(days=1))
    before = between(bookings, today - timedelta(days=20), today - timedelta(days=11))
    shown = tiles(read_report(today - timedelta(days=10), today - timedelta(days=1)))
    assert shown["Bookings"] == f"{len(now):,} 10 days before: {len(before):,}"
    assert shown["Room time used"] == (f"{percent(used_minutes(now), 10 * open_minutes)} 10 days before: "
                                       f"{percent(used_minutes(before), 10 * open_minutes)}")
    for name, status in (("No-shows", "NoShow"), ("Cancelled", "Cancelled")):
        assert shown[name] == (f"{percent(count(now, status), len(now))} 10 days before: "
                               f"{percent(count(before, status), len(before))}")


def test_no_comparison_without_earlier_bookings(read_report, today, bookings):
    earliest = min(b["start_time"] for b in bookings).date()
    page = read_report(earliest, today - timedelta(days=1))
    assert f"There are no bookings before {earliest:%d %B %Y}" in page and "days before" not in page


def test_charts_use_the_table_on_the_page(read_report):
    """reports.js reads its numbers from these columns, so their order matters."""
    page = read_report()
    names = re.findall(r'<th scope="col">(.*?)</th>', page.split('id="days"')[1].split("</thead>")[0])
    assert names == ["Day", "Bookings", "Used", "Cancelled", "No-shows", "Room time used"]
    for chart in ("bookings-chart", "time-chart"):
        assert f'id="{chart}"' in page
    assert "vendor/chart.umd.js" in page and "reports.js" in page
