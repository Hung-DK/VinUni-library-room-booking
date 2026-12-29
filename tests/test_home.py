"""The home page on another day than today, and its room list that stays fresh."""

import re
from datetime import timedelta

import pytest


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def next_day(now):
    """The day after tomorrow. In the evening, the page suggests tomorrow without being asked."""
    return now + timedelta(days=2)


@pytest.fixture
def book(admin_sql, make_user, room, next_day):
    """Book the test room on this day, for example book("10:00", "11:30")."""
    def insert(start, end, status="Confirmed"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, %s, %s, 'Group project', %s)",
                  (make_user().id, room.id, f"{next_day:%Y-%m-%d} {start}", f"{next_day:%Y-%m-%d} {end}", status))
    return insert


def home(user, day=""):
    reply = user.client.get("/", query_string={"day": day} if day else {})
    assert reply.status_code == 200
    return reply.text.replace("&amp;", "&")


def row_of(room, page):
    """The part of the page about this room."""
    return page.split(f"<strong>{room.name}</strong>")[1].split("</li>")[0]


def day_links(page):
    """The addresses in the row of days, and the one that is chosen."""
    row = re.search(r'<nav class="days".*?</nav>', page, re.S).group()
    return re.findall(r'href="([^"]+)"', row), re.findall(r'href="([^"]+)"\s+id="day" aria-current="page"', row)


# ---------- The row of days ----------

@pytest.mark.parametrize("days_ahead", [0, 7, 14, 30])
def test_one_link_for_every_day_that_can_be_booked(make_user, now, setting, days_ahead):
    setting("max_advance_days", str(days_ahead))
    links, chosen = day_links(home(make_user()))
    assert links == ["/#day"] + [f"/?day={now + timedelta(days=number):%Y-%m-%d}#day"
                                 for number in range(1, days_ahead + 1)]
    assert chosen == ["/#day"]


def test_another_day(make_user, room, next_day):
    page = home(make_user(), f"{next_day:%Y-%m-%d}")
    assert f"Rooms on {next_day:%A %d %B}</h2>" in page and f"<title>{next_day:%A %d %B}" in page
    assert day_links(page)[1] == [f"/?day={next_day:%Y-%m-%d}#day"]
    assert "Free all day" in row_of(room, page) and 'aria-label="No bookings"' in row_of(room, page)
    # Nothing about this moment
    for text in ('class="now"', 'class="past"', "right now", "Free until", "Closed"):
        assert text not in page


def test_only_days_that_can_be_booked(make_user, now):
    user = make_user()
    days = [f"{now + timedelta(days=number):%Y-%m-%d}" for number in (-1, 0, 8)]
    for day in days + ["x", "2026-02-31", "0000-00-00", "9999-12-31", "2026-1-1", " ", "\0", "Ω", "1" * 5000]:
        page = home(user, day)
        assert "Rooms today</h2>" in page and day_links(page)[1] == ["/#day"], day[:20]
    last = f"{now + timedelta(days=7):%Y-%m-%d}"
    assert day_links(home(user, last))[1] == [f"/?day={last}#day"]


def test_last_day_opens_little_by_little(make_user, now, setting):
    """The page must say the same as sp_check_booking_time, which counts in hours, not in days."""
    setting("open_time", "00:00")
    setting("close_time", "23:59")
    user, last = make_user(), now + timedelta(days=7)
    text = "For now you can only book start times up to"
    assert text in home(user, f"{last:%Y-%m-%d}")
    assert text not in home(user) and text not in home(user, f"{last - timedelta(days=1):%Y-%m-%d}")
    assert text not in home(make_user("Librarian"), f"{last:%Y-%m-%d}")

    def search(start):
        address = f"/search?date={start:%Y-%m-%d}&start={start:%H:%M}&end={start + timedelta(minutes=1):%H:%M}"
        return user.client.get(address).text
    assert "This date is too far ahead" not in search(last - timedelta(minutes=2))
    assert "This date is too far ahead" in search(last + timedelta(minutes=2))


def test_last_day_before_the_library_opens(make_user, now, setting):
    """At 7:30 nothing can be booked yet on the last day: it starts with the first time, at 8:00."""
    setting("open_time", "23:58")
    setting("close_time", "23:59")
    page = home(make_user(), f"{now + timedelta(days=7):%Y-%m-%d}")
    assert "You can book this day from 23:58 today." in page and "start times up to" not in page


# ---------- How much of the day is free ----------

@pytest.mark.parametrize("times, text", [
    ([("10:00", "11:30")], "11 h 30 min free"),
    ([("08:00", "12:00"), ("12:00", "20:00")], "1 h free"),
    ([("08:00", "20:15")], "45 min free"),
    ([("08:00", "21:00")], "Fully booked")])
def test_free_time(make_user, room, book, next_day, times, text):
    """Open from 8:00 to 21:00, so 13 hours."""
    for start, end in times:
        book(start, end)
    assert f"</svg>{text}</span>" in " ".join(row_of(room, home(make_user(), f"{next_day:%Y-%m-%d}")).split())


def test_cancelled_bookings_leave_the_room_free(make_user, room, book, next_day):
    book("10:00", "11:00", "Cancelled")
    assert "Free all day" in row_of(room, home(make_user(), f"{next_day:%Y-%m-%d}"))


def test_bookings_outside_the_opening_hours(make_user, room, book, next_day):
    """The hours can change after a booking. Only the time inside them counts: 8:00 to 9:00."""
    book("06:00", "07:00")
    book("07:00", "09:00")
    book("21:00", "22:00")
    assert "12 h free" in row_of(room, home(make_user(), f"{next_day:%Y-%m-%d}"))


# ---------- The links and the search form ----------

def test_booking_link_takes_the_day_along(make_user, room, book, next_day):
    """The booking page then suggests the first free hour of that day."""
    book("08:00", "09:30")
    user, day = make_user(), f"{next_day:%Y-%m-%d}"
    link = f"/bookings/new?room_id={room.id}&date={day}"
    assert f'href="{link}"' in row_of(room, home(user, day))
    page = user.client.get(link).text
    assert f'name="date" value="{day}"' in page
    assert re.findall(r"<option selected>(.*?)<", page) == ["09:30", "10:30"]
    assert f'href="/bookings/new?room_id={room.id}"' in row_of(room, home(user))


def test_librarian_link_takes_the_day_along(make_user, room, next_day):
    user, day = make_user("Librarian"), f"{next_day:%Y-%m-%d}"
    row = row_of(room, home(user, day))
    assert f'href="/admin/?room={room.id}&date={day}"' in row and "/bookings/new" not in row
    assert f"Bookings of {room.name} on {next_day:%A %d %B}" in row
    assert f'href="/admin/?room={room.id}"' in row_of(room, home(user))


def test_search_form_starts_with_the_day(make_user, next_day):
    page = home(make_user(), f"{next_day:%Y-%m-%d}")
    assert f'name="date" value="{next_day:%Y-%m-%d}"' in page
    assert re.findall(r"<option selected>(.*?)<", page) == ["08:00", "09:00"]


# ---------- The list that refreshes itself ----------

def test_only_today_refreshes_itself(make_user, next_day):
    """home.js swaps the element room-list. Another day does not change by itself."""
    user = make_user()
    assert "home.js" in home(user) and "home.js" not in home(user, f"{next_day:%Y-%m-%d}")
    assert "home.js" not in user.client.get("/search").text


def test_the_refreshed_part_has_everything_that_changes(make_user, room, setting):
    setting("open_time", "00:00")
    setting("close_time", "23:59")
    before, after = home(make_user()).split('<div id="room-list">')
    assert "rooms are free right now" in after and "Free until closing" in row_of(room, after)
    assert 'class="now"' in after and 'class="now"' not in before
    # home.js compares this date with the new page, to notice that a new day has begun
    assert before.count('id="day"') == 1


def test_the_login_page_has_no_room_list(client):
    """So home.js changes nothing if the user logged out in another tab."""
    assert "room-list" not in client.get("/", follow_redirects=True).text
