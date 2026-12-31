"""The week calendar on the booking page."""

import html
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import mysql.connector
import pytest
from conftest import ROOT, post
from flask import g

from app.bookings import first_free_hour, form_choices, next_hour
from app.rooms import get_settings, to_minutes, week_plan


@pytest.fixture
def student(make_user):
    return make_user("Student")


@pytest.fixture
def busy_room(admin_sql):
    """The room with the most bookings in the next days."""
    return admin_sql("SELECT room_id FROM Booking WHERE status = 'Confirmed' AND start_time > NOW() "
                     "GROUP BY room_id ORDER BY COUNT(*) DESC LIMIT 1")[0]["room_id"]


def read_calendar(page):
    """{'2026-12-31': [(kind, start, end, text), ...]}, with the times in minutes."""
    days = {}
    for date, inside in re.findall(r'data-date="([\d-]+)"(.*?)</svg>', page, re.S):
        days[date] = [(kind, int(start), int(end), html.unescape(text)) for kind, start, end, text in
                      re.findall(r'<rect class="([\w ]+)" [^>]*data-start="(\d+)" data-end="(\d+)">'
                                 r"<title>(.*?)</title>", inside, re.S)]
    return days


def minutes(moment):
    return moment.hour * 60 + moment.minute


def is_free(blocks, start, end):
    """The decision of calendar.js, written again in Python. The user's own bookings in other
    rooms are only a hint. These tests do not run calendar.js. The times are in minutes."""
    return not any(begin < start if kind == "later" else begin < end and stop > start
                   for kind, begin, stop, _ in blocks if kind != "mine")


def test_one_column_for_every_day_that_can_be_booked(student, setting, now, busy_room):
    for days_ahead in (7, 0, 14):
        setting("max_advance_days", days_ahead)
        days = read_calendar(student.client.get(f"/rooms/calendar?room={busy_room}").text)
        assert list(days) == [f"{now + timedelta(days=number):%Y-%m-%d}" for number in range(days_ahead + 1)]


def test_shows_the_booked_times_of_this_room_only(student, busy_room, admin_sql):
    days = read_calendar(student.client.get(f"/rooms/calendar?room={busy_room}").text)
    for date, blocks in days.items():
        rows = admin_sql("SELECT start_time, end_time FROM Booking WHERE room_id = %s AND DATE(start_time) = %s "
                         "AND status IN ('Confirmed', 'CheckedIn') ORDER BY start_time", (busy_room, date))
        assert [block for block in blocks if block[0] == "busy "] == [
            ("busy ", minutes(row["start_time"]), minutes(row["end_time"]),
             f"Booked {row['start_time']:%H:%M} to {row['end_time']:%H:%M}") for row in rows]


@pytest.mark.parametrize("weekend", [("08:00", "21:00"), ("09:00", "17:00"), ("07:00", "22:30")])
def test_agrees_with_the_room_search_for_the_whole_week(student, busy_room, admin_sql, setting, weekend):
    """Ask the procedure about every quarter of an hour: is this room free for one hour? If the weekend
    has longer hours than the other days, these days have closed hours in the calendar."""
    setting("weekend_open_time", weekend[0])
    setting("weekend_close_time", weekend[1])
    admin_sql("CALL sp_close_expired_bookings()")       # the event does this every minute
    page = student.client.get(f"/rooms/calendar?room={busy_room}").text
    opens, closes = min(480, to_minutes(weekend[0])), max(1260, to_minutes(weekend[1]))
    assert f'data-opens="{opens}" data-closes="{closes}"' in page
    days = read_calendar(page)
    now = admin_sql("SELECT NOW() AS now")[0]["now"]
    first = now.replace(hour=0, minute=0, second=0, microsecond=0)
    checked = 0
    for number, (date, blocks) in enumerate(days.items()):
        for minute in range(opens, closes - 59, 15):
            start = first + timedelta(days=number, minutes=minute)
            if min(abs(start - now), abs(start - now - timedelta(days=7))) < timedelta(seconds=5):
                continue        # the time could pass during this test
            try:
                rooms = admin_sql("CALL sp_search_rooms(%s, %s, 1, '[]')", (start, start + timedelta(hours=1)))
            except mysql.connector.Error as error:
                assert error.errno == 1644
                rooms = []
            found = busy_room in [room["room_id"] for room in rooms]
            assert is_free(blocks, minute, minute + 60) == found, start
            checked += 1
    assert checked > 385


@pytest.mark.parametrize("clock", ["07:59:59", "08:00:00", "08:00:01", "12:14:59", "12:15:30",
                                   "20:59:59", "21:00:01", "23:59:59"])
def test_first_and_last_possible_start(app, student, room, now, clock):
    """A booking can start from now until the same time a week later, whatever time it is now."""
    hour, minute, second = map(int, clock.split(":"))
    now = now.replace(hour=hour, minute=minute, second=second)
    with app.test_request_context():
        g.user = {"user_id": student.id, "role": "Student"}
        days = week_plan(room.id, get_settings(), now, made=[])["days"]
    for day in days:
        midnight = day["date"].replace(hour=0, minute=0, second=0)
        blocks = [(block["kind"], block["start"], block["end"], block["text"]) for block in day["blocks"]]
        for start in range(480, 1260, 15):
            moment = midnight + timedelta(minutes=start)
            # In the second in which it is 08:00:00, a start at 08:00 is just not over yet
            possible = now < moment <= now + timedelta(days=7)
            assert is_free(blocks, start, start + 15) == possible, moment


def add_booking(admin_sql, user, room, start, hours=1, status="Confirmed", members=()):
    """Put a booking into the table directly, as preparation. Returns its id."""
    admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
              "VALUES (%s, %s, %s, %s, 'Secret purpose', %s)",
              (user.id, room.id, start, start + timedelta(hours=hours), status))
    booking_id = admin_sql("SELECT LAST_INSERT_ID() AS id")[0]["id"]
    for member in members:
        admin_sql("INSERT INTO Booking_Member (booking_id, user_id) VALUES (%s, %s)", (booking_id, member.id))
    return booking_id


def test_one_label_for_two_of_my_bookings_at_the_same_time(student, room, busy_room, admin_sql, tomorrow_at):
    for other_room, start, labels in ((room.id, 10, 1), (busy_room, 10.5, 1), (room.id, 12, 2)):
        add_booking(admin_sql, student, SimpleNamespace(id=other_room), tomorrow_at(start))
        page = student.client.get(f"/rooms/calendar?room={room.id}").text
        assert len(re.findall(r"<text [^>]*>You</text>", page)) == labels, start


@pytest.fixture
def tomorrow_at(now):
    """tomorrow_at(10) is tomorrow at 10:00."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return lambda hour: midnight + timedelta(hours=hour)


def test_closed_hours_on_a_saturday(student, room, saturday):
    """All days have one scale. Two days after the Saturday is a Monday."""
    page = student.client.get(f"/rooms/calendar?room={room.id}").text
    days, text = read_calendar(page), "The library is closed at this time"
    assert days[f"{saturday:%Y-%m-%d}"] == [("closed", 480, 540, text), ("closed", 1020, 1260, text)]
    assert days[f"{saturday + timedelta(days=2):%Y-%m-%d}"] == []
    assert f'aria-label="{saturday:%A %d %B}, open 09:00 to 17:00: No bookings"' in page
    # The first and the last hour of the 13 hours, and the four from 17:00 on
    assert 'class="closed" y="0.0%" width="100%" height="7.69%"' in page
    assert 'class="closed" y="69.23%" width="100%" height="30.77%"' in page


@pytest.mark.parametrize("file", ["style.css", "drag.js", "calendar.js"])
def test_the_browser_knows_every_kind_of_block(file):
    """A new kind of block must look closed (style.css), and nobody may choose a time in it."""
    text = (ROOT / "app/static" / file).read_text(encoding="utf-8")
    assert all(f".{kind}" in text for kind in ("limit", "closed", "past", "later", "busy", "mine"))


def test_shows_my_bookings_in_every_room_and_no_names(make_user, room, busy_room, admin_sql, tomorrow_at):
    creator, member, stranger = make_user(), make_user(), make_user()
    add_booking(admin_sql, creator, room, tomorrow_at(10), members=[member])
    text = f"Your booking in {room.name}, 10:00 to 11:00"
    date = f"{tomorrow_at(0):%Y-%m-%d}"

    for user in (creator, member):
        same_room = read_calendar(user.client.get(f"/rooms/calendar?room={room.id}").text)[date]
        assert same_room == [("busy mine", 600, 660, text)]
        other_room = read_calendar(user.client.get(f"/rooms/calendar?room={busy_room}").text)[date]
        assert other_room[-1] == ("mine", 600, 660, text)       # the last one is drawn on top

    page = stranger.client.get(f"/rooms/calendar?room={room.id}").text
    assert read_calendar(page)[date] == [("busy ", 600, 660, "Booked 10:00 to 11:00")]
    for secret in ("Secret purpose", creator.email, member.email, "Name of"):
        assert secret not in page


def test_cancelled_and_finished_bookings_are_free(make_user, student, room, admin_sql, tomorrow_at):
    for hour, status in ((9, "Cancelled"), (11, "Completed"), (13, "NoShow")):
        add_booking(admin_sql, make_user(), room, tomorrow_at(hour), status=status)
    page = student.client.get(f"/rooms/calendar?room={room.id}").text
    assert read_calendar(page)[f"{tomorrow_at(0):%Y-%m-%d}"] == []


def test_the_booking_that_is_changed_counts_as_free(student, room, admin_sql, tomorrow_at):
    booking_id = add_booking(admin_sql, student, room, tomorrow_at(10))
    add_booking(admin_sql, student, room, tomorrow_at(12))
    date = f"{tomorrow_at(0):%Y-%m-%d}"
    page = student.client.get(f"/bookings/{booking_id}/edit").text
    assert [block[1] for block in read_calendar(page)[date]] == [720]
    assert f'data-booking="{booking_id}"' in page       # calendar.js sends it for the other rooms
    page = student.client.get(f"/rooms/calendar?room={room.id}&leave_out={booking_id}").text
    assert [block[1] for block in read_calendar(page)[date]] == [720]


def test_days_on_which_no_booking_is_left(make_user, room, admin_sql, setting, now, tomorrow_at):
    """The limits are 2 bookings a day and 4 a week, from Monday to Sunday."""
    setting("max_advance_days", "14")
    user, member = make_user(), make_user()

    def crossed_out(user, more=""):
        """{date: reason} for the days without a booking left."""
        page = user.client.get(f"/rooms/calendar?room={room.id}{more}").text
        found = {date: blocks[0] for date, blocks in read_calendar(page).items()
                 if "limit" in [block[0] for block in blocks]}
        assert page.count("no-booking-left") == len(found)
        assert all(block[:3] == ("limit", 480, 1260) for block in found.values())      # the whole day
        return {date: block[3] for date, block in found.items()}

    first = add_booking(admin_sql, user, room, tomorrow_at(9), members=[member])
    assert crossed_out(user) == {}
    add_booking(admin_sql, user, room, tomorrow_at(11))
    assert crossed_out(user) == {f"{tomorrow_at(0):%Y-%m-%d}": "You have used all your bookings for this day"}
    assert crossed_out(user, f"&leave_out={first}") == {}       # so it can still move on this day
    assert crossed_out(member) == {}        # only the person who books uses up a booking
    assert crossed_out(make_user("Librarian")) == {}

    add_booking(admin_sql, user, room, tomorrow_at(13))
    add_booking(admin_sql, user, room, tomorrow_at(15))
    days = [now + timedelta(days=number) for number in range(15)]
    same_week = [f"{day:%Y-%m-%d}" for day in days if day.isocalendar()[:2] == tomorrow_at(0).isocalendar()[:2]]
    assert crossed_out(user) == dict.fromkeys(same_week, "You have used all your bookings for this week")
    # The booking page suggests a day in another week
    assert chosen(user.client.get(f"/bookings/new?room_id={room.id}").text)[0] not in same_week


def test_who_may_see_the_calendar(app, make_user, room):
    address = f"/rooms/calendar?room={room.id}"
    assert "/login" in app.test_client().get(address).location
    for role in ("Student", "Staff", "Librarian"):
        reply = make_user(role).client.get(address)
        assert reply.status_code == 200 and "<html" not in reply.text
        assert " style=" not in reply.text and "<script" not in reply.text      # the CSP blocks both


def test_unknown_rooms(student):
    for value in ("", "abc", "0", "999999999", "99999999999999999999"):
        assert student.client.get(f"/rooms/calendar?room={value}").status_code == 404
    assert student.client.get("/rooms/calendar?room=1&leave_out=abc").status_code == 200
    for value in ("999999999", "99999999999999999999", "-1"):
        assert student.client.get(f"/rooms/calendar?room=1&leave_out={value}").status_code == 404


# ---------- The suggested time ----------

def chosen(page):
    """The date, start and end that the booking form shows."""
    date = re.search(r'name="date" value="([\d-]+)"', page).group(1)
    return date, *re.findall(r"<option selected>([\d:]+)</option>", page)


def test_suggests_an_hour_in_which_the_room_is_free(student, admin_sql):
    for row in admin_sql("SELECT room_id FROM Room WHERE status = 'Active' AND floor < 9"):
        date, start, end = chosen(student.client.get(f"/bookings/new?room_id={row['room_id']}").text)
        rooms = admin_sql("CALL sp_search_rooms(%s, %s, 1, '[]')", (f"{date} {start}", f"{date} {end}"))
        assert row["room_id"] in [room["room_id"] for room in rooms]


def test_suggests_a_shorter_time_if_one_hour_is_not_allowed(student, room, setting):
    setting("max_duration_minutes", "45")
    for address in ("/search", "/bookings/new", f"/bookings/new?room_id={room.id}"):
        page = student.client.get(address).text
        _, start, end = chosen(page)
        assert 0 < to_minutes(end) - to_minutes(start) <= 45, address
        assert 'data-longest="45"' in page      # app.js offers no later end


WEEKEND_SETTINGS = {"open_time": "08:00", "close_time": "21:00", "weekend_open_time": "09:00",
                    "weekend_close_time": "17:00", "max_advance_days": "7", "max_duration_minutes": "120",
                    "min_group_size": "2"}


@pytest.mark.parametrize("clock, suggestion", [
    ("2027-01-01 20:30", "2027-01-01 20:45 21:00"),         # a Friday evening
    ("2027-01-01 20:45", "2027-01-02 09:00 10:00"),         # nothing left: on Saturday from 9:00
    ("2027-01-02 07:30", "2027-01-02 09:00 10:00"),
    ("2027-01-02 14:59", "2027-01-02 15:00 16:00"),
    ("2027-01-02 16:30", "2027-01-02 16:45 17:00"),
    ("2027-01-02 16:45", "2027-01-03 09:00 10:00"),
    ("2027-01-03 20:00", "2027-01-04 08:00 09:00"),         # a Sunday evening: on Monday from 8:00
    ("2027-01-04 07:59", "2027-01-04 08:00 09:00")])
def test_the_next_hour_is_in_the_opening_hours_of_its_day(clock, suggestion):
    choices = form_choices(WEEKEND_SETTINGS, datetime.strptime(clock, "%Y-%m-%d %H:%M"))
    assert " ".join(next_hour(choices, WEEKEND_SETTINGS).values()) == suggestion


@pytest.mark.parametrize("weekend, first, last", [
    (("09:00", "17:00"), "08:00", "21:00"), (("07:00", "22:30"), "07:00", "22:30")])
def test_the_lists_have_the_times_of_every_day(now, weekend, first, last):
    settings = {**WEEKEND_SETTINGS, "weekend_open_time": weekend[0], "weekend_close_time": weekend[1]}
    times = form_choices(settings, now)["times"]
    assert (times[0], times[-1]) == (first, last)


@pytest.mark.parametrize("days_ahead, scale", [("7", (480, 1260)), ("1", (540, 1020))])
def test_suggests_the_first_hour_of_a_saturday(app, student, room, days_ahead, scale):
    """At 7:30 on a Saturday. With 1 day ahead, the calendar has only a weekend, and no hour before 9:00."""
    settings, now = {**WEEKEND_SETTINGS, "max_advance_days": days_ahead}, datetime(2027, 1, 2, 7, 30)
    with app.test_request_context():
        g.user = {"user_id": student.id, "role": "Student"}
        week = week_plan(room.id, settings, now, made=[])
    assert (week["opens"], week["closes"]) == scale
    first = first_free_hour(week, form_choices(settings, now))
    assert first == {"date": "2027-01-02", "start": "09:00", "end": "10:00"}


def test_a_time_that_is_no_longer_offered_keeps_the_list_in_order(student, room, open_from, admin_sql, tomorrow_at):
    """calendar.js takes the first time in the list that fits, so the order matters."""
    booking_id = add_booking(admin_sql, student, room, tomorrow_at(18))
    open_from("08:00", "17:00")
    page = student.client.get(f"/bookings/{booking_id}/edit").text
    assert chosen(page)[1:] == ("18:00", "19:00")
    for name in ("start", "end"):
        times = re.findall(r"<option[^>]*>([\d:]+)</option>", page.split(f'name="{name}"')[1].split("</select>")[0])
        assert times == sorted(set(times)) and len(times) == 38     # 08:00 to 17:00, and the old time


def test_suggests_an_hour_on_the_chosen_date(student, room, admin_sql, tomorrow_at):
    """The day after tomorrow: in the evening, tomorrow is suggested without a date too."""
    add_booking(admin_sql, student, room, tomorrow_at(24 + 8))
    date = f"{tomorrow_at(24):%Y-%m-%d}"
    assert chosen(student.client.get(f"/bookings/new?room_id={room.id}&date={date}").text) == (date, "09:00", "10:00")


def test_says_that_today_has_no_free_hour(student, room, admin_sql, tomorrow_at):
    """The link on the home page has no date for today. The form then shows a later day."""
    add_booking(admin_sql, student, room, tomorrow_at(8 - 24), hours=13)        # today from 8:00 to 21:00
    message, address = "This room has no free hour for you today.", f"/bookings/new?room_id={room.id}"
    page = student.client.get(address).text
    assert message in page and chosen(page)[0] >= f"{tomorrow_at(0):%Y-%m-%d}"
    assert message not in student.client.get(f"{address}&date={tomorrow_at(0):%Y-%m-%d}").text
    assert message not in student.client.get("/bookings/new").text
    # Nor if the form was sent without a date: that has its own message
    page = post(student.client, "/bookings/new", {"room_id": room.id, "date": ""}).text
    assert "Please choose a date" in page and message not in page


@pytest.mark.parametrize("clock, booked_until, first", [
    ("08:20", "08:00", "08:00"), ("08:59", "08:00", "08:00"), ("14:05", "13:30", "13:30")])
def test_suggests_an_hour_on_the_last_day(app, student, room, admin_sql, now, clock, booked_until, first):
    """On this day only the start must be before the time it is now. The end can be later."""
    now = now.replace(hour=int(clock[:2]), minute=int(clock[3:]))
    opens = now.replace(hour=8, minute=0, second=0) + timedelta(days=7)
    if booked_until > "08:00":
        add_booking(admin_sql, student, room, opens, hours=to_minutes(booked_until) / 60 - 8)
    with app.test_request_context():
        g.user = {"user_id": student.id, "role": "Student"}
        settings = get_settings()
        week = week_plan(room.id, settings, now, made=[])
    suggestion = first_free_hour(week, form_choices(settings, now), f"{opens:%Y-%m-%d}")
    assert suggestion["start"] == first and to_minutes(suggestion["end"]) == to_minutes(first) + 60


def test_suggests_no_hour_in_which_i_am_in_another_room(make_user, room, admin_sql, tomorrow_at):
    creator, member = make_user(), make_user()
    add_booking(admin_sql, creator, room, tomorrow_at(8), hours=5, members=[member])
    free_at_one = admin_sql(
        "SELECT room_id FROM Room r WHERE status = 'Active' AND room_id <> %s AND NOT EXISTS ("
        "SELECT * FROM Booking b WHERE b.room_id = r.room_id AND b.status IN ('Confirmed', 'CheckedIn') "
        "AND b.start_time < %s AND b.end_time > %s)", (room.id, tomorrow_at(14), tomorrow_at(13)))[0]["room_id"]
    for user in (creator, member):
        page = user.client.get(f"/bookings/new?room_id={free_at_one}&date={tomorrow_at(0):%Y-%m-%d}").text
        assert chosen(page)[1] == "13:00"


def test_a_closed_room_is_not_offered(student, room, admin_sql, tomorrow_at):
    booking_id = add_booking(admin_sql, student, room, tomorrow_at(10))
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room.id,))
    page = student.client.get(f"/bookings/new?room_id={room.id}").text
    assert room.name not in page and 'class="week"' not in page
    # A booking that already exists there can still be opened. The calendar then
    # says on every day why this room is refused.
    page = student.client.get(f"/bookings/{booking_id}/edit").text
    assert room.name in page and page.count("This room cannot be booked at the moment</title>") == 8
