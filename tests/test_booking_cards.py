"""The booking cards: check-in times."""

import html
import re
from datetime import timedelta

import mysql.connector
import pytest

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
