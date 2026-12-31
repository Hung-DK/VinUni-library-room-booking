"""The calendar of all rooms: when is each room free on one day, and which rooms are free at one
time? Also how this page and the home page stay fresh."""

import re
from datetime import timedelta

import mysql.connector
import pytest
from conftest import text_of


@pytest.fixture
def day(now):
    """The day after tomorrow. Nothing on it is over, and all of it can be booked."""
    return now + timedelta(days=2)


@pytest.fixture
def book(admin_sql, make_user, room, day):
    """Book the test room on this day, for example book("10:00", "11:30")."""
    def insert(start, end, status="Confirmed", user=None):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, %s, %s, 'Group project', %s)",
                  ((user or make_user()).id, room.id, f"{day:%Y-%m-%d} {start}", f"{day:%Y-%m-%d} {end}", status))
    return insert


def calendar(user, day="", time=""):
    if hasattr(day, "year"):
        day = f"{day:%Y-%m-%d}"
    reply = user.client.get("/calendar", query_string={"day": day, "time": time})
    assert reply.status_code == 200
    return reply.text.replace("&amp;", "&")


def row_of(name, page):
    """The part of the page about this room."""
    return page.split(f">{name}</a>")[1].split("</li>")[0]


def link_of(name, page):
    """Where the name of this room leads to."""
    return re.search(r'href="([^"]+)">$', page.split(f"{name}</a>")[0]).group(1)


def free_times(name, page):
    """The times of this room to drag over, for example [("08:00", "10:00"), ("11:30", "21:00")].
    This is the decision of drag.js, written again in Python. These tests do not run drag.js."""
    opens, closes = map(int, re.search(r'data-opens="(\d+)" data-closes="(\d+)"', page).groups())
    blocks = re.findall(r'<rect class="([\w ]+)"[^>]* data-start="(\d+)" data-end="(\d+)"', row_of(name, page))
    free = []
    for start in range(0, 24 * 60, 15):
        if start < opens or start + 15 > closes or any(
                int(begin) < start if kind == "later" else int(begin) < start + 15 and int(end) > start
                for kind, begin, end in blocks):
            continue
        if free and free[-1][1] == start:
            free[-1][1] += 15
        else:
            free.append([start, start + 15])
    return [tuple(f"{minute // 60:02}:{minute % 60:02}" for minute in time) for time in free]


ALL_DAY = [("08:00", "21:00")]


def choices(label, page):
    """The row of days or of times: {text: address}, and the text of the chosen one."""
    row = re.search(rf'<nav class="days" aria-label="{label}".*?</nav>', page, re.S).group()
    links = re.findall(r"<a href=\"([^\"]+)\"(.*?)<strong>(.*?)</strong>", row, re.S)
    return {text: address for address, _, text in links}, [text for _, more, text in links if "aria-current" in more]


# ---------- The days and the times to choose from ----------

@pytest.mark.parametrize("days_ahead", [0, 7, 14, 30])
def test_one_link_for_every_day_that_can_be_booked(make_user, now, setting, days_ahead):
    setting("max_advance_days", str(days_ahead))
    row = re.search(r'aria-label="Day".*?</nav>', calendar(make_user()), re.S).group()
    assert re.findall(r'href="([^"]+)"', row) == [
        f"/calendar?day={now + timedelta(days=number):%Y-%m-%d}#day" for number in range(days_ahead + 1)]


def test_only_days_that_can_be_booked(make_user, now, day):
    user = make_user()
    days = [f"{now + timedelta(days=number):%Y-%m-%d}" for number in (-1, 0, 8)]
    for wrong in days + ["x", "2026-02-31", "0000-00-00", "9999-12-31", "2026-1-1", " ", "\0", "Ω", "1" * 5000]:
        page = calendar(user, wrong)
        assert "Today, " in page and choices("Day", page)[1] == ["Today"], wrong[:20]
    assert choices("Day", calendar(user, now + timedelta(days=7)))[1] == [f"{now:%a}"]
    page = calendar(user, day)
    assert f"{day:%A %d %B}</h2>" in page and "Today, " not in page


def test_the_full_opening_hours_can_be_chosen(make_user, day, open_from):
    user = make_user()
    times, chosen = choices("Time", calendar(user, day))
    assert list(times) == ["All day"] + [f"{hour}:00" for hour in range(8, 21)] and chosen == ["All day"]
    for wrong in ("7:00", "07:00", "21:00", "24:00", "14:30", "14", "14:00:00", "x", " ", "\0", "Ω", "1" * 5000):
        assert choices("Time", calendar(user, day, wrong))[1] == ["All day"], wrong[:20]
    open_from("09:30", "12:00")
    assert list(choices("Time", calendar(user, day))[0]) == ["All day", "10:00", "11:00"]


def test_the_links_keep_the_day_and_the_time(make_user, day):
    page, date = calendar(make_user(), day, "14:00"), f"{day:%Y-%m-%d}"
    times, chosen = choices("Time", page)
    assert chosen == ["14:00"] and times["15:00"] == f"/calendar?day={date}&time=15:00#time"
    assert times["All day"] == f"/calendar?day={date}#time"
    assert choices("Day", page)[0][f"{day:%a}"] == f"/calendar?day={date}&time=14:00#day"


# ---------- All day ----------

@pytest.mark.parametrize("bookings, expected", [
    ([], ALL_DAY),
    ([("10:00", "11:30")], [("08:00", "10:00"), ("11:30", "21:00")]),
    ([("09:30", "10:00"), ("10:00", "20:45")], [("08:00", "09:30"), ("20:45", "21:00")]),
    ([("08:00", "21:00")], [])])
def test_free_times_to_drag_over(make_user, room, book, day, bookings, expected):
    for start, end in bookings:
        book(start, end)
    page = calendar(make_user(), day)
    row = row_of(room.name, page)
    assert free_times(room.name, page) == expected and row.count('class="busy"') == len(bookings)
    text = ", ".join(f"{start} to {end}" for start, end in bookings)
    assert f'aria-label="{f"Booked {text}" if text else "No bookings"}"' in row


@pytest.mark.parametrize("time, link_has", [("", ""), ("14:00", "&start=14:00&end=15:00")])
def test_the_chosen_time_opens_the_filled_in_form(make_user, room, day, time, link_has):
    """The button for the chosen time opens the link of the room, with this start and end (all-rooms.js)."""
    user = make_user()
    link = link_of(room.name, calendar(user, day, time))
    assert link == f"/bookings/new?room_id={room.id}&date={day:%Y-%m-%d}{link_has}"
    page = user.client.get(f"{link.removesuffix(link_has)}&start=11:15&end=12:30").text
    assert f'value="{room.id}" selected' in page and f'name="date" value="{day:%Y-%m-%d}"' in page
    assert re.findall(r"<option selected>(.*?)<", page) == ["11:15", "12:30"]


def test_who_can_drag(make_user, room, day, setting, ban):
    """Only somebody who can book on this day. For everybody else the bars are pictures."""
    def can_drag(user, time):
        page = calendar(user, day, time)
        parts = ['class="timeline"', 'id="chosen-time"', "drag.js", "all-rooms.js", "to choose"]
        assert len({part in page for part in parts}) == 1, "all of them, or none"
        # home.js replaces the list every minute. The script keeps its two pieces outside of it.
        assert parts[1] not in page.split('<div id="room-list">')[1].split("\n</div>\n")[0]
        assert room.name in page
        return parts[0] in page
    student, banned = make_user(), make_user()
    ban(banned)
    for time in ("", "14:00"):
        assert can_drag(student, time) and can_drag(make_user("Staff"), time)
        assert not can_drag(banned, time) and not can_drag(make_user("Librarian"), time)
    # all-rooms.js and calendar.js use functions of app.js and drag.js, so they come after them
    for address, script in ((f"/calendar?day={day:%Y-%m-%d}", "all-rooms.js"), ("/bookings/new", "calendar.js")):
        page = student.client.get(address).text
        assert page.index("app.js") < page.index("drag.js") < page.index(script)
    setting("max_bookings_per_day", "0")
    assert not can_drag(student, "")


def test_all_day_the_name_of_a_room_opens_the_form_with_a_suggestion(make_user, room, book, day):
    book("08:00", "10:15")
    user = make_user()
    link = link_of(room.name, calendar(user, day))
    assert link == f"/bookings/new?room_id={room.id}&date={day:%Y-%m-%d}"
    assert re.findall(r"<option selected>(.*?)<", user.client.get(link).text) == ["10:15", "11:15"]


def test_own_bookings_have_their_own_colour(make_user, room, day, admin_sql):
    creator, member, stranger = make_user(), make_user(), make_user()
    admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
              "VALUES (%s, %s, %s, %s, 'Group project')",
              (creator.id, room.id, f"{day:%Y-%m-%d} 10:00", f"{day:%Y-%m-%d} 11:00"))
    admin_sql("INSERT INTO Booking_Member SELECT booking_id, %s FROM Booking WHERE room_id = %s", (member.id, room.id))
    for user, colour, label in ((creator, "busy mine", " by you"), (member, "busy mine", " by you"),
                                (stranger, "busy", "")):
        page = calendar(user, day)
        assert f'<rect class="{colour}"' in row_of(room.name, page) and f"Booked 10:00 to 11:00{label}\"" in page
        assert ("Your bookings" in page) == (user is not stranger)


def test_cancelled_bookings_leave_the_room_free(make_user, room, book, day):
    book("10:00", "11:00", "Cancelled")
    assert free_times(room.name, calendar(make_user(), day)) == ALL_DAY


def test_the_page_knows_the_longest_booking(make_user, day, setting):
    setting("max_duration_minutes", "90")
    page = calendar(make_user(), day)
    assert 'data-longest="90"' in page and "to choose up to 90 minutes, or tap" in text_of(page)


def test_free_times_begin_when_the_library_opens(make_user, room, day, open_from):
    open_from("08:30", "10:15")
    page = calendar(make_user(), day)
    assert free_times(room.name, page) == [("08:30", "10:15")]
    assert list(choices("Time", page)[0]) == ["All day", "9:00", "10:00"]


def test_saturday_has_its_own_hours(make_user, room, saturday, admin_sql):
    """Open for eight hours, so one hour is 12.5% of the width. Two days later is a Monday."""
    user, date = make_user(), f"{saturday:%Y-%m-%d}"
    admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
              "VALUES (%s, %s, %s, %s, 'Group project')",
              (make_user().id, room.id, f"{date} 10:00", f"{date} 11:00"))
    page = calendar(user, saturday)
    assert "Open 09:00 to 17:00." in page
    assert list(choices("Time", page)[0]) == ["All day"] + [f"{hour}:00" for hour in range(9, 17)]
    assert free_times(room.name, page) == [("09:00", "10:00"), ("11:00", "17:00")]
    assert '<rect class="busy" x="12.5%" width="12.5%"' in row_of(room.name, page)
    page = calendar(user, saturday, "16:00")
    assert "until closing" in row_of(room.name, page) and "&start=16:00&end=17:00" in link_of(room.name, page)
    for closed in ("08:00", "17:00"):
        assert choices("Time", calendar(user, saturday, closed))[1] == ["All day"]

    monday = calendar(user, saturday + timedelta(days=2))
    assert "Open 08:00 to 21:00." in monday and free_times(room.name, monday) == ALL_DAY


def test_bookings_outside_the_opening_hours(make_user, room, book, day, setting):
    """The hours can change after a booking. The library is open for 13 hours, so one is 7.69% of the width."""
    setting("max_bookings_per_day", "4")        # after these three, this user can still book
    user = make_user()
    for start, end in (("06:00", "07:00"), ("07:00", "09:00"), ("22:00", "23:00")):
        book(start, end, user=user)
    page = calendar(user, day)
    assert free_times(room.name, page) == [("09:00", "21:00")]
    places = re.findall(r'class="busy mine" x="([\d.]+)%" width="([\d.]+)%"', row_of(room.name, page))
    assert [tuple(map(float, place)) for place in places] == [(0, 0), (0, 7.69), (100, 0)]
    assert row_of(room.name, page).count(">You</text>") == 1, "only where a part of the booking can be seen"
    assert "until closing" in row_of(room.name, calendar(user, day, "20:00"))


def test_everything_is_drawn_in_the_right_place(make_user, room, book, day, open_from):
    """The library is open for ten hours here, so one hour is 10% of the width."""
    open_from("08:00", "18:00")
    book("10:00", "11:30")
    user = make_user()
    row = row_of(room.name, calendar(user, day))
    assert '<rect class="busy" x="20.0%" width="15.0%"' in row and 'data-start="600" data-end="690"' in row
    assert '<rect class="chosen" x="60.0%" width="10.0%"' in row_of(room.name, calendar(user, day, "14:00"))


# ---------- At one time ----------

@pytest.mark.parametrize("bookings, title, until, link", [
    ([], "Free", "closing", "&start=14:00&end=15:00"),
    ([("13:00", "14:00")], "Free", "closing", "&start=14:00&end=15:00"),
    ([("14:15", "15:00")], "Free for a shorter time", "14:15", "&start=14:00&end=14:15"),
    ([("15:00", "16:00")], "Free", "15:00", "&start=14:00&end=15:00"),
    # The room is booked: the link suggests the first free time after it
    ([("14:00", "15:00")], "Booked", "15:00", "&start=15:00&end=16:00"),
    ([("13:15", "14:30"), ("15:00", "16:00")], "Booked", "14:30", "&start=14:30&end=15:00"),
    ([("13:00", "21:00")], "Booked", "closing", "")])
def test_free_or_booked_at_two(make_user, room, book, day, bookings, title, until, link):
    for start, end in bookings:
        book(start, end)
    page = calendar(make_user(), day, "14:00")
    assert page.split(f">{room.name}</a>")[0].rsplit("<h3", 1)[1].startswith(f">{title}</h3>")
    assert re.findall(r"until (\S+)", row_of(room.name, page)) == [until]
    assert link_of(room.name, page) == f"/bookings/new?room_id={room.id}&date={day:%Y-%m-%d}{link}"


def test_counts_the_rooms_that_are_free_for_the_whole_hour(make_user, room, book, day, admin_sql):
    rooms = admin_sql("SELECT COUNT(*) AS n FROM Room WHERE status = 'Active'")[0]["n"]
    user = make_user()

    def free():
        text = text_of(calendar(user, day, "14:00"))
        return int(re.search(rf"(\d+) of {rooms} rooms are free from 14:00 to 15:00\.", text).group(1))
    before = free()
    book("14:45", "15:15")
    assert free() == before - 1


def test_agrees_with_the_room_search_for_the_whole_week(make_user, admin_sql, now):
    """Ask the procedure about every quarter of an hour: which rooms are free?"""
    user, midnight = make_user(), now.replace(hour=0, minute=0, second=0, microsecond=0)
    names = [row["room_name"] for row in admin_sql("SELECT room_name FROM Room WHERE status = 'Active'")]
    # The event does this every minute. Until then, the calendar still shows a booking 10 minutes
    # after its start without a check-in, and the search already offers the room.
    admin_sql("CALL sp_close_expired_bookings()")
    checked = 0
    for number in range(8):
        day = midnight + timedelta(days=number)
        free = {}       # "14:15" -> the names of the rooms that are free from 14:15 to 14:30
        for minute in range(480, 1260, 15):
            start = day + timedelta(minutes=minute)
            if min(abs(start + wait - now) for wait in (timedelta(0), timedelta(minutes=10), timedelta(days=-7))
                   ) < timedelta(seconds=20):
                pytest.skip("the time could pass during this test")
            try:
                rooms = admin_sql("CALL sp_search_rooms(%s, %s, 1, '[]')", (start, start + timedelta(minutes=15)))
            except mysql.connector.Error as error:
                assert error.errno == 1644      # over, or it cannot be booked yet
                rooms = []
            free[f"{start:%H:%M}"] = [room["room_name"] for room in rooms]

        page = calendar(user, day)
        for name in names:
            shown = free_times(name, page)
            for time, rooms in free.items():
                assert any(start <= time < end for start, end in shown) == (name in rooms), (name, day, time)
            checked += 1

        for hour in ("09:00", "12:00", "15:00", "20:00"):
            if now < day.replace(hour=int(hour[:2])) <= now + timedelta(days=7):
                page = calendar(user, day, hour)
                first = page.split("<h3>Booked</h3>")[0]
                assert sorted(re.findall(r'<div class="name">.*?>([^<>]+)</a>', first, re.S)) == sorted(free[hour])
                checked += 1
    assert checked >= 8 * len(names) + 24


# ---------- Today, and the last day ----------

def test_what_is_over_is_not_offered(make_user, room, now, open_all_day):
    page = calendar(make_user())
    assert 'class="now"' in page and "Cannot be booked" in page
    assert list(choices("Time", page)[0]) == ["All day"] + [f"{hour}:00" for hour in range(now.hour + 1, 24)]
    assert all(start > f"{now:%H:%M}" for start, _ in free_times(room.name, page))


def test_other_days_have_no_now(make_user, day, open_all_day):
    page = calendar(make_user(), day)
    assert not any(text in page for text in ('class="now"', 'class="past"', 'class="later"', "Cannot be booked"))


def test_after_closing_time(make_user, room, open_from):
    open_from("00:00", "00:01")
    page = calendar(make_user())
    assert "The library is closed for today." in page and 'class="now"' not in page
    assert free_times(room.name, page) == []
    assert '<rect class="past" width="100%"' in row_of(room.name, page)


def test_last_day_opens_little_by_little(make_user, room, now, open_all_day):
    """The page must say the same as sp_check_booking_time, which counts in hours, not in days."""
    user, last = make_user(), now + timedelta(days=7)
    text = "For now you can only book start times up to"
    page = calendar(user, last)
    assert text in page and 'class="later"' in page and "Cannot be booked" in page
    # The last quarter of an hour in which a booking can start
    assert free_times(room.name, page)[-1][0] <= f"{last:%H:%M}" < free_times(room.name, page)[-1][1]
    assert text not in calendar(user) and text not in calendar(user, last - timedelta(days=1))
    assert text not in calendar(make_user("Librarian"), last)

    def search(start):
        address = f"/search?date={start:%Y-%m-%d}&start={start:%H:%M}&end={start + timedelta(minutes=1):%H:%M}"
        return user.client.get(address).text
    assert "This date is too far ahead" not in search(last - timedelta(minutes=2))
    assert "This date is too far ahead" in search(last + timedelta(minutes=2))


def test_stripes_are_on_every_page_that_needs_them(make_user, room, now, day, open_all_day):
    """style.css draws them with the pattern in the legend. So each page with times that cannot be
    booked must have this pattern, and only once."""
    user, last = make_user(), f"{now + timedelta(days=7):%Y-%m-%d}"
    for url in ("/calendar", f"/calendar?day={last}", f"/search?date={last}&start=00:00&end=00:01",
                f"/bookings/new?room_id={room.id}", f"/rooms/calendar?room={room.id}"):
        page = user.client.get(url).text
        assert re.search(r'<rect class="(past|later)"', page) and page.count('id="stripes"') == 1, url
    assert 'id="stripes"' not in calendar(user, day)


def test_last_day_before_the_library_opens(make_user, room, now, open_from):
    """At 7:30 nothing can be booked yet on the last day: it starts with the first time, at 8:00."""
    open_from("23:58", "23:59")
    page = calendar(make_user(), now + timedelta(days=7))
    assert "You can book this day from 23:58 today." in page and "start times up to" not in page
    assert '<rect class="later" x="0%" width="100%"' in row_of(room.name, page)


# ---------- Who sees what ----------

def test_librarians_see_the_bookings_of_a_room(make_user, room, day):
    user, date = make_user("Librarian"), f"{day:%Y-%m-%d}"
    for time in ("", "14:00"):
        page = calendar(user, day, time)
        assert link_of(room.name, page) == f"/admin/?room={room.id}&from={date}&to={date}"
        assert "/bookings/new" not in page and "Tap a room to see its bookings." in page
    assert re.search(r'<a href="/" aria-current="page">', page), "the calendar belongs to Today in their menu"


def test_closed_rooms_are_not_in_the_calendar(make_user, room, admin_sql):
    user = make_user()
    assert room.name in calendar(user)
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room.id,))
    assert room.name not in calendar(user)


def test_the_menu_and_the_home_page_lead_to_the_calendar(make_user):
    page = make_user().client.get("/").text
    assert page.count('href="/calendar"') == 2
    assert make_user("Librarian").client.get("/").text.count('href="/calendar"') == 1


def test_only_with_a_login(client):
    assert client.get("/calendar?time=14:00").location == "/login?next=/calendar?time%3D14:00"


# ---------- The list that refreshes itself ----------

@pytest.mark.parametrize("address, what_changes", [
    ("/", "Free until"), ("/calendar", 'class="now"'), ("/calendar?time=23:00", 'class="now"')])
def test_the_refreshed_part_has_everything_that_changes(make_user, room, open_all_day, address, what_changes):
    page = make_user().client.get(address).text
    before, after = page.split('<div id="room-list">')
    assert room.name in after and what_changes in after and what_changes not in before
    # home.js compares this text with the new page, to notice that a new day has begun
    assert page.count('id="day"') == 1 and "home.js" in page
    # It is there even without a booking, or home.js could not show a new one
    assert page.count('<div id="next-booking">') == (address == "/")


def test_home_says_which_day_it_shows(make_user, now, open_all_day):
    page = make_user().client.get("/").text
    assert f'id="day">Rooms today, {now:%d %B}</h2>' in page and "rooms are free right now" in page


@pytest.mark.parametrize("address", ["/", "/calendar"])
def test_the_login_page_has_no_room_list(client, address):
    """So home.js changes nothing if the user logged out in another tab."""
    assert "room-list" not in client.get(address, follow_redirects=True).text
