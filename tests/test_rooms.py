"""The rooms in the sample data, the home page, and the day bars that show when a room is free."""

import csv
from datetime import timedelta

import pytest
from conftest import ROOT


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def open_all_day(setting):
    setting("open_time", "00:00")
    setting("close_time", "23:59")


@pytest.fixture
def insert_booking(admin_sql, room):
    def insert(user, start, status="Confirmed"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, %s, %s, 'Group project', %s)",
                  (user.id, room.id, start, start + timedelta(minutes=15), status))
    return insert


def row_of(room, page):
    """The part of the page about this room."""
    return page.split(f"<strong>{room.name}</strong>")[1].split("</li>")[0]


def quarter(now, more=0):
    """The last 15-minute mark, plus a number of quarters."""
    return now.replace(second=0, microsecond=0) - timedelta(minutes=now.minute % 15 - 15 * more)


def test_sample_rooms_match_the_list_of_the_library(admin_sql):
    """If this fails, run generate_seed.py and reset_db.sh again."""
    with open(ROOT / "database" / "discussion-rooms.csv", encoding="utf-8-sig", newline="") as file:
        lines = list(csv.reader(file))[1:]
    assert lines
    for name, floor, people, screens, boards in lines:
        rows = admin_sql("SELECT floor, capacity, (SELECT COUNT(*) FROM Room_Amenity ra "
                         "WHERE ra.room_id = r.room_id) AS equipment FROM Room r WHERE room_name = %s", (name,))
        assert rows == [{"floor": int(floor), "capacity": int(people),
                         "equipment": int(screens) + int(boards)}], name


def test_home_says_how_long_a_room_is_free(make_user, room, now, open_all_day, insert_booking):
    user = make_user()
    row = row_of(room, user.client.get("/").text)
    assert "Free until closing" in row and 'aria-label="No bookings"' in row
    start = quarter(now, more=1)
    if start.day != now.day:
        pytest.skip("too close to midnight for this test")
    insert_booking(user, start)
    assert f"Free until {start:%H:%M}" in row_of(room, user.client.get("/").text)


@pytest.mark.parametrize("status, text", [("CheckedIn", "In use"), ("Cancelled", "Free")])
def test_home_shows_a_room_in_use(make_user, room, now, open_all_day, insert_booking, status, text):
    user = make_user()
    insert_booking(user, quarter(now), status)
    row = row_of(room, user.client.get("/").text)
    assert f"{text} until" in row and ('class="busy"' in row) == (status == "CheckedIn")


def test_home_says_when_the_library_is_closed(make_user, room, now, setting):
    opens, closes = ("20:00", "22:00") if now.hour < 12 else ("08:00", "10:00")
    setting("open_time", opens)
    setting("close_time", closes)
    page = make_user().client.get("/").text
    assert f"They open from {opens} to {closes}" in page
    assert "Closed" in row_of(room, page) and "Free until" not in page and 'class="now"' not in page


def test_home_shows_the_next_booking(make_user, now, open_all_day, insert_booking):
    user = make_user()
    assert "Your next booking" not in user.client.get("/").text
    insert_booking(user, quarter(now) + timedelta(days=2))
    page = user.client.get("/").text
    assert "Your next booking" in page and "Today, " not in page
    insert_booking(user, quarter(now, more=1))
    assert "Today, " in user.client.get("/").text


def test_librarians_see_rooms_but_cannot_book(make_user, room):
    page = make_user("Librarian").client.get("/").text
    assert room.name in page and "/bookings/new" not in page and "/search" not in page


def test_search_draws_the_day(make_user, room, now, insert_booking):
    """Open from 8:00 to 21:00, so 10:00 is 120 of 780 minutes: 15.38% of the bar."""
    user = make_user()
    ten = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    insert_booking(user, ten)
    row = row_of(room, user.client.get(f"/search?date={ten:%Y-%m-%d}&start=12:00&end=13:00&people=2").text)
    assert 'aria-label="Booked 10:00 to 10:15"' in row
    assert '<rect class="busy" x="15.38%" width="1.93%"' in row
    assert '<rect class="chosen" x="30.77%" width="7.69%"' in row


def test_booking_form_suggests_a_time(make_user, room):
    page = make_user().client.get(f"/bookings/new?room_id={room.id}").text
    assert f'value="{room.id}" selected' in page and page.count("option selected") == 2
    assert 'name="date" value=""' not in page


def test_pages_follow_our_security_policy(make_user):
    """The browser blocks inline styles and scripts, so no page may need them."""
    user = make_user()
    for url in ("/", "/calendar", "/search", "/bookings", "/bookings/new", "/checkin"):
        reply = user.client.get(url)
        assert "default-src 'self'" in reply.headers["Content-Security-Policy"]
        assert "style=" not in reply.text and "<style" not in reply.text
        assert "<script>" not in reply.text and "onclick" not in reply.text
