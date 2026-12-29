"""Suggesting other times when a room search finds nothing."""

import html
import re
from datetime import datetime, time, timedelta
from urllib.parse import parse_qsl, urlsplit

import mysql.connector
import pytest
from conftest import post

from app import bookings

OPENS, CLOSES = time(8), time(21)
SUGGESTED = "There is a free room at these times"


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def fill(admin_sql, make_user):
    """Book every room for this time, so that a search finds nothing. The
    bookings are deleted after the test, because the other tests need free rooms."""
    user = make_user()

    def book_all(start, end):
        while start < end:      # in quarters, to fill the gaps between other bookings too
            next_quarter = start + timedelta(minutes=15)
            admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
                      "SELECT %s, room_id, %s, %s, 'Full house' FROM Room "
                      "WHERE status = 'Active' AND room_id NOT IN "
                      "(SELECT room_id FROM Booking WHERE status IN ('Confirmed', 'CheckedIn') "
                      " AND start_time < %s AND end_time > %s)",
                      (user.id, start, next_quarter, next_quarter, start))
            start = next_quarter

    yield book_all
    admin_sql("DELETE FROM Booking_Log WHERE booking_id IN "
              "(SELECT booking_id FROM Booking WHERE user_id = %s)", (user.id,))
    admin_sql("DELETE FROM Booking WHERE user_id = %s", (user.id,))


@pytest.fixture
def free_rooms(admin_sql):
    """Count the free rooms with our own query, not with the procedure."""
    def count(start, end, people=2):
        return admin_sql("SELECT COUNT(*) AS n FROM Room WHERE status = 'Active' AND capacity >= %s "
                         "AND room_id NOT IN (SELECT room_id FROM Booking "
                         "WHERE status IN ('Confirmed', 'CheckedIn') AND start_time < %s AND end_time > %s)",
                         (people, end, start))[0]["n"]
    return count


def search_url(start, end, more="&people=2"):
    return f"/search?date={start:%Y-%m-%d}&start={start:%H:%M}&end={end:%H:%M}{more}"


def suggestions(page):
    """The suggested times as a list of (address, text)."""
    times = re.search(r'<ul class="times">(.*?)</ul>', page, re.S)
    links = re.findall(r'<a class="[^"]*" href="([^"]*)">(.*?)</a>', times.group(1), re.S) if times else []
    return [(html.unescape(address), " ".join(html.unescape(text).split())) for address, text in links]


def test_exact_suggestions_if_only_one_room_fits(make_user, now, room, admin_sql):
    """Only this room has the amenity, so we know every time at which it is free."""
    user = make_user()
    client = user.client
    admin_sql("INSERT INTO Amenity (amenity_name) VALUES (%s)", (room.name,))
    amenity = admin_sql("SELECT amenity_id FROM Amenity WHERE amenity_name = %s", (room.name,))[0]["amenity_id"]
    admin_sql("INSERT INTO Room_Amenity VALUES (%s, %s)", (room.id, amenity))
    start = datetime.combine(now.date() + timedelta(days=1), time(14))
    admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
              "VALUES (%s, %s, %s, %s, 'Until a quarter to 3')",
              (user.id, room.id, start, start + timedelta(minutes=45)))
    try:
        page = client.get(search_url(start, start + timedelta(hours=1),
                                     f"&people=3&amenity={amenity}&sort=capacity")).text
        days = [start + timedelta(days=number) for number in (1, 2, 3)]
        assert [text for _, text in suggestions(page)] == [
            "13:00 to 14:00, 1 room", "14:45 to 15:45, 1 room",
            *(f"{day:%a %d %b}, 14:00 to 15:00, 1 room" for day in days)]
        for address, text in suggestions(page):     # the same search at another time
            assert dict(parse_qsl(urlsplit(address).query)).items() >= {
                "people": "3", "amenity": str(amenity), "sort": "capacity"}.items()
            assert address.endswith("#results") and ">1 free room</h2>" in client.get(address).text, text
    finally:
        admin_sql("DELETE FROM Room_Amenity WHERE amenity_id = %s", (amenity,))
        admin_sql("DELETE FROM Amenity WHERE amenity_id = %s", (amenity,))


def test_booking_form_if_no_other_room_is_free(make_user, now, room, fill):
    """The link finds the nearest free times for the same group."""
    user, friend, tomorrow = make_user(), make_user(), f"{now + timedelta(days=1):%Y-%m-%d}"
    fill(*(datetime.fromisoformat(f"{tomorrow} {hour}:00") for hour in (14, 15)))
    page = post(user.client, "/bookings/new", {
        "room_id": room.id, "date": tomorrow, "start": "14:00", "end": "15:00",
        "purpose": "Group project", "members": friend.email}).text
    assert "already booked at this time" in page and "No other room is free at this time" in page
    link = f"/search?date={tomorrow}&start=14:00&end=15:00&people=2#results"
    assert link in html.unescape(page) and SUGGESTED in user.client.get(link).text


@pytest.mark.parametrize("first, last, days_ahead", [
    ("14:00", "15:00", 7),
    ("08:00", "09:00", 7),      # there is no earlier time
    ("20:00", "21:00", 7),      # there is no later time
    ("10:15", "12:15", 7),
    ("14:00", "15:00", 2)])     # there is at most one next day
def test_nearest_times_in_a_full_library(make_user, now, fill, free_rooms, setting, first, last, days_ahead):
    """Look for the nearest times in another way and compare the whole list."""
    setting("max_advance_days", str(days_ahead))
    tomorrow = now.date() + timedelta(days=1)
    start, end = (datetime.combine(tomorrow, time.fromisoformat(text)) for text in (first, last))
    fill(start, end)

    def nearest(step, tries, enough):
        times = [(start + number * step, end + number * step) for number in range(1, tries + 1)]
        return [(a, b) for a, b in times if a.date() == b.date() and OPENS <= a.time() and b.time() <= CLOSES
                and a <= now + timedelta(days=days_ahead) and free_rooms(a, b)][:enough]

    expected = []
    for a, b in (nearest(timedelta(minutes=-15), 12, 1) + nearest(timedelta(minutes=15), 12, 1)
                 + nearest(timedelta(days=1), 7, 3)):
        day = "" if a.date() == tomorrow else f"{a:%a %d %b}, "
        rooms = free_rooms(a, b)
        expected.append((search_url(a, b) + "&sort=room_name#results",
                         f"{day}{a:%H:%M} to {b:%H:%M}, {rooms} room{'' if rooms == 1 else 's'}"))
    page = make_user().client.get(search_url(start, end)).text
    assert "0 free rooms" in page
    assert [text for _, text in suggestions(page)] == [text for _, text in expected]
    assert [sorted(address.split("&")) for address, _ in suggestions(page)] == \
        [sorted(address.split("&")) for address, _ in expected]


def test_group_that_is_too_large_for_every_room(make_user, now, monkeypatch):
    calls = []
    find_rooms = bookings.find_rooms
    monkeypatch.setattr(bookings, "find_rooms", lambda *wanted: calls.append(wanted) or find_rooms(*wanted))
    start = datetime.combine(now.date() + timedelta(days=1), time(14))
    page = make_user().client.get(search_url(start, start + timedelta(hours=1), "&people=100")).text
    assert "0 free rooms" in page and "Try fewer people" in page
    assert SUGGESTED not in page and suggestions(page) == []
    assert len(calls) <= 32      # every call takes time, and the user is waiting


def test_no_suggestions_if_there_are_rooms_or_the_time_is_refused(make_user, now, room, monkeypatch):
    monkeypatch.setattr(bookings, "nearest_times", lambda *wanted: pytest.fail("not needed"))
    client = make_user().client
    tomorrow = datetime.combine(now.date() + timedelta(days=1), time())
    page = client.get(search_url(tomorrow.replace(hour=14), tomorrow.replace(hour=15))).text
    assert room.name in page and SUGGESTED not in page
    page = client.get(search_url(tomorrow.replace(hour=6), tomorrow.replace(hour=7))).text
    assert "outside opening hours" in page and SUGGESTED not in page and "0 free rooms" not in page


def test_only_a_refused_time_is_left_out(make_user, now, monkeypatch):
    """Any other error, here a lock that took too long, is not hidden."""
    def find_rooms(start, *others):
        if start.hour == 14 and start.minute == 0:
            return []
        raise mysql.connector.DatabaseError(errno=1205)
    monkeypatch.setattr(bookings, "find_rooms", find_rooms)
    start = datetime.combine(now.date() + timedelta(days=1), time(14))
    assert make_user().client.get(search_url(start, start + timedelta(hours=1))).status_code == 500


def test_a_refused_time_does_not_end_the_search(monkeypatch):
    """Like a library that closes from 12:00 to 13:00."""
    def find_rooms(start, *others):
        if start.hour == 12:
            raise mysql.connector.DatabaseError(errno=1644)
        return ["a room"] if start.hour == 13 else []
    monkeypatch.setattr(bookings, "find_rooms", find_rooms)
    eleven = datetime(2026, 12, 30, 11)
    found = bookings.other_times(eleven, eleven + timedelta(hours=1), 2, [],
                                 step=timedelta(minutes=15), tries=12, enough=1)
    assert found == [{"start": eleven.replace(hour=13), "end": eleven.replace(hour=14), "free": 1}]
