"""The daily and the weekly booking limit, and the page that shows how much of them is used."""

import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from conftest import log_in, post, text_of
from flask import g

from app.rooms import bookings_made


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
    """Send the booking form, by default for tomorrow, from a new browser of this user."""
    def send(user, friend, room_id, **changes):
        browser = app.test_client()
        with browser.session_transaction() as session:
            session["user_id"], session["login_at"] = user.id, time.time()
        return post(browser, "/bookings/new", {
            "room_id": room_id, "date": f"{now + timedelta(days=1):%Y-%m-%d}", "start": "14:00", "end": "15:00",
            "purpose": "Group project", "members": friend.email, **changes})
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


# ---------- The numbers for a list of days ----------

@pytest.fixture
def limits(app):
    """Call bookings_made as this user."""
    def read(user, days, booking_id=0):
        with app.test_request_context():
            g.user = {"user_id": user.id, "role": "Student"}
            return bookings_made(days, booking_id)
    return read


def test_one_row_for_every_day(make_user, insert, limits, monday):
    """The rows are sorted by day. The week can be full on a day without any booking."""
    user = make_user()
    for number in (0, 0, 1, 2):
        insert(user, monday + timedelta(days=number))
    rows = limits(user, [monday + timedelta(days=number) for number in (7, 3, 0)])
    assert [(row["day"], row["monday"], row["in_day"], row["in_week"], row["day_full"], row["week_full"])
            for row in rows] == [(monday, monday, 2, 4, 1, 1),
                                 (monday + timedelta(days=3), monday, 0, 4, 0, 1),
                                 (monday + timedelta(days=7), monday + timedelta(days=7), 0, 0, 0, 0)]
    assert limits(user, []) == []


def test_full_is_exactly_what_the_rule_refuses(make_user, book, room, limits, now):
    """Try three bookings on each of the next six days."""
    user, friend = make_user(), make_user()
    refused = 0
    for number in range(1, 7):
        day = now.date() + timedelta(days=number)
        for hour in (9, 12, 15):
            row = limits(user, [day])[0]
            reply = book(user, friend, room.id, date=f"{day}", start=f"{hour:02}:00", end=f"{hour + 1:02}:00")
            if row["day_full"] or row["week_full"]:
                assert f"The {'daily' if row['day_full'] else 'weekly'} booking limit is reached" in reply.text
                refused += 1
            else:
                assert reply.status_code == 302, (day, hour)
    assert refused >= 6


# ---------- What the pages show ----------

# Three pages warn about the chosen day, before the user fills in the booking form
CALENDAR, SEARCH, FORM = "/calendar?day={}", "/search?date={}&start=10:00&end=11:00&people=2", "/bookings/new?date={}"

JOINED = "Bookings you only joined do not count."


def box(page):
    """The first line of "Good to know": how much of the limits is used."""
    return text_of(page.split("Good to know</h3>")[1].split("</li>")[0])


def warnings(page):
    return [text_of(part).replace(" .", ".")       # the space comes from the end of a link
            for part in re.findall(r'<div class="alert alert-warning">(.*?)</div>', page, re.S)]


def dates(monday):
    return f"{monday:%d %b} to {monday + timedelta(days=6):%d %b}"


@pytest.mark.parametrize("url", ["/", "/search"])
def test_the_search_starts_with_the_smallest_group(make_user, setting, url):
    setting("min_group_size", "3")
    field = re.search(r'<input [^>]*id="people"[^>]*>', make_user().client.get(url).text).group()
    assert 'min="3"' in field and 'value="3"' in field


def test_the_first_search_is_for_the_smallest_group(make_user, room, setting):
    """If the form shows 5 people, a room for 4 people is not in the list."""
    client = make_user().client
    assert room.name in client.get("/search").text
    setting("min_group_size", "5")
    assert room.name not in client.get("/search").text


def test_page_shows_this_week_and_next_week(make_user, insert, monday):
    user, friend = make_user(), make_user()
    insert(user, monday)
    insert(user, monday + timedelta(days=1))
    insert(user, monday + timedelta(days=2), status="Cancelled")
    insert(friend, monday + timedelta(days=3), members=[user])
    insert(user, monday + timedelta(days=7))
    assert box(user.client.get("/bookings/new").text) == (
        f"This week, {dates(monday)} 2 of 4 bookings made "
        f"Next week, {dates(monday + timedelta(days=7))} 1 of 4 bookings made At most 2 a day. {JOINED}")


@pytest.mark.parametrize("address", [CALENDAR, SEARCH, FORM])
def test_full_week_is_easy_to_notice(make_user, insert, monday, now, address):
    """In words, and at the top of the page if the chosen day is in that week."""
    user, next_monday = make_user(), monday + timedelta(days=7)
    for number in range(4):
        insert(user, monday + timedelta(days=number))
    page = user.client.get(address.format(now.date())).text
    assert warnings(page) == [f"You cannot book another room in the week of {dates(monday)}: "
                              "the limit is 4 a week, and you have made 4. "
                              f"The next day you can book is {next_monday:%A %d %B}."]
    assert warnings(user.client.get("/").text) == warnings(page)       # the home page, about today
    assert f'href="/calendar?day={next_monday}">{next_monday:%A %d %B}</a>' in page
    assert warnings(user.client.get(address.format(next_monday)).text) == []
    if address == FORM:
        assert f"This week, {dates(monday)} 4 of 4 bookings made Full" in box(page)


@pytest.mark.parametrize("address", [CALENDAR, SEARCH, FORM])
def test_full_day_is_named(make_user, insert, now, setting, address):
    user, day = make_user(), now.date() + timedelta(days=1)
    insert(user, day)
    assert warnings(user.client.get(address.format(day)).text) == []
    insert(user, day, "12:00")
    text = f"You cannot book another room on {day:%A %d %B}: the limit is 2 a day, and you have made 2."
    assert warnings(user.client.get(address.format(day)).text) == [
        f"{text} The next day you can book is {day + timedelta(days=1):%A %d %B}."]
    setting("max_advance_days", "1")        # there is no later day
    assert warnings(user.client.get(address.format(day)).text) == [text]


def book_links(user, address):
    return re.findall(r'href="/bookings/new\?[^"]+', user.client.get(address).text)


def test_no_book_buttons_that_lead_to_a_refusal(make_user, insert, now, setting, open_all_day):
    """For today and tomorrow all bookings are used, but not for the day after."""
    setting("max_bookings_per_week", "10")
    user, days = make_user(), [now.date() + timedelta(days=number) for number in range(3)]
    for day in (days[0], days[0], days[1], days[1]):
        insert(user, day)

    for day in days:
        for address in (CALENDAR, CALENDAR + "&time=23:00", SEARCH.replace("10:00", "23:00").replace("11:00", "23:45")):
            assert (book_links(user, address.format(day)) != []) == (day == days[2]), (address, day)
    assert not any("date=" in link for link in book_links(user, "/")), "the home page offers times for today"


def test_no_book_buttons_in_a_full_week_or_during_a_ban(make_user, insert, now, setting, ban):
    setting("max_bookings_per_week", "1")
    user, banned, day = make_user(), make_user(), now.date() + timedelta(days=1)
    insert(user, day)
    ban(banned)
    for address in (CALENDAR, SEARCH):
        assert book_links(make_user(), address.format(day)) != [], address
        assert book_links(user, address.format(day)) == book_links(banned, address.format(day)) == [], address
    # On the home page, the cards of a banned user have no buttons
    assert "btn-soft" in user.client.get("/").text and "btn-soft" not in banned.client.get("/").text


def test_calendar_crosses_out_full_days(make_user, insert, now):
    user, day = make_user(), now.date() + timedelta(days=1)
    for time in ("09:00", "12:00"):
        insert(user, day, time)
    page = user.client.get("/calendar").text
    full = re.findall(r'<span class="no-booking-left">(.*?)</span>', page)
    assert full == [f"{day:%d %b}"] and page.count(">no booking left</span>") == 1
    assert "no-booking-left" not in make_user().client.get("/calendar").text
    assert "no-booking-left" not in make_user("Librarian").client.get("/calendar").text


def test_warning_is_visible_after_a_search(make_user, insert, now):
    """A search opens the page at its results, so the warning must be there."""
    user, day = make_user(), now.date() + timedelta(days=1)
    for time in ("09:00", "12:00"):
        insert(user, day, time)
    before, results = user.client.get(SEARCH.format(day)).text.split('id="results"')
    assert warnings(before) == [] and len(warnings(results)) == 1


def test_booking_being_edited_does_not_count(make_user, insert, now):
    user, day = make_user(), now.date() + timedelta(days=1)
    insert(user, day, "09:00")
    booking_id = insert(user, day, "12:00", status="Confirmed")
    page = user.client.get(f"/bookings/{booking_id}/edit").text
    assert " 1 of 4 bookings made" in box(page) and "The booking you are changing is not counted here." in box(page)
    assert warnings(page) == []


def test_page_follows_the_settings(make_user, insert, monday, now, setting):
    user = make_user()
    insert(user, monday)
    setting("max_bookings_per_day", "1")
    setting("max_bookings_per_week", "1")
    setting("max_advance_days", "0")        # only today, so only this week
    assert box(user.client.get("/bookings/new").text) == \
        f"This week, {dates(monday)} 1 of 1 bookings made Full At most 1 a day. {JOINED}"
    setting("max_advance_days", "30")
    last = now.date() + timedelta(days=30)
    page = user.client.get("/bookings/new").text
    assert box(page).count("bookings made") == (last - monday).days // 7 + 1
    assert f"made {dates(last - timedelta(days=last.weekday()))} 0 of 1 bookings made At most" in box(page)


@pytest.mark.parametrize("clock, this_week, next_week", [
    ("2027-01-03 20:50", "28 Dec to 03 Jan 2 of 4", "04 Jan to 10 Jan 1 of 4"),       # Sunday evening
    ("2027-01-04 00:00", "04 Jan to 10 Jan 1 of 4", "11 Jan to 17 Jan 0 of 4"),       # a minute into Monday
    ("2026-12-28 07:00", "28 Dec to 03 Jan 2 of 4", "04 Jan to 10 Jan 1 of 4"),
])
def test_week_that_crosses_the_new_year(make_user, insert, monkeypatch, clock, this_week, next_week):
    user = make_user()
    for day in ("2026-12-31", "2027-01-01", "2027-01-04"):
        insert(user, day)
    monkeypatch.setattr("app.bookings.mysql_now", lambda: datetime.strptime(clock, "%Y-%m-%d %H:%M"))
    assert box(user.client.get("/bookings/new").text) == \
        f"This week, {this_week} bookings made Next week, {next_week} bookings made At most 2 a day. {JOINED}"


def test_librarian_still_sees_the_general_text(client, make_user, insert, now):
    booking_id = insert(make_user(), now.date() + timedelta(days=1), status="Confirmed")
    log_in(client, "librarian.demo@vinuni.edu.vn")
    page = client.get(f"/admin/bookings/{booking_id}/edit").text
    assert "limits of the person who booked" in text_of(page) and "bookings made" not in page
