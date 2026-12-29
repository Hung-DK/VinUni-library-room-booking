"""The booking cards: check-in times and the calendar file."""

import html
import re
from datetime import datetime, timedelta

import mysql.connector
import pytest
from conftest import log_in, post

from app.db import connect, run


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def add_booking(admin_sql, room, now):
    """Insert a booking of this room: by default tomorrow from 10:00 to 11:00."""
    tomorrow = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0)

    def insert(user, *members, start=tomorrow, end=None, status="Confirmed", purpose="Group project"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, status, purpose) "
                  "VALUES (%s, %s, %s, %s, %s, %s)",
                  (user.id, room.id, start, end or start + timedelta(hours=1), status, purpose))
        booking_id = admin_sql("SELECT MAX(booking_id) AS id FROM Booking WHERE user_id = %s",
                               (user.id,))[0]["id"]
        for member in members:
            admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, member.id))
        return booking_id
    return insert


@pytest.fixture
def add_booking_now(add_booking, now, setting):
    """Insert a booking of today that has just started, so it is current at any time of the day."""
    if (now.hour, now.minute) >= (23, 45):
        pytest.skip("In the last 15 minutes of a day, no booking of today can still be going on")
    setting("noshow_grace_minutes", "60")      # so the event does not close it during the test
    start = now.replace(minute=now.minute // 15 * 15, second=0)

    def insert(user, *members, **changes):
        return add_booking(user, *members, **{"start": start, "end": now.replace(hour=23, minute=45, second=0),
                                              **changes})
    insert.start = start
    return insert


def text_of(page):
    """The visible text of a page, with single spaces."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


# ---------- Check-in times ----------

def test_check_in_times_are_the_ones_mysql_accepts(app, admin_sql, make_user, room, add_booking_now, setting):
    """Ask sp_check_in itself, one second around both times. One connection can have its own clock."""
    setting("checkin_open_minutes", "25")
    user, friend = make_user(), make_user()
    booking_id = add_booking_now(user, friend)
    opens = add_booking_now.start - timedelta(minutes=25)
    closes = add_booking_now.start + timedelta(minutes=60)
    for person in (user, friend):
        for address in ("/", "/bookings"):
            assert f"Check in between {opens:%H:%M} and {closes:%H:%M}" in text_of(person.client.get(address).text)

    def can_check_in(moment):
        with app.app_context():
            connection = connect("member")
        try:
            run(connection, "SET timestamp = UNIX_TIMESTAMP(%s)", (moment,))
            run(connection, "CALL sp_check_in(%s, %s)", (user.id, room.code))
        except mysql.connector.Error as error:
            assert "no booking to check in to" in error.msg
            return False
        finally:
            connection.close()
        admin_sql("DELETE FROM CheckIn WHERE booking_id = %s", (booking_id,))
        admin_sql("UPDATE Booking SET status = 'Confirmed' WHERE booking_id = %s", (booking_id,))
        return True

    second = timedelta(seconds=1)
    assert [can_check_in(moment) for moment in (opens - second, opens, closes - second, closes)] == \
        [False, True, True, False]


def test_other_bookings_show_no_check_in_times(make_user, add_booking, add_booking_now, now):
    user = make_user()
    add_booking(user)                                       # another day
    add_booking_now(user, status="CheckedIn")
    add_booking_now(user, status="Cancelled")
    midnight = now.replace(hour=0, minute=0, second=0)
    if now - midnight > timedelta(minutes=15):              # over, but not closed by the event yet
        add_booking_now(user, start=midnight, end=midnight + timedelta(minutes=15))
    assert "Check in between" not in user.client.get("/bookings").text


# ---------- Add to calendar ----------

def read_calendar(reply):
    """Read a calendar file: {"VEVENT": {"SUMMARY": ...}, "VALARM": {...}, ...}."""
    assert reply.status_code == 200 and reply.content_type == "text/calendar; charset=utf-8"
    lines = reply.data.split(b"\r\n")
    assert lines.pop() == b""                       # the last line ends with a line break too
    assert all(len(line) <= 75 and b"\r" not in line and b"\n" not in line for line in lines)
    assert [line.decode() for line in lines]        # no letter is cut in half

    parts, open_parts = {}, []
    for line in reply.text.replace("\r\n ", "").split("\r\n")[:-1]:
        name, value = line.split(":", 1)
        if name == "BEGIN":
            open_parts.append(value)
            parts[value] = {}
        elif name == "END":
            assert open_parts.pop() == value
        else:
            assert name not in parts[open_parts[-1]]
            # "\\;" means ";" and "\\n" means a new line. A loose ";" or "," is a mistake.
            assert not re.search(r"[;,]", re.sub(r"\\.", "", value)), line
            parts[open_parts[-1]][name] = re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], value)
    assert open_parts == []
    return parts


def vietnam_time(text):
    """'20261230T070000Z' is 14:00 in Vietnam."""
    return datetime.strptime(text, "%Y%m%dT%H%M%SZ") + timedelta(hours=7)


def test_calendar_file(make_user, room, add_booking, admin_sql, now):
    user, friend = make_user(), make_user()
    booking_id = add_booking(user, friend, purpose="Secret surprise party")
    booking = admin_sql("SELECT start_time, end_time FROM Booking WHERE booking_id = %s", (booking_id,))[0]

    for person in (user, friend):
        assert f"/bookings/{booking_id}/calendar.ics" in person.client.get("/bookings").text
        reply = person.client.get(f"/bookings/{booking_id}/calendar.ics")
        assert f"room-booking-{booking_id}.ics" in reply.headers["Content-Disposition"]
        parts = read_calendar(reply)
        event = parts["VEVENT"]
        assert parts["VCALENDAR"]["VERSION"] == "2.0" and parts["VCALENDAR"]["PRODID"]
        assert vietnam_time(event["DTSTART"]) == booking["start_time"]
        assert vietnam_time(event["DTEND"]) == booking["end_time"]
        assert timedelta(0) <= vietnam_time(event["DTSTAMP"]) - now < timedelta(minutes=1)
        assert event["SUMMARY"] == f"{room.name}, VinUni Library"
        assert event["LOCATION"] == f"{room.name}, floor 9, VinUni Library"
        assert event["DESCRIPTION"].startswith("Check in between 09:50 and 10:10.\n")
        assert parts["VALARM"] == {"ACTION": "DISPLAY", "TRIGGER": "-PT10M",
                                   "DESCRIPTION": f"Check-in is open for {room.name}"}
        # Many people share their calendar, so the rest stays private
        for private in ("Secret", "surprise", "@vinuni.edu.vn", "Name of", user.email[:17], friend.email[:17]):
            assert private not in reply.text.replace("\r\n ", "")


def test_calendar_file_keeps_its_uid(make_user, add_booking, admin_sql):
    """The UID tells a calendar app that a second file is about the same booking."""
    user = make_user()
    first, second = add_booking(user), add_booking(user)

    def uid(booking_id):
        return read_calendar(user.client.get(f"/bookings/{booking_id}/calendar.ics"))["VEVENT"]["UID"]

    before = uid(first)
    admin_sql("UPDATE Booking SET start_time = start_time - INTERVAL 1 HOUR WHERE booking_id = %s", (first,))
    assert uid(first) == before != uid(second)


@pytest.mark.parametrize("name", [
    "Phòng họp số 1; tầng 2, dãy A", 'A\\B "C": <b>&amp;', "🎉" * 40, "x" * 41, "a,b;c\\n,\\;", "Two\nlines"])
def test_odd_room_names_in_a_calendar_file(make_user, room, add_booking, admin_sql, name):
    name = f"{name} {room.code}"                    # a room name must be unique
    admin_sql("UPDATE Room SET room_name = %s WHERE room_id = %s", (name, room.id))
    user = make_user()
    event = read_calendar(user.client.get(f"/bookings/{add_booking(user)}/calendar.ics"))["VEVENT"]
    assert event["SUMMARY"] == f"{name}, VinUni Library"


@pytest.mark.parametrize("minutes", ["0", "45", "60"])
def test_calendar_reminder_follows_the_setting(make_user, add_booking, setting, minutes):
    setting("checkin_open_minutes", minutes)
    user = make_user()
    parts = read_calendar(user.client.get(f"/bookings/{add_booking(user)}/calendar.ics"))
    assert parts["VALARM"]["TRIGGER"] == f"-PT{minutes}M"


def test_calendar_file_is_only_for_the_group(client, make_user, add_booking):
    user, friend = make_user(), make_user()
    address = f"/bookings/{add_booking(user, friend)}/calendar.ics"
    assert make_user().client.get(address).status_code == 404
    assert make_user("Librarian").client.get(address).status_code == 403
    assert client.get(address).location.startswith("/login")
    assert user.client.get(f"/bookings/{'9' * 30}/calendar.ics").status_code == 404


def test_no_calendar_file_for_a_booking_that_is_over(make_user, add_booking, now):
    user = make_user()
    yesterday = now.replace(hour=10, minute=0, second=0) - timedelta(days=1)
    for changes in ({"status": "Cancelled"}, {"start": yesterday, "status": "Completed"},
                    {"start": yesterday, "status": "NoShow"}):
        booking_id = add_booking(user, **changes)
        assert user.client.get(f"/bookings/{booking_id}/calendar.ics").status_code == 404
    assert "calendar.ics" not in user.client.get("/bookings").text
