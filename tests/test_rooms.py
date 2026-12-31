"""The rooms in the sample data, the home page, and the day bars that show when a room is free."""

import csv
import html
import re
from datetime import datetime, timedelta

import pytest
from conftest import ROOT

from app.home import free_places


@pytest.fixture
def insert_booking(admin_sql, room):
    def insert(user, start, status="Confirmed"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, %s, %s, 'Group project', %s)",
                  (user.id, room.id, start, start + timedelta(minutes=15), status))
    return insert


def row_of(room, page):
    """The part of the page about this room."""
    return re.split(f">{room.name}</(?:a|strong)>", page)[1].split("</li>")[0]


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
    assert "Free until closing" in row_of(room, user.client.get("/").text)
    start = quarter(now, more=1)
    if start.day != now.day:
        pytest.skip("too close to midnight for this test")
    insert_booking(user, start)
    assert f"Free until {start:%H:%M}" in row_of(room, user.client.get("/").text)


@pytest.mark.parametrize("status, text", [("CheckedIn", "In use"), ("Cancelled", "Free")])
def test_home_shows_a_room_in_use(make_user, room, now, open_all_day, insert_booking, admin_sql, status, text):
    user, room.name = make_user(), f"0{room.name}"       # by name, it would be the first room
    admin_sql("UPDATE Room SET floor = 1, room_name = %s WHERE room_id = %s", (room.name, room.id))
    insert_booking(user, quarter(now), status)
    page = user.client.get("/").text
    assert f"{text} until" in row_of(room, page)
    # The room that can be booked soonest comes first. With the same time: the one that is free now
    cards = [(re.findall(r">(\d\d:\d\d)</a>", card)[:1] or ["later"], "Free until" not in card)
             for card in page.split('<li class="room-card">')[1:]]
    assert len(cards) > 19 and cards == sorted(cards)


def test_home_offers_the_next_free_times(make_user, room, now, open_all_day, insert_booking):
    """In every hour the first quarter from which the room is free for one hour."""
    if now.hour == 23:
        pytest.skip("too close to midnight for this test")
    user = make_user()
    taken = [quarter(now, more=1), quarter(now, more=3)]       # the 15 minutes between them are free
    for start in taken:
        insert_booking(make_user(), start)
    first_of_hour = {}
    for start in (quarter(now, more=number) for number in range(2, 96)):
        in_this_hour = [other for other in taken if start <= other < start + timedelta(hours=1)]
        if start.date() == now.date() and start.hour < 23 and not in_this_hour:
            first_of_hour.setdefault(start.hour, start)
    expected = [f"{start:%H:%M}" for start in first_of_hour.values()]
    row = row_of(room, user.client.get("/").text)
    links = re.findall(r'aria-label="Book ([^"]+)"\s+href="([^"]+)">(\d\d:\d\d)</a>', row)
    assert [time for *_, time in links] == expected[:3]
    for name, address, time in links:
        assert name.startswith(f"{room.name}, {time} to ")
        form = user.client.get(html.unescape(address)).text
        assert f'value="{room.id}" selected' in form and f"<option selected>{time}</option>" in form


@pytest.mark.parametrize("bookings, expected", [
    ([], ["08:00", "09:00", "10:00"]),
    # At 10:00 only 15 minutes are free. But a whole hour is free from 10:30 on
    ([(8, 10), (10.25, 10.5)], ["10:30", "11:00", "12:00"]),
    ([(8, 19.75), (20.75, 21)], ["19:45"]),
    ([(8, 20.25)], [])])
def test_a_free_hour_can_begin_at_every_quarter(bookings, expected):
    """With fixed times, so that this test is the same at every time of the day."""
    def at(hour):
        return datetime(2026, 12, 30) + timedelta(hours=hour)
    busy = [{"start": at(start), "end": at(end)} for start, end in bookings]
    hour = timedelta(hours=1)
    places = free_places(busy, at(8), at(21), at(7), at(21), hour, shortest=hour)
    assert [f"{start:%H:%M}" for start, _ in places][:3] == expected
    assert all(end - start == hour for start, end in places)


def test_home_says_when_no_time_is_left_today(make_user, room, now, open_from):
    open_from("00:00", f"{now + timedelta(minutes=1):%H:%M}" if now.hour < 23 else "23:59")
    row = row_of(room, make_user().client.get("/").text)
    if now.hour < 23:
        assert "No free hour left today" in row and f'/bookings/new?room_id={room.id}">Another day</a>' in row


def test_the_drawing_shows_the_size_and_the_equipment(make_user, room, admin_sql):
    client = make_user().client
    row = row_of(room, client.get("/").text)
    assert row.count('class="chair"') == 4 and 'class="screen"' not in row and 'class="board"' not in row
    for amenity, screens, boards in [("Whiteboard", 0, 1), ("TV screen", 1, 1), ("Second whiteboard", 1, 2)]:
        admin_sql("INSERT INTO Room_Amenity SELECT %s, amenity_id FROM Amenity WHERE amenity_name = %s", (room.id, amenity))
        row = row_of(room, client.get("/").text)
        assert (row.count('class="screen"'), row.count('class="board"')) == (screens, boards), amenity


def test_home_says_when_the_library_is_closed(make_user, room, now, open_from, setting):
    opens, middle, closes = ("20:00", "21:00", "22:00") if now.hour < 12 else ("08:00", "09:00", "10:00")
    open_from(opens, closes)
    page = make_user().client.get("/").text
    assert f"They are open from {opens} to {closes}." in page
    assert room.name in page and " until " not in page
    setting("weekend_open_time", middle)
    page = make_user().client.get("/").text
    assert f"They are open from {opens} to {closes}, on weekends {middle} to {closes}." in page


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
    assert f'href="/admin/?room={room.id}">Bookings today</a>' in row_of(room, page)
    assert "/bookings/new" not in page and "/search" not in page


def test_search_draws_the_day(make_user, room, now, insert_booking):
    """Open from 8:00 to 21:00, so 10:00 is 120 of 780 minutes: 15.38% of the bar."""
    user = make_user()
    ten = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    insert_booking(user, ten)
    row = row_of(room, user.client.get(f"/search?date={ten:%Y-%m-%d}&start=12:00&end=13:00&people=2").text)
    assert 'aria-label="Booked 10:00 to 10:15 by you"' in row
    assert '<rect class="busy mine" x="15.38%" width="1.93%"' in row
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
