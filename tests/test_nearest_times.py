"""Suggesting other times when a room search finds nothing."""

import html
import re
from datetime import datetime, time, timedelta
from urllib.parse import parse_qsl, urlsplit

import mysql.connector
import pytest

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


def test_suggests_the_nearest_times(make_user, now, fill, free_rooms, setting):
    """For several searches: look for the nearest times in another way and compare."""
    client = make_user().client
    tomorrow = datetime.combine(now.date() + timedelta(days=1), time())
    for days_ahead, first, last in [(7, "14:00", "15:00"),
                                    (7, "08:00", "09:00"),      # there is no earlier time
                                    (7, "20:00", "21:00"),      # there is no later time
                                    (7, "10:15", "12:15"),
                                    (2, "14:00", "15:00")]:     # there is at most one next day
        setting("max_advance_days", str(days_ahead))
        start, end = (datetime.combine(tomorrow, time.fromisoformat(text)) for text in (first, last))
        fill(start, end)

        def nearest(step, tries, enough):
            times = [(start + number * step, end + number * step) for number in range(1, tries + 1)]
            open_times = [(a, b) for a, b in times if OPENS <= a.time() and b.time() <= CLOSES
                          and a.date() == b.date() and a <= now + timedelta(days=days_ahead)]
            return [(a, b) for a, b in open_times if free_rooms(a, b)][:enough]

        expected = []
        for a, b in (nearest(timedelta(minutes=-15), 12, 1) + nearest(timedelta(minutes=15), 12, 1)
                     + nearest(timedelta(days=1), 7, 3)):
            day = "" if a.date() == start.date() else f"{a:%a %d %b}, "
            rooms = free_rooms(a, b)
            expected.append((search_url(a, b) + "&sort=room_name#results",
                             f"{day}{a:%H:%M} to {b:%H:%M}, {rooms} room{'' if rooms == 1 else 's'}"))
        page = client.get(search_url(start, end)).text
        assert "0 free rooms" in page
        assert sorted(suggestions(page)) == sorted(expected), (first, last)
        assert expected, "this test needs at least one free room near a full hour"


def test_a_suggestion_is_the_same_search_at_another_time(make_user, now, fill, admin_sql):
    client = make_user().client
    amenity = admin_sql("SELECT amenity_id FROM Room_Amenity JOIN Room USING (room_id) WHERE status = 'Active' "
                        "GROUP BY amenity_id ORDER BY COUNT(*) DESC LIMIT 1")[0]["amenity_id"]
    start = datetime.combine(now.date() + timedelta(days=1), time(14))
    fill(start, start + timedelta(hours=1))
    page = client.get(search_url(start, start + timedelta(hours=1),
                                 f"&people=3&amenity={amenity}&sort=capacity")).text
    assert suggestions(page)
    for address, text in suggestions(page):
        values = dict(parse_qsl(urlsplit(address).query))
        assert (values["people"], values["amenity"], values["sort"]) == ("3", str(amenity), "capacity")
        assert address.endswith("#results")
        rooms = text.split(", ")[-1].replace("room", "free room")
        assert f">{rooms}</h2>" in client.get(address).text, text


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
