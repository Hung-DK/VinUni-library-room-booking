"""The daily and the weekly booking limit, and the page that shows how much of them is used."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from conftest import post


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def monday(now):
    """The first day of this week."""
    return now.date() - timedelta(days=now.weekday())


@pytest.fixture
def insert(admin_sql, room):
    """Put a booking of 45 minutes in the table without checking any rule. It is
    over by default, so the event that looks for no-shows leaves it alone."""
    def run(user, day, time="10:00", status="Completed", members=()):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, TIMESTAMP(%s, %s), TIMESTAMP(%s, %s) + INTERVAL 45 MINUTE, 'Test', %s)",
                  (user.id, room.id, day, time, day, time, status))
        booking_id = admin_sql("SELECT MAX(booking_id) AS id FROM Booking WHERE user_id = %s",
                               (user.id,))[0]["id"]
        for member in members:
            admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, member.id))
        return booking_id
    return run


@pytest.fixture
def made(admin_sql):
    """The number that the database counts for the limits."""
    def count(user_id, first_day, days, booking_id=0):
        return admin_sql("SELECT fn_bookings_made(%s, %s, %s, %s) AS n",
                         (user_id, first_day, days, booking_id))[0]["n"]
    return count


# ---------- What counts ----------

def test_which_bookings_count(make_user, insert, made, monday):
    user, friend = make_user(), make_user()
    for status in ("Confirmed", "CheckedIn", "Completed", "NoShow"):
        insert(user, monday, status=status)
    insert(user, monday, status="Cancelled")
    insert(friend, monday, members=[user])      # made by somebody else
    left_out = insert(user, monday)
    assert made(user.id, monday, 1) == 5
    assert made(user.id, monday, 1, left_out) == 4
    assert made(friend.id, monday, 1) == 1


def test_a_day_and_a_week_have_exact_edges(make_user, insert, made, monday):
    user = make_user()
    for day, time in ((-1, "23:00"), (0, "00:00"), (0, "23:00"), (6, "23:00"), (7, "00:00")):
        insert(user, monday + timedelta(days=day), time)
    assert made(user.id, monday, 1) == 2
    assert made(user.id, monday, 7) == 3
    assert made(user.id, monday + timedelta(days=7), 7) == 1


def test_same_numbers_as_python(admin_sql, made, monday):
    """Every person in the sample data, for last week, this week and next week."""
    first, days = monday - timedelta(days=7), 21
    bookings = {}
    for row in admin_sql("SELECT user_id, DATE(start_time) AS day FROM Booking WHERE status <> 'Cancelled' "
                         "AND start_time >= %s AND start_time < %s", (first, first + timedelta(days=days))):
        bookings.setdefault(row["user_id"], []).append((row["day"] - first).days)
    assert len(bookings) > 100
    for user_id, numbers in bookings.items():
        for week in range(3):
            assert made(user_id, first + timedelta(days=7 * week), 7) == sum(n // 7 == week for n in numbers)
        assert made(user_id, first + timedelta(days=numbers[0]), 1) == numbers.count(numbers[0])


# ---------- The rule ----------

@pytest.fixture
def book(app, now):
    """Send the booking form for tomorrow, from a new browser of this user."""
    def send(user, friend, room_id):
        browser = app.test_client()
        with browser.session_transaction() as session:
            session["user_id"] = user.id
        return post(browser, "/bookings/new", {
            "room_id": room_id, "date": f"{now + timedelta(days=1):%Y-%m-%d}", "start": "14:00", "end": "15:00",
            "purpose": "Group project", "members": friend.email})
    return send


def test_the_week_runs_from_monday_to_sunday(make_user, insert, book, room, setting, now):
    user, friend = make_user(), make_user()
    setting("max_bookings_per_day", "20")       # on a Sunday, tomorrow is the Monday below
    setting("max_bookings_per_week", "2")
    tomorrow = now.date() + timedelta(days=1)
    monday = tomorrow - timedelta(days=tomorrow.weekday())
    for day in (-2, -1, 7, 8):          # the weekend before, and the week after
        insert(user, monday + timedelta(days=day))
    insert(user, monday)
    assert book(user, friend, room.id).status_code == 302
    assert "The weekly booking limit is reached" in book(user, friend, room.id).text


@pytest.fixture
def ten_rooms(admin_sql):
    codes = [uuid.uuid4().hex[:8].upper() for _ in range(10)]
    for code in codes:
        admin_sql("INSERT INTO Room (room_name, floor, capacity, checkin_code) VALUES (%s, 9, 4, %s)",
                  (f"Test room {code}", code))
    yield [admin_sql("SELECT room_id FROM Room WHERE checkin_code = %s", (code,))[0]["room_id"] for code in codes]
    for code in codes:
        admin_sql("UPDATE Room SET status = 'Inactive' WHERE checkin_code = %s", (code,))


@pytest.mark.parametrize("limit, word", [("max_bookings_per_day", "daily"), ("max_bookings_per_week", "weekly")])
def test_one_person_sends_ten_requests_at_once(make_user, book, ten_rooms, setting, admin_sql, limit, word):
    """Ten rooms, so the lock on the room cannot help: only the lock on the person can."""
    setting("max_bookings_per_day", "20")
    setting("max_bookings_per_week", "50")
    setting(limit, "2")
    user, friend = make_user(), make_user()
    with ThreadPoolExecutor(10) as pool:
        replies = list(pool.map(lambda room_id: book(user, friend, room_id), ten_rooms))
    assert sum(reply.status_code == 302 for reply in replies) == 2
    assert sum(f"The {word} booking limit is reached" in reply.text for reply in replies) == 8
    assert admin_sql("SELECT COUNT(*) AS n FROM Booking WHERE user_id = %s", (user.id,))[0]["n"] == 2
