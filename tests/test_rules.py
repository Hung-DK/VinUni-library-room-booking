"""The booking rules in the database itself: the procedures, the triggers, the event and the constraints.

Many rules depend on the time. MySQL lets one connection have its own clock (SET timestamp), so
these tests can ask what happens one second before and after a limit, without waiting for it.
Everybody else keeps the real time, also the event that closes expired bookings every minute.
"""

import json
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import mysql.connector
import pytest
from conftest import PASSWORD, ROOT, TEST_ENV, log_in, new_email, post

from app.db import connect, run

SECOND, HOUR, DAY = timedelta(seconds=1), timedelta(hours=1), timedelta(days=1)
QUARTER = timedelta(minutes=15)
CLOSE = "CALL sp_close_expired_bookings()"      # what the event does every minute


@pytest.fixture
def at(admin_sql):
    """Set the clock of the connection that admin_sql uses."""
    def set_clock(moment):
        admin_sql("SET timestamp = UNIX_TIMESTAMP(%s)", (moment,))
    yield set_clock
    admin_sql("SET timestamp = DEFAULT")


@pytest.fixture
def ten(now):
    """Tomorrow at 10:00."""
    return now.replace(hour=10, minute=0, second=0) + DAY


@pytest.fixture
def book(admin_sql, room):
    """Call sp_create_booking: this room, for one hour. Returns the id of the booking."""
    def call(user, *members, start, end=None):
        return admin_sql("CALL sp_create_booking(%s, %s, %s, %s, 'Test', %s)",
                         (user.id, room.id, start, end or start + HOUR,
                          json.dumps([member.id for member in members])))[0]["booking_id"]
    return call


@pytest.fixture
def move(admin_sql, room):
    """Call sp_modify_booking: by default this room, for one hour."""
    def call(actor, booking_id, *members, start, end=None, room_id=room.id, purpose="Test"):
        admin_sql("CALL sp_modify_booking(%s, %s, %s, %s, %s, %s, %s)",
                  (actor.id, booking_id, room_id, start, end or start + HOUR, purpose,
                   json.dumps([member.id for member in members])))
    return call


@pytest.fixture
def insert(admin_sql, room):
    """Put a booking of one hour in the table without checking any rule. Returns its id."""
    def run(user, start, status="Confirmed"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, %s, %s, 'Test', %s)", (user.id, room.id, start, start + HOUR, status))
        return admin_sql("SELECT LAST_INSERT_ID() AS id")[0]["id"]
    return run


@pytest.fixture
def status_of(admin_sql):
    def read(booking_id):
        return admin_sql("SELECT status FROM Booking WHERE booking_id = %s", (booking_id,))[0]["status"]
    return read


@pytest.fixture
def penalties_of(admin_sql):
    """The reasons of all penalties of this user."""
    def read(user):
        rows = admin_sql("SELECT reason FROM Penalty JOIN Booking USING (booking_id) WHERE user_id = %s", (user.id,))
        return [row["reason"] for row in rows]
    return read


def refused(message):
    """The next statement must break a booking rule (error 1644) with this message."""
    return pytest.raises(mysql.connector.Error, match=f"1644.*{message}")


# ---------- Rule 5: no-shows, and the event ----------

def test_the_event_is_switched_on(admin_sql):
    assert admin_sql("SELECT status AS status, event_definition AS does, @@event_scheduler AS scheduler "
                     "FROM information_schema.events WHERE event_schema = DATABASE() "
                     "AND event_name = 'ev_close_expired_bookings'") == \
        [{"status": "ENABLED", "does": CLOSE, "scheduler": "ON"}]


def test_no_show_gives_the_creator_one_penalty(make_user, admin_sql, insert, status_of, penalties_of, ten):
    """The booking was yesterday. If the real event closes it before we do, the result is the same."""
    creator, member = make_user(), make_user()
    booking_id = insert(creator, ten - 2 * DAY)
    admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, member.id))
    for _ in range(2):      # the second call must change nothing
        admin_sql(CLOSE)
        assert status_of(booking_id) == "NoShow"
        assert penalties_of(creator) == ["NoShow"] and penalties_of(member) == []
        assert admin_sql("SELECT old_status, new_status, changed_by FROM Booking_Log "
                         "WHERE booking_id = %s AND old_status IS NOT NULL", (booking_id,)) == \
            [{"old_status": "Confirmed", "new_status": "NoShow", "changed_by": None}]


@pytest.mark.parametrize("status, minutes, seconds, expected", [
    ("Confirmed", 9, 59, "Confirmed"), ("Confirmed", 10, 0, "NoShow"),
    ("CheckedIn", 59, 59, "CheckedIn"), ("CheckedIn", 60, 0, "Completed")])
def test_when_a_booking_is_closed(make_user, admin_sql, insert, at, status_of, penalties_of, ten,
                                  status, minutes, seconds, expected):
    """The clock says yesterday, this long after the start. The booking is in a transaction that is
    still open, so the real event cannot see it and close it first."""
    user, start = make_user(), ten - 2 * DAY
    admin_sql("START TRANSACTION")
    try:
        booking_id = insert(user, start, status)
        at(start + timedelta(minutes=minutes, seconds=seconds))
        admin_sql(CLOSE)
        assert status_of(booking_id) == expected
        assert penalties_of(user) == (["NoShow"] if expected == "NoShow" else [])
    finally:
        admin_sql("ROLLBACK")


# ---------- Rule 15: bans ----------

@pytest.fixture
def penalize(admin_sql, insert, ten):
    """Give this user penalties at these moments. The trigger only looks at the time of the penalty."""
    def run(user, *moments):
        for moment in moments:
            admin_sql("INSERT INTO Penalty (booking_id, reason, created_at) VALUES (%s, 'NoShow', %s)",
                      (insert(user, ten - 2 * DAY, "NoShow"), moment))
    return run


@pytest.fixture
def bans_of(admin_sql):
    """All bans of this user as (start, end)."""
    def read(user):
        rows = admin_sql("SELECT start_date, end_date FROM Ban WHERE user_id = %s ORDER BY start_date", (user.id,))
        return [(row["start_date"], row["end_date"]) for row in rows]
    return read


def test_third_penalty_bans_for_seven_days(make_user, penalize, bans_of, now):
    user = make_user()
    penalize(user, now - 2 * DAY, now - DAY)
    assert bans_of(user) == []
    penalize(user, now)
    assert bans_of(user) == [(now, now + 7 * DAY)]


@pytest.mark.parametrize("first, banned", [(30 * DAY, False), (30 * DAY - SECOND, True)])
def test_only_penalties_of_the_last_30_days_count(make_user, penalize, bans_of, now, first, banned):
    user = make_user()
    penalize(user, now - first, now - DAY, now)
    assert len(bans_of(user)) == banned


@pytest.mark.parametrize("lifted, days_ago", [(False, (13, 12, 11)), (True, (16, 15, 14))])
def test_penalties_from_before_the_end_of_a_ban_do_not_count(make_user, admin_sql, at, penalize, bans_of, now,
                                                             lifted, days_ago):
    """The ban is from 20 to 13 days ago, or a librarian lifts it 16 days ago. All of these
    penalties are within 30 days, so without this rule the next one would be a new ban."""
    user = make_user()
    penalize(user, *(now - days * DAY for days in (22, 21, 20)))
    penalize(user, *(now - days * DAY for days in (19, 18, 17)))     # during the ban: no second ban
    if lifted:
        at(now - 16 * DAY)
        admin_sql("CALL sp_lift_ban(%s, %s)", (make_user("Librarian").id, user.id))
    first_ban = (now - 20 * DAY, now - (16 if lifted else 13) * DAY)
    assert bans_of(user) == [first_ban]

    first, second, third = (now - days * DAY for days in days_ago)
    penalize(user, first, second)
    assert bans_of(user) == [first_ban]
    penalize(user, third)
    assert bans_of(user) == [first_ban, (third, third + 7 * DAY)]


def test_a_ban_ends_on_time(make_user, ban, bans_of, at, book, ten):
    user, friend = make_user(), make_user()
    ban(user)
    end = bans_of(user)[0][1]
    at(end - SECOND)
    with refused("banned from booking"):
        book(user, friend, start=ten + 7 * DAY)
    at(end)
    assert book(user, friend, start=ten + 7 * DAY)


# ---------- Exactly at a limit, and just past it ----------

@pytest.mark.parametrize("start, end, ahead, message", [
    # Rules 1 and 10: "ahead" is how long before the start the user books
    ("10:00", "11:00", 7 * DAY, None), ("10:00", "11:00", 7 * DAY + SECOND, "too far ahead"),
    ("10:00", "11:00", 0 * DAY, None), ("10:00", "11:00", -SECOND, "cannot start in the past"),
    # Rule 2: 120 minutes
    ("10:00", "12:00", HOUR, None), ("10:00", "12:15", HOUR, "longer than allowed"),
    # Rule 17: from 8:00 to 21:00
    ("08:00", "09:00", HOUR, None), ("07:45", "08:45", HOUR, "outside opening hours"),
    ("20:00", "21:00", HOUR, None), ("20:15", "21:15", HOUR, "outside opening hours")])
def test_limits_of_the_time(make_user, at, book, status_of, ten, start, end, ahead, message):
    start, end = (ten.replace(hour=int(text[:2]), minute=int(text[3:])) for text in (start, end))
    user, friend = make_user(), make_user()
    at(start - ahead)
    if message:
        with refused(message):
            book(user, friend, start=start, end=end)
    else:
        assert status_of(book(user, friend, start=start, end=end)) == "Confirmed"


@pytest.mark.parametrize("start, end, open_on_weekends", [
    ("09:00", "11:00", True), ("08:45", "10:45", False), ("15:00", "17:00", True), ("15:15", "17:15", False)])
def test_weekend_hours(make_user, short_weekend, at, book, ten, start, end, open_on_weekends):
    """Rule 17 again, on seven days: from 8:00 to 21:00, but on two of them only from 9:00 to 17:00."""
    accepted = 0
    for day in (ten + number * DAY for number in range(7)):
        times = {name: day.replace(hour=int(text[:2]), minute=int(text[3:]))
                 for name, text in (("start", start), ("end", end))}
        user, friend = make_user(), make_user()
        at(day.replace(hour=7))
        if open_on_weekends or day.weekday() not in (5, 6):
            accepted += book(user, friend, **times) > 0
        else:
            with refused("outside opening hours"):
                book(user, friend, **times)
    assert accepted == (7 if open_on_weekends else 5)


def test_a_group_can_fill_the_room(make_user, book, ten):
    """Rule 11. The room is for 4 people, and the creator is one of them."""
    user, *others = [make_user() for _ in range(5)]
    assert book(user, *others[:3], start=ten)
    with refused("larger than the room capacity"):
        book(user, *others, start=ten + 2 * HOUR)


def test_bookings_can_follow_each_other(make_user, book, ten):
    """Rule 4. One booking can start when the other one ends, but not 15 minutes earlier."""
    user, other, friend = make_user(), make_user(), make_user()
    assert book(user, friend, start=ten) and book(other, friend, start=ten + HOUR)
    for start in (ten - timedelta(minutes=45), ten + timedelta(minutes=105)):
        with refused("already booked at this time"):
            book(other, friend, start=start)


@pytest.mark.parametrize("late, reasons", [(0 * SECOND, []), (SECOND, ["LateCancel"])])
def test_cancelling_30_minutes_before(make_user, admin_sql, at, book, status_of, penalties_of, ten, late, reasons):
    """Rule 14, and rule 12: only the creator gets the penalty."""
    user, friend = make_user(), make_user()
    booking_id = book(user, friend, start=ten)
    at(ten - timedelta(minutes=30) + late)
    admin_sql("CALL sp_cancel_booking(%s, %s)", (user.id, booking_id))
    assert status_of(booking_id) == "Cancelled"
    assert penalties_of(user) == reasons and penalties_of(friend) == []


@pytest.fixture
def start_of(admin_sql):
    def read(booking_id):
        return admin_sql("SELECT start_time FROM Booking WHERE booking_id = %s", (booking_id,))[0]["start_time"]
    return read


@pytest.mark.parametrize("late", [0 * SECOND, SECOND])
def test_moving_later_30_minutes_before(make_user, at, book, move, start_of, ten, late):
    """Rule 14. As long as cancelling is free, the creator can also move the booking to a later time.
    After that, only a librarian can."""
    user, friend = make_user(), make_user()
    booking_id = book(user, friend, start=ten)
    at(ten - timedelta(minutes=30) + late)
    if late:
        with refused("cannot be moved to a later time"):
            move(user, booking_id, friend, start=ten + QUARTER)
        assert start_of(booking_id) == ten
    move(make_user("Librarian") if late else user, booking_id, friend, start=ten + QUARTER)
    assert start_of(booking_id) == ten + QUARTER


def test_moving_a_booking_does_not_avoid_the_penalty(make_user, admin_sql, at, book, move, penalties_of, ten):
    """The trick was: move the booking to another day, where cancelling is free, and cancel it there."""
    user, friend = make_user(), make_user()
    booking_id = book(user, friend, start=ten)
    at(ten - timedelta(minutes=20))
    with refused("cannot be moved to a later time"):
        move(user, booking_id, friend, start=ten + DAY)
    admin_sql("CALL sp_cancel_booking(%s, %s)", (user.id, booking_id))
    assert penalties_of(user) == ["LateCancel"]


def test_members_can_leave_until_the_start(make_user, admin_sql, at, book, ten):
    """At the start it is too late, also while nobody has checked in. One second before, it is possible."""
    user, friend, other = make_user(), make_user(), make_user()
    booking_id = book(user, friend, other, start=ten)
    at(ten)
    with refused("Only upcoming bookings can be changed"):
        admin_sql("CALL sp_leave_booking(%s, %s)", (friend.id, booking_id))
    at(ten - SECOND)
    admin_sql("CALL sp_leave_booking(%s, %s)", (friend.id, booking_id))
    assert admin_sql("SELECT user_id FROM Booking_Member WHERE booking_id = %s", (booking_id,)) == [{"user_id": other.id}]


@pytest.fixture
def room_b(admin_sql, room):
    """A second room, for a booking that moves. Returns its id."""
    admin_sql("INSERT INTO Room (room_name, floor, capacity, checkin_code) VALUES (%s, 9, 4, %s)",
              (f"{room.name} B", f"{room.code}B"))
    room_id = admin_sql("SELECT LAST_INSERT_ID() AS id")[0]["id"]
    yield room_id
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room_id,))


def test_other_changes_are_possible_until_the_start(make_user, at, book, move, start_of, room_b, ten):
    user, friend, other = make_user(), make_user(), make_user()
    booking_id = book(user, friend, start=ten)
    at(ten - timedelta(minutes=20))
    move(user, booking_id, other, start=ten, end=ten + 2 * HOUR, purpose="New plan")
    move(user, booking_id, other, start=ten, room_id=room_b)
    move(user, booking_id, other, start=ten - QUARTER)
    assert start_of(booking_id) == ten - QUARTER


def test_log_of_another_room_or_time(make_user, admin_sql, book, move, room, room_b, ten):
    """One row for each change of the room, the start or the end, with the person who made it."""
    user, friend, librarian = make_user(), make_user(), make_user("Librarian")
    booking_id = book(user, friend, start=ten)
    move(user, booking_id, friend, start=ten, purpose="New plan")       # same room and time: not in the log
    move(user, booking_id, friend, start=ten, room_id=room_b)
    move(librarian, booking_id, friend, start=ten, end=ten + 2 * HOUR, room_id=room_b)
    move(user, booking_id, friend, start=ten + HOUR, end=ten + 2 * HOUR, room_id=room_b)
    # This is refused while the procedure saves the booking. The next change is made without
    # a procedure, and must not get the name of this user.
    with pytest.raises(mysql.connector.Error, match="3819.*'chk_booking_purpose'"):
        move(user, booking_id, friend, start=ten, purpose=" ")
    admin_sql("UPDATE Booking SET start_time = %s WHERE booking_id = %s", (ten, booking_id))

    day = f"{ten.day} {ten:%b}"
    texts = [f"{room.name}, {day} 10:00 to 11:00", f"{room.name} B, {day} 10:00 to 11:00",
             f"{room.name} B, {day} 10:00 to 12:00", f"{room.name} B, {day} 11:00 to 12:00",
             f"{room.name} B, {day} 10:00 to 12:00"]
    assert admin_sql("SELECT old_status, new_status, changed_by, details FROM Booking_Log "
                     "WHERE booking_id = %s AND old_status IS NOT NULL ORDER BY log_id", (booking_id,)) == \
        [{"old_status": "Confirmed", "new_status": "Confirmed", "changed_by": who, "details": f"{old}, moved to {new}"}
         for old, new, who in zip(texts, texts[1:], [user.id, librarian.id, user.id, None])]


# ---------- Rules 12 and 16: who can book ----------

def test_students_and_staff_can_book(make_user, book, status_of, ten):
    student, staff = make_user("Student"), make_user("Staff")
    assert status_of(book(student, staff, start=ten)) == "Confirmed"
    assert status_of(book(staff, student, start=ten + HOUR)) == "Confirmed"


def test_who_and_what_cannot_be_booked(make_user, admin_sql, book, room, ten):
    """The procedure itself refuses, also if a page of the app forgets to check."""
    student, inactive = make_user(), make_user()
    admin_sql("UPDATE `User` SET status = 'Inactive' WHERE user_id = %s", (inactive.id,))
    for user in (inactive, make_user("Librarian")):
        with refused("Only active students and staff can book rooms"):
            book(user, student, start=ten)
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room.id,))
    with refused("This room is not available for booking"):
        book(student, inactive, start=ten)


def test_joining_a_booking_uses_no_quota(make_user, book, ten):
    """The limit is 2 a day. This user is in two bookings of a friend, and can still make two."""
    user, friend = make_user(), make_user()
    for hours in (0, 1):
        book(friend, user, start=ten + hours * HOUR)
    for hours in (2, 3):
        assert book(user, friend, start=ten + hours * HOUR)
    with refused("daily booking limit"):
        book(user, friend, start=ten + 4 * HOUR)


# ---------- Rules 6, 7 and 9: the constraints refuse wrong rows, without any procedure ----------

@pytest.mark.parametrize("start, end, purpose, constraint", [
    ("10:05:00", "11:00:00", "Test", "chk_booking_start_quarter"),
    ("10:00:30", "11:00:00", "Test", "chk_booking_start_quarter"),
    ("10:00:00", "10:50:00", "Test", "chk_booking_end_quarter"),
    ("10:00:00", "10:00:00", "Test", "chk_booking_times"),
    ("10:00:00", "09:00:00", "Test", "chk_booking_times"),
    ("23:00:00", "25:00:00", "Test", "chk_booking_same_day"),        # until 1:00 on the next day
    ("10:00:00", "11:00:00", "   ", "chk_booking_purpose")])
def test_constraints_on_a_booking(make_user, admin_sql, room, at, ten, start, end, purpose, constraint):
    at(ten)     # admin_sql skips a test that breaks chk_booking_same_day after 20:00. Here it is always 10:00
    with pytest.raises(mysql.connector.Error, match=f"3819.*'{constraint}'"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
                  "VALUES (%s, %s, ADDTIME(%s, %s), ADDTIME(%s, %s), %s)",
                  (make_user().id, room.id, f"{ten:%Y-%m-%d} 00:00:00", start, f"{ten:%Y-%m-%d} 00:00:00", end, purpose))


def test_constraints_on_an_email(make_user, admin_sql):
    taken = make_user().email
    for email, error in (("someone@gmail.com", "3819.*'chk_user_email'"),
                         ("@vinuni.edu.vn", "3819.*'chk_user_email'"),
                         (taken, "1062.*uq_user_email"), (taken.upper(), "1062.*uq_user_email")):
        with pytest.raises(mysql.connector.Error, match=error):
            admin_sql("INSERT INTO `User` (full_name, email, password_hash, password_iv, role) "
                      "VALUES ('Test', %s, 'none', REPEAT('0', 16), 'Student')", (email,))


def test_only_one_check_in_and_one_penalty_per_booking(make_user, admin_sql, insert, ten):
    """The UNIQUE keys themselves, without the procedures. The second row differs in everything
    except the booking, so only the key on booking_id can refuse it."""
    creator, member = make_user(), make_user()
    booking_id = insert(creator, ten - 2 * DAY, "Completed")
    for table, column, first, second, key in (
            ("CheckIn", "checked_in_by", creator.id, member.id, "uq_checkin_booking"),
            ("Penalty", "reason", "NoShow", "LateCancel", "uq_penalty_booking")):
        add = f"INSERT INTO {table} (booking_id, {column}) VALUES (%s, %s)"
        admin_sql(add, (booking_id, first))
        with pytest.raises(mysql.connector.Error, match=f"1062.*{key}"):
            admin_sql(add, (booking_id, second))
        assert admin_sql(f"SELECT {column} AS value FROM {table} WHERE booking_id = %s", (booking_id,)) == \
            [{"value": first}]


# ---------- At the same time ----------

@pytest.mark.parametrize("action", ["book", "move"])
def test_ten_requests_for_one_room_at_once(app, make_user, admin_sql, room, insert, ten, action):
    """Ten new bookings, or ten different bookings that are moved to the same time. Everybody has
    another friend: a shared friend would be locked first, and then the requests would wait for
    each other even without the lock on the room."""
    people, start = [(make_user(), make_user()) for _ in range(10)], ten + DAY
    old_bookings = [insert(user, ten + (number - 2) * HOUR) for number, (user, _) in enumerate(people)]
    with app.app_context():
        connections = [connect("member") for _ in people]
    all_ready = Barrier(10)

    def send(number):
        user, friend = people[number]
        values = [room.id, start, start + HOUR, "Test", json.dumps([friend.id])]
        all_ready.wait()        # nobody starts before all ten are here
        try:
            if action == "book":
                run(connections[number], "CALL sp_create_booking(%s, %s, %s, %s, %s, %s)", [user.id] + values)
            else:
                run(connections[number], "CALL sp_modify_booking(%s, %s, %s, %s, %s, %s, %s)",
                    [user.id, old_bookings[number]] + values)
            return "accepted"
        except mysql.connector.Error as error:
            return error.msg
        finally:
            connections[number].close()

    with ThreadPoolExecutor(10) as pool:
        answers = sorted(pool.map(send, range(10)))
    assert answers == ["The room is already booked at this time"] * 9 + ["accepted"]
    assert admin_sql("SELECT COUNT(*) AS n FROM Booking WHERE room_id = %s AND start_time = %s",
                     (room.id, start))[0]["n"] == 1


# ---------- Security: what each MySQL account may do ----------

def test_mysql_accounts_have_only_their_rights():
    """Runs database/check_security.py, which tries every statement with the real accounts."""
    result = subprocess.run([sys.executable, ROOT / "database" / "check_security.py"],
                            env={**os.environ, "ENV_FILE": str(TEST_ENV)}, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "checks passed on database 'library_test'" in result.stdout


# ---------- The whole path through the web app ----------

def test_from_registration_to_the_reports(app, client, make_user, admin_sql, room, setting, status_of, ten):
    setting("checkin_open_minutes", "2880")     # 2 days, so a booking of tomorrow can be used now
    email, friend, day = new_email(), make_user(), f"{ten:%Y-%m-%d}"
    post(client, "/register", {"full_name": "New Student", "email": email,
                               "password": PASSWORD, "password_again": PASSWORD})
    assert log_in(client, email).location == "/"
    assert room.name in client.get(f"/search?date={day}&start=10:00&end=11:00&people=2").text
    reply = post(client, "/bookings/new", {"room_id": room.id, "date": day, "start": "10:00", "end": "11:00",
                                           "purpose": "Study", "members": friend.email})
    booking_id = int(reply.location.split("/")[-1])
    assert status_of(booking_id) == "Confirmed"
    post(client, "/checkin", {"code": room.code})
    assert status_of(booking_id) == "CheckedIn"
    post(client, "/checkout", {"code": room.code})
    assert status_of(booking_id) == "Completed"

    librarian, name = app.test_client(), f"Lab {uuid.uuid4().hex[:8]}"
    log_in(librarian, "librarian.demo@vinuni.edu.vn")
    try:
        post(librarian, "/admin/rooms/new", {"room_name": name, "floor": "3", "capacity": "6", "status": "Active"})
        assert name in librarian.get("/admin/rooms", query_string={"name": name}).text
        assert name in librarian.get("/admin/reports/").text        # in the list of all rooms
    finally:
        admin_sql("DELETE FROM Room WHERE room_name = %s", (name,))


# ---------- A librarian corrects the status ----------

@pytest.fixture
def set_status(admin_sql):
    def call(actor, booking_id, status):
        admin_sql("CALL sp_set_booking_status(%s, %s, %s)", (actor.id, booking_id, status))
    return call


@pytest.mark.parametrize("minutes, status, possible", [
    (-11, "Confirmed", ""), (-10, "Confirmed", "CheckedIn"), (-1, "Cancelled", "Confirmed,CheckedIn"),
    (0, "Confirmed", "CheckedIn,Completed,Cancelled"), (9, "CheckedIn", "Completed,Cancelled"),
    (10, "CheckedIn", "Completed,Cancelled,NoShow"), (59, "NoShow", "CheckedIn,Completed,Cancelled"),
    (60, "NoShow", "Completed,Cancelled"), (60, "Completed", "Cancelled,NoShow")])
def test_possible_statuses(admin_sql, at, ten, minutes, status, possible):
    """For a booking from 10:00 to 11:00, some minutes before or after its start."""
    at(ten + timedelta(minutes=minutes))
    assert admin_sql("SELECT fn_next_statuses(%s, %s, %s) AS names", (status, ten, ten + HOUR)) == [{"names": possible}]


def test_librarian_corrects_a_no_show(make_user, admin_sql, at, book, set_status, status_of, penalties_of, ten):
    """The penalty comes and goes with the status, and the log has the name of the librarian."""
    user, librarian = make_user(), make_user("Librarian")
    booking_id = book(user, make_user(), start=ten)
    at(ten + timedelta(minutes=30))
    for status, penalties, checkins in [("NoShow", ["NoShow"], 0), ("CheckedIn", [], 1), ("Completed", [], 1),
                                        ("NoShow", ["NoShow"], 0), ("Completed", [], 0), ("Cancelled", [], 0)]:
        set_status(librarian, booking_id, status)
        assert status_of(booking_id) == status and penalties_of(user) == penalties, status
        assert admin_sql("SELECT COUNT(*) AS n FROM CheckIn WHERE booking_id = %s", (booking_id,))[0]["n"] == checkins
        assert admin_sql("SELECT new_status, changed_by FROM Booking_Log WHERE booking_id = %s "
                         "ORDER BY log_id DESC LIMIT 1", (booking_id,)) == [{"new_status": status, "changed_by": librarian.id}]


def test_status_that_is_not_possible_changes_nothing(make_user, at, book, set_status, status_of, ten):
    user, librarian = make_user(), make_user("Librarian")
    booking_id = book(user, make_user(), start=ten)
    for status in ("Completed", "NoShow", "Cancelled", "Confirmed", "Nonsense", "", None):
        with refused("cannot get this status now"):
            set_status(librarian, booking_id, status)
    with refused("cannot get this status now"):
        set_status(librarian, 0, "Completed")
    at(ten + timedelta(minutes=30))
    with refused("Only a librarian can change the status"):
        set_status(user, booking_id, "Completed")
    assert status_of(booking_id) == "Confirmed"


def test_cancelled_booking_comes_back_only_if_the_room_is_free(make_user, admin_sql, book, set_status,
                                                               status_of, ten):
    user, other, librarian = make_user(), make_user(), make_user("Librarian")
    first = book(user, other, start=ten)
    admin_sql("CALL sp_cancel_booking(%s, %s)", (user.id, first))
    second = book(other, user, start=ten + timedelta(minutes=30))
    with refused("Another group has booked the room"):
        set_status(librarian, first, "Confirmed")
    admin_sql("CALL sp_cancel_booking(%s, %s)", (other.id, second))
    set_status(librarian, first, "Confirmed")
    assert status_of(first) == "Confirmed"


def test_restored_booking_follows_the_limits(make_user, admin_sql, setting, book, set_status, ten):
    user, friend, librarian = make_user(), make_user(), make_user("Librarian")
    setting("max_bookings_per_day", 1)
    first = book(user, friend, start=ten)
    admin_sql("CALL sp_cancel_booking(%s, %s)", (user.id, first))
    book(user, friend, start=ten + 2 * HOUR)
    with refused("daily booking limit"):
        set_status(librarian, first, "Confirmed")
