"""The booking form suggests the people this user booked with before.

The buttons and the count of the group work with JavaScript (people.js). These
tests check who is in the list.
"""

import html
import re

import pytest
from conftest import post


@pytest.fixture
def booked(admin_sql, room):
    """Insert a booking of this user with these people, some days ago."""
    def insert(user, *people, days_ago=1):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "SELECT %s, %s, day + INTERVAL 9 HOUR, day + INTERVAL 10 HOUR, 'Study', 'Completed' "
                  "FROM (SELECT CURDATE() - INTERVAL %s DAY AS day) AS past", (user.id, room.id, days_ago))
        booking_id = admin_sql("SELECT MAX(booking_id) AS id FROM Booking WHERE user_id = %s",
                               (user.id,))[0]["id"]
        for person in people:
            admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, person.id))
        return booking_id
    return insert


def suggested(page):
    """The addresses on the buttons, in the order of the page."""
    return [html.unescape(email) for email in re.findall(r'data-email="([^"]*)"', page)]


def form(user, url="/bookings/new"):
    reply = user.client.get(url)
    assert reply.status_code == 200
    return reply.text


def test_form_knows_for_how_many_people_the_search_was(make_user):
    """people.js says so if the group has another size."""
    user = make_user()
    for query, number in [("", 0), ("?people=4", 4), ("?people=x", 0)]:
        assert f'data-searched="{number}"' in form(user, f"/bookings/new{query}"), query


def test_most_frequent_people_first_then_the_latest(make_user, booked):
    user, often, long_ago, recent = [make_user() for _ in range(4)]
    booked(user, often, long_ago, days_ago=9)
    booked(user, often, days_ago=8)
    booked(user, recent, days_ago=2)
    page = form(user)
    assert suggested(page) == [often.email, recent.email, long_ago.email]
    assert "People you booked with before" in page and "people.js" in page


def test_page_knows_how_many_people_fit_in_each_room(make_user, room, admin_sql):
    """people.js warns if the group is too large for the chosen room."""
    page = form(make_user(), f"/bookings/new?room_id={room.id}")
    assert re.search(rf'<option value="{room.id}"[^>]* data-capacity="4"', page)
    # calendar.js writes the name of the room and the time in the summary with the button
    assert re.search(rf'<option value="{room.id}"[^>]* data-name="{room.name}"', page)
    assert f'id="chosen-room">{room.name}</p>' in page and 'id="choice"></p>' in page
    assert 'aria-describedby="chosen-room choice">' in page
    count = admin_sql("SELECT COUNT(*) AS n FROM Room WHERE status = 'Active'")[0]["n"]
    assert page.count("data-capacity=") == count


def test_at_most_eight_people(make_user, booked):
    user = make_user()
    booked(user, *[make_user() for _ in range(9)])
    assert len(suggested(form(user))) == 8


def test_only_people_this_user_added(make_user, booked):
    """Being added by someone, or knowing someone who knows someone, is not enough."""
    user, friend, stranger = make_user(), make_user(), make_user()
    booked(user, friend)
    booked(stranger, user, friend)
    assert suggested(form(user)) == [friend.email]
    assert suggested(form(friend)) == []


def test_closed_accounts_are_left_out(make_user, booked, admin_sql):
    user, active, closed = make_user(), make_user(), make_user()
    booked(user, active, closed)
    admin_sql("UPDATE `User` SET status = 'Inactive' WHERE user_id = %s", (closed.id,))
    assert suggested(form(user)) == [active.email]


def test_only_the_count_without_earlier_bookings(make_user):
    page = form(make_user())
    assert "People you booked with before" not in page
    assert 'id="people-count"' in page and "people.js" in page
    assert 'id="people-tools" hidden' in page       # people.js shows it


def test_list_stays_when_the_form_is_refused(make_user, booked):
    user, friend = make_user(), make_user()
    booked(user, friend)
    reply = post(user.client, "/bookings/new", {"members": friend.email})
    assert "Please choose a date" in reply.text and suggested(reply.text) == [friend.email]


def test_librarian_does_not_see_who_someone_books_with(make_user, booked, admin_sql):
    """Also not for a librarian who has bookings from before, as a student."""
    user, friend, librarian = make_user(), make_user(), make_user()
    booking_id = booked(user, friend)
    booked(librarian, friend)
    admin_sql("UPDATE `User` SET role = 'Librarian' WHERE user_id = %s", (librarian.id,))
    page = form(librarian, f"/admin/bookings/{booking_id}/edit")
    assert suggested(page) == [] and "people.js" not in page and "people-count" not in page


def test_names_are_escaped(make_user, booked, admin_sql):
    user, friend = make_user(), make_user()
    name = """Ann "Bo" O'Neil <b>x</b>"""
    admin_sql("UPDATE `User` SET full_name = %s WHERE user_id = %s", (name, friend.id))
    booked(user, friend)
    page = form(user)
    assert "<b>x" not in page and name in html.unescape(page) and suggested(page) == [friend.email]


def test_two_people_with_the_same_name(make_user, booked, admin_sql):
    """Then the button also shows the first part of the address."""
    user, one, two, other = [make_user() for _ in range(4)]
    for person in (one, two):
        admin_sql("UPDATE `User` SET full_name = 'Nguyen Thi Same' WHERE user_id = %s", (person.id,))
    booked(user, one, two, other)
    names = [" ".join(text.split()) for text in re.findall(r"<button[^>]*data-email[^>]*>(.*?)</button>",
                                                           form(user), re.S)]
    for person in (one, two):
        assert f"Nguyen Thi Same ({person.email.split('@')[0]})" in names
    assert f"Name of {other.email[:17]}" in names
