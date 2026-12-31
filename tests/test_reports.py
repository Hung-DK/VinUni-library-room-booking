"""The reports page.

The tests calculate every number again in Python from the bookings in the
tables. They do not use the views, so a mistake in a view is found too.
"""

import calendar
import html
import re
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import ROOT, text_of


@pytest.fixture
def today(admin_sql):
    return admin_sql("SELECT CURDATE() AS day")[0]["day"]


@pytest.fixture(params=[0, 5], ids=["all rooms open", "5 rooms closed"])
def closed_rooms(request, admin_sql):
    """Run a test twice: with the rooms as they are, and with some rooms closed later."""
    rooms = admin_sql("SELECT room_id FROM Room WHERE status = 'Active' ORDER BY room_id LIMIT %s", (request.param,))
    for room in rooms:
        admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room["room_id"],))
    yield
    for room in rooms:
        admin_sql("UPDATE Room SET status = 'Active' WHERE room_id = %s", (room["room_id"],))


@pytest.fixture
def older_bookings(request, admin_sql, room):
    """Add 15 months before the sample data, with 1 to 3 bookings each. The very first
    booking is on the day of the month that the test asks for. 0: add nothing."""
    first_day = request.param
    first = admin_sql("SELECT MIN(start_time) AS day FROM Booking")[0]["day"]
    for number in range(1, 16 if first_day else 0):
        year, month = divmod(12 * first.year + first.month - 1 - number, 12)
        day = first_day if number == 15 else 20
        for status in ("Completed", "NoShow", "Cancelled")[:number % 3 + 1]:
            admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                      "SELECT MIN(user_id), %s, %s, %s, 'Long ago', %s FROM `User`",
                      (room.id, f"{year}-{month + 1}-{day} 10:00", f"{year}-{month + 1}-{day} 11:15", status))
    yield
    admin_sql("DELETE FROM Booking_Log WHERE booking_id IN "
              "(SELECT booking_id FROM Booking WHERE room_id = %s)", (room.id,))
    admin_sql("DELETE FROM Booking WHERE room_id = %s", (room.id,))


@pytest.fixture
def bookings(admin_sql, room, today):
    """All bookings, and one more: somebody checked in yesterday, but not out. The sample
    data has such bookings only for today. is_open: is the room still active?"""
    yesterday = today - timedelta(days=1)
    admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
              "SELECT MIN(user_id), %s, TIMESTAMP(%s, '08:00'), TIMESTAMP(%s, '20:00'), 'All day', 'CheckedIn' "
              "FROM `User`", (room.id, yesterday, yesterday))
    yield admin_sql("SELECT b.booking_id, b.user_id, b.room_id, b.start_time, b.end_time, b.status, "
                    "r.status = 'Active' AS is_open FROM Booking b JOIN Room r ON r.room_id = b.room_id")
    admin_sql("DELETE FROM Booking_Log WHERE booking_id IN "
              "(SELECT booking_id FROM Booking WHERE room_id = %s)", (room.id,))
    admin_sql("DELETE FROM Booking WHERE room_id = %s", (room.id,))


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


def table(page, table_id):
    """The rows of a table on the page, each one a list of texts."""
    body = re.search(rf'id="{table_id}".*?<tbody>(.*?)</tbody>', page, re.S).group(1)
    return [[text_of(cell) for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
            for row in re.findall(r"<tr>(.*?)</tr>", body, re.S)]


def bars(page, table_id):
    """The lengths of the bars in a table, in percent."""
    body = re.search(rf'id="{table_id}".*?<tbody>(.*?)</tbody>', page, re.S).group(1)
    return [float(width) for width in re.findall(r'<rect width="([\d.]+)%"', body)]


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


def room_time(bookings, open_minutes):
    """The part of the opening hours of the active rooms that was used."""
    return percent(used_minutes(b for b in bookings if b["is_open"]), open_minutes)


def percent(part, whole):
    return f"{100 * part / whole:.1f}%"


def mysql_percent(part, whole):
    """The same for a number that a view has rounded. ROUND() makes 21.3 of 21.25, Python 21.2."""
    return f"{(2000 * part + whole) // (2 * whole) / 10:.1f}%"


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
    assert "Bookings of today that are still to come are counted, but not in the charts" in \
        text_of(read_report(first, today))


def test_odd_periods_are_corrected(read_report, today, bookings):
    yesterday, earliest = today - timedelta(days=1), min(b["start_time"] for b in bookings).date()
    for first, last, expected in [
            ("x", "2026-02-31", (yesterday - timedelta(days=29), yesterday)),       # not dates
            (yesterday, yesterday - timedelta(days=5), (yesterday - timedelta(days=5),) * 2),   # wrong order
            (today + timedelta(days=5), today + timedelta(days=9), (today, today)),     # in the future
            ("0001-01-01", yesterday, (earliest, yesterday)),       # before the first booking
            ("0001-01-01", "0001-01-01", (earliest, earliest))]:
        assert shows_period(read_report(first, last), *expected), (first, last)


@pytest.mark.parametrize("older_bookings", [1], indirect=True)
def test_a_report_is_about_one_year_at_most(older_bookings, read_report, today):
    yesterday = today - timedelta(days=1)
    assert shows_period(read_report("0001-01-01", yesterday), yesterday - timedelta(days=365), yesterday)


def test_period_buttons(read_report, today, bookings):
    """Follow all three buttons. The one that was used is dark blue."""
    yesterday, earliest = today - timedelta(days=1), min(b["start_time"] for b in bookings).date()

    def buttons(page):
        return re.findall(r'<a class="btn chip" (aria-current="true")?\s+href="([^"]+)">Last (\d+) days</a>', page)

    page = read_report()
    assert [(bool(chosen), days) for chosen, _, days in buttons(page)] == [(False, "7"), (True, "30"), (False, "90")]
    for _, address, days in buttons(page):
        address = parse_qs(urlsplit(html.unescape(address)).query)
        page = read_report(address["from"][0], address["to"][0])
        assert shows_period(page, max(today - timedelta(days=int(days)), earliest), yesterday)
        assert [number for chosen, _, number in buttons(page) if chosen] == [days]


# ---------- The numbers ----------

def test_numbers_per_day(closed_rooms, read_report, today, bookings, open_minutes):
    rows = table(read_report(), "days")
    assert len(rows) == 30
    for row, number in zip(rows, range(30, 0, -1)):
        date = today - timedelta(days=number)
        day = between(bookings, date, date)
        assert row == [f"{date:%a %d %b}", str(len(day)), str(count(day, "CheckedIn", "Completed")),
                       str(count(day, "Cancelled")), str(count(day, "NoShow")),
                       room_time(day, open_minutes)]


def test_main_numbers(closed_rooms, read_report, today, bookings, open_minutes):
    """The last 10 days, compared with the 10 days before them."""
    now = between(bookings, today - timedelta(days=10), today - timedelta(days=1))
    before = between(bookings, today - timedelta(days=20), today - timedelta(days=11))
    shown = tiles(read_report(today - timedelta(days=10), today - timedelta(days=1)))
    assert shown["Bookings"] == f"{len(now):,} The 10 days before: {len(before):,}"
    assert shown["Room time used"] == (f"{room_time(now, 10 * open_minutes)} The 10 days before: "
                                       f"{room_time(before, 10 * open_minutes)}")
    for name, status in (("No-shows", "NoShow"), ("Cancelled", "Cancelled")):
        assert shown[name] == (f"{percent(count(now, status), len(now))} The 10 days before: "
                               f"{percent(count(before, status), len(before))}")


def test_weekend_days_count_with_their_own_hours(short_weekend, read_report, today, bookings, admin_sql):
    """From 9:00 to 17:00 is 480 minutes, from 8:00 to 21:00 is 780."""
    dates = [today - timedelta(days=number) for number in range(30, 0, -1)]
    minutes = {date: 480 if date.weekday() in (5, 6) else 780 for date in dates}
    period = between(bookings, dates[0], dates[-1])
    active = {row["room_id"]: row["room_name"] for row in
              admin_sql("SELECT room_id, room_name FROM Room WHERE status = 'Active'")}
    page = read_report()
    assert [row[-1] for row in table(page, "days")] == [
        room_time(between(bookings, date, date), len(active) * minutes[date]) for date in dates]
    assert tiles(page)["Room time used"].startswith(room_time(period, len(active) * sum(minutes.values())))
    shares = {row[0].split(". ")[1]: row[2] for row in table(page, "rooms")}
    for room_id, name in active.items():
        assert shares[name] == percent(used_minutes(b for b in period if b["room_id"] == room_id),
                                       sum(minutes.values())), name


def test_occupancy_in_the_view_uses_the_hours_of_the_day(short_weekend, admin_sql):
    rows = admin_sql("SELECT usage_date, used_minutes, occupancy_pct FROM vw_daily_room_usage")
    assert {row["usage_date"].weekday() for row in rows} == set(range(7))
    for row in rows:
        minutes = 480 if row["usage_date"].weekday() in (5, 6) else 780
        assert float(row["occupancy_pct"]) == pytest.approx(100 * float(row["used_minutes"]) / minutes, abs=0.051)


def test_one_day_is_compared_with_the_day_before(read_report, today, bookings):
    day = today - timedelta(days=5)
    now, before = (len(between(bookings, date, date)) for date in (day, day - timedelta(days=1)))
    assert tiles(read_report(day, day))["Bookings"] == f"{now} The day before: {before}"


def test_comparison_needs_enough_earlier_bookings(read_report, bookings):
    """Before the second 10 days there are just enough days to compare with."""
    earliest = min(b["start_time"] for b in bookings).date()
    first = earliest + timedelta(days=10)
    assert "The 10 days before:" in read_report(first, first + timedelta(days=9))
    first -= timedelta(days=1)
    assert "days before:" not in read_report(first, first + timedelta(days=9))
    assert f"There are no bookings before {earliest:%d %B %Y}" in read_report(earliest, first)


def test_charts_use_the_table_on_the_page(read_report):
    """reports.js reads its numbers from the columns of the table per day."""
    page = read_report()
    names = re.findall(r'<th scope="col">(.*?)</th>', page.split('id="days"')[1].split("</thead>")[0])
    script = (ROOT / "app/static/reports.js").read_text(encoding="utf-8")
    lines = re.findall(r'label: "([^"]+)",\s+data: column\((\d)\)', script)
    assert [label for label, _ in lines] == ["Used", "Cancelled", "No-shows", "Room time used"]
    assert [label for label, _ in lines] == [names[int(number)] for _, number in lines]
    for chart in ("bookings-chart", "time-chart"):
        assert f'id="{chart}"' in page
    assert "vendor/chart.umd.js" in page and "reports.js" in page
    # Screen readers can list the tables of a page, so each one has a name
    assert all("aria-label=" in table for table in re.findall("<table[^>]*>", page))


def minutes_in_hour(booking, hour):
    """How many minutes of this booking are between hour:00 and the next full hour."""
    start = booking["start_time"].hour * 60 + booking["start_time"].minute
    end = booking["end_time"].hour * 60 + booking["end_time"].minute
    return max(min(end, 60 * hour + 60) - max(start, 60 * hour), 0)


@pytest.mark.parametrize("opens, closes, first, last", [
    ("08:00", "21:00", 8, 20), ("08:30", "20:15", 8, 20), ("09:00", "17:00", 9, 16)])
def test_busiest_hours(closed_rooms, read_report, today, bookings, admin_sql, open_from, opens, closes, first, last):
    open_from(opens, closes)
    rooms = admin_sql("SELECT COUNT(*) AS n FROM Room WHERE status = 'Active'")[0]["n"]
    dates = [today - timedelta(days=number) for number in range(1, 31)]
    used = [b for b in between(bookings, dates[-1], dates[0])
            if b["status"] in ("CheckedIn", "Completed") and b["is_open"]]
    page = read_report()
    names = re.findall(r'<abbr title="(\w+)">(\w+)</abbr>', page)
    assert names == [(name, name[:3]) for name in calendar.day_name]
    rows = table(page, "hours")
    assert [row[0] for row in rows] == [f"{hour}:00" for hour in range(first, last + 1)]

    values = {}
    for row, hour in zip(rows, range(first, last + 1)):
        for weekday, shown in enumerate(row[1:]):
            minutes = sum(minutes_in_hour(b, hour) for b in used if b["start_time"].weekday() == weekday)
            days = sum(date.weekday() == weekday for date in dates)
            values[hour, weekday] = 100 * minutes / (rooms * days * 60)     # 100: all rooms, the whole hour
            assert shown == f"{values[hour, weekday]:.0f}", (hour, weekday)
    # The sentence names the busiest hour, or one of them if there are two
    assert any(f"The busiest time is {calendar.day_name[weekday]} from {hour}:00 to {hour + 1}:00: "
               f"{value:.0f}% of the room time is used." in text_of(page)
               for (hour, weekday), value in values.items() if value == max(values.values()))
    # The busiest hour has the darkest of the 8 colours, and the others follow in proportion
    colours = [int(colour) for colour in re.findall(r'<td class="heat-(\d)">\d+</td>', page)]
    numbers = [round(value) for value in values.values()]
    assert colours == [round(7 * number / max(numbers)) for number in numbers]


def test_closed_hours_have_no_number(short_weekend, read_report):
    """From 8:00 to 9:00 and from 17:00 on, the library is only open from Monday to Friday."""
    for hour, *values in table(read_report(), "hours"):
        closed = int(hour.split(":")[0]) not in range(9, 17)
        assert [text == "–" for text in values] == [False] * 5 + [closed] * 2, hour


def test_weekdays_outside_the_period_have_no_number(read_report, today):
    """One single day fills one column. The others say nothing instead of 0%."""
    day = today - timedelta(days=3)
    for row in table(read_report(day, day), "hours"):
        assert [text == "–" for text in row[1:]] == [number != day.weekday() for number in range(7)]


def test_most_used_rooms(closed_rooms, read_report, today, bookings, admin_sql):
    period = between(bookings, today - timedelta(days=30), today - timedelta(days=1))
    page = read_report()
    rows = table(page, "rooms")
    minutes, expected = [], {}
    for room in admin_sql("SELECT room_id, room_name, status FROM Room"):
        mine = [b for b in period if b["room_id"] == room["room_id"]]
        if room["status"] == "Active" or mine:
            share = percent(used_minutes(mine), 30 * 780) if room["status"] == "Active" else "Not active"
            minutes.append(used_minutes(mine))
            expected[room["room_name"]] = (used_minutes(mine), share, str(len(mine)), str(count(mine, "NoShow")))

    assert len(rows) == len(expected)
    for name, _, share, booked, no_shows in rows:
        place, room = name.split(". ")
        used = expected[room][0]
        assert (share, booked, no_shows) == expected[room][1:], room
        assert int(place) == 1 + sum(other > used for other in minutes), room
    places = [int(row[0].split(".")[0]) for row in rows]
    assert places == sorted(places)
    # The most used room has the longest bar. A room that is closed now has an empty bar.
    lengths = [0 if row[2] == "Not active" else expected[row[0].split(". ")[1]][0] for row in rows]
    assert bars(page, "rooms") == pytest.approx([100 * used / max(lengths) for used in lengths], abs=0.051)


@pytest.mark.parametrize("older_bookings", [1], indirect=True)
def test_a_day_without_any_booking(older_bookings, read_report, admin_sql):
    """There is no busiest hour and no most used room, so nothing is dark and all bars are empty."""
    day = admin_sql("SELECT MIN(start_time) AS first FROM Booking")[0]["first"].date() + timedelta(days=1)
    page = read_report(day, day)
    assert tiles(page)["Bookings"].startswith("0") and "The busiest time" not in page
    assert set(re.findall(r'class="heat-(\d)"', page)) == {"0"} and set(bars(page, "rooms")) == {0}


def test_equally_used_rooms_share_a_place(read_report, room, admin_sql):
    """Nobody has booked these two rooms. A closed room without bookings is not in the list."""
    try:
        for name, status in (("Twin", "Active"), ("Old twin", "Inactive")):
            admin_sql("INSERT INTO Room (room_name, floor, capacity, checkin_code, status) "
                      "VALUES (%s, 9, 4, %s, %s)", (name, name, status))
        rows = [row[0].split(". ") for row in table(read_report(), "rooms")]
        places = {name: int(place) for place, name in rows}
        assert places["Twin"] == places[room.name]
        assert "Old twin" not in places
    finally:
        admin_sql("DELETE FROM Room WHERE room_name IN ('Twin', 'Old twin')")


# ---------- All bookings so far ----------

@pytest.fixture
def past(admin_sql, bookings):
    """Only the bookings that have started: the others can still change."""
    now = admin_sql("SELECT NOW() AS now")[0]["now"]
    return [b for b in bookings if b["start_time"] < now]


@pytest.mark.parametrize("older_bookings", [0, 1, 10], indirect=True)
def test_months(older_bookings, read_report, today, past):
    months = {}
    for booking in past:
        months.setdefault(booking["start_time"].date().replace(day=1), []).append(booking)
    first_booking = min(b["start_time"] for b in past).date()

    def is_full(month):
        return first_booking <= month < today.replace(day=1)

    expected, this_year = [], {}
    for month in sorted(months):
        mine, before = months[month], (month - timedelta(days=1)).replace(day=1)
        this_year[month.year] = this_year.get(month.year, 0) + len(mine)
        change = f"{len(mine) - len(months[before]):+,}" if is_full(month) and is_full(before) else "–"
        expected.append([f"{month:%b %Y}{'' if is_full(month) else '*'}", "", f"{len(mine):,}", change,
                         mysql_percent(count(mine, "NoShow"), len(mine)), f"{this_year[month.year]:,}"])
    page = read_report()
    assert table(page, "months") == expected[::-1][:12]
    shown = [len(months[month]) for month in sorted(months)][::-1][:12]
    assert bars(page, "months") == pytest.approx([100 * number / max(shown) for number in shown], abs=0.051)


@pytest.mark.parametrize("older_bookings", [0, 1, 10], indirect=True)
def test_years(older_bookings, read_report, today, past):
    first_booking = min(b["start_time"] for b in past).date()
    expected = []
    for year in sorted({b["start_time"].year for b in past}, reverse=True):
        mine = [b for b in past if b["start_time"].year == year]
        star = "" if first_booking <= date(year, 1, 1) and year < today.year else "*"
        expected.append([f"{year}{star}", f"{len(mine):,}", f"{used_minutes(mine) / 60:,.0f}",
                         str(count(mine, "NoShow")), str(count(mine, "Cancelled"))])
    assert table(read_report(), "years") == expected


def test_people_with_the_most_penalties(read_report, admin_sql):
    now = admin_sql("SELECT NOW() AS now")[0]["now"]
    settings = {row["setting_key"]: row["setting_value"] for row in admin_sql("SELECT * FROM System_Setting")}
    window = int(settings["ban_window_days"])
    names = {u["user_id"]: u["full_name"] for u in admin_sql("SELECT user_id, full_name FROM `User`")}
    last_ban = {}
    for ban in admin_sql("SELECT user_id, end_date FROM Ban"):
        last_ban[ban["user_id"]] = max(ban["end_date"], last_ban.get(ban["user_id"], ban["end_date"]))
    dates = {}
    for penalty in admin_sql("SELECT b.user_id, p.created_at FROM Penalty p JOIN Booking b USING (booking_id)"):
        dates.setdefault(penalty["user_id"], []).append(penalty["created_at"])

    expected = []
    for user, given in dates.items():
        ban_end = last_ban.get(user)
        counted = sum(day >= now - timedelta(days=window) and (ban_end is None or day >= ban_end) for day in given)
        place = 1 + sum(len(other) > len(given) for other in dates.values())
        expected.append((place, names[user], str(len(given)),
                         "Banned" if ban_end and ban_end > now else f"{counted} of {settings['ban_threshold']}"))
    expected = sorted(expected, key=lambda row: row[0])
    page = read_report()
    rows = table(page, "penalties")
    assert len(rows) == min(10, len(expected))
    shown = [(int(name.split(". ")[0]), name.split(". ")[1], total, counted) for name, total, counted in rows]
    assert [row[0] for row in shown] == [row[0] for row in expected[:len(rows)]]
    assert set(shown) <= set(expected)

    # Each name leads to the page of this person
    links = re.findall(r'href="/admin/users/(\d+)">(.*?)</a>', page.split('id="penalties"')[1])
    assert [(html.unescape(name), str(len(dates[int(user)]))) for user, name in links] == \
        [(name, total) for _, name, total, _ in shown]
    assert all(names[int(user)] == html.unescape(name) for user, name in links)

    # The list ends after 10 people, also if the next ones have as many penalties
    more = len(expected) > 10 and expected[10][0] == expected[9][0]
    assert (f"More people have {expected[9][2]} penalties" in text_of(page)) == more


def test_a_tie_at_the_end_of_the_penalties_is_mentioned(read_report, admin_sql, make_user, room, today):
    """10 people have more penalties than anybody else. Then an 11th person has as many."""
    most = admin_sql("SELECT MAX(total_penalties) AS n FROM vw_user_penalties")[0]["n"]

    def add_person():
        user = make_user()
        for number in range(1, most + 2):
            day = today - timedelta(days=number)
            admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                      "VALUES (%s, %s, TIMESTAMP(%s, '10:00'), TIMESTAMP(%s, '11:00'), 'Missed', 'NoShow')",
                      (user.id, room.id, day, day))
            admin_sql("INSERT INTO Penalty (booking_id, reason) VALUES (LAST_INSERT_ID(), 'NoShow')")
    try:
        for _ in range(10):
            add_person()
        assert "More people have" not in text_of(read_report())
        add_person()
        assert f"More people have {most + 1} penalties" in text_of(read_report())
    finally:
        mine = "(SELECT booking_id FROM Booking WHERE room_id = %s)"
        admin_sql(f"DELETE FROM Penalty WHERE booking_id IN {mine}", (room.id,))
        admin_sql(f"DELETE FROM Booking_Log WHERE booking_id IN {mine}", (room.id,))
        admin_sql("DELETE FROM Ban WHERE user_id IN (SELECT user_id FROM Booking WHERE room_id = %s)", (room.id,))
        admin_sql("DELETE FROM Booking WHERE room_id = %s", (room.id,))
