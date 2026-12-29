"""The booking cards: check-in times, the calendar file, and booking again."""

import html
import re
from datetime import datetime, timedelta

import mysql.connector
import pytest
from conftest import log_in, post

from app.bookings import next_same_weekday
from app.db import connect, run


@pytest.fixture
def now(admin_sql):
    return admin_sql("SELECT NOW() AS now")[0]["now"]


@pytest.fixture
def add_booking(admin_sql, room, now):
    """Insert a booking of this room: by default tomorrow from 10:00 to 11:00."""
    tomorrow = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0)

    def insert(user, *members, start=tomorrow, end=None, status="Confirmed", purpose="Group project"):
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, status, purpose) "
                  "VALUES (%s, %s, %s, %s, %s, %s)",
                  (user.id, room.id, start, end or start + timedelta(hours=1), status, purpose))
        booking_id = admin_sql("SELECT MAX(booking_id) AS id FROM Booking WHERE user_id = %s",
                               (user.id,))[0]["id"]
        for member in members:
            admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, member.id))
        return booking_id
    return insert


@pytest.fixture
def add_booking_now(add_booking, now, setting):
    """Insert a booking of today that has just started, so it is current at any time of the day."""
    if (now.hour, now.minute) >= (23, 45):
        pytest.skip("In the last 15 minutes of a day, no booking of today can still be going on")
    setting("noshow_grace_minutes", "60")      # so the event does not close it during the test
    start = now.replace(minute=now.minute // 15 * 15, second=0)

    def insert(user, *members, **changes):
        return add_booking(user, *members, **{"start": start, "end": now.replace(hour=23, minute=45, second=0),
                                              **changes})
    insert.start = start
    return insert


def text_of(page):
    """The visible text of a page, with single spaces."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


# ---------- Check-in times ----------

def test_check_in_times_are_the_ones_mysql_accepts(app, admin_sql, make_user, room, add_booking_now, setting):
    """Ask sp_check_in itself, one second around both times. One connection can have its own clock."""
    setting("checkin_open_minutes", "25")
    user, friend = make_user(), make_user()
    booking_id = add_booking_now(user, friend)
    opens = add_booking_now.start - timedelta(minutes=25)
    closes = add_booking_now.start + timedelta(minutes=60)
    for person in (user, friend):
        for address in ("/", "/bookings"):
            assert f"Check in between {opens:%H:%M} and {closes:%H:%M}" in text_of(person.client.get(address).text)

    def can_check_in(moment):
        with app.app_context():
            connection = connect("member")
        try:
            run(connection, "SET timestamp = UNIX_TIMESTAMP(%s)", (moment,))
            run(connection, "CALL sp_check_in(%s, %s)", (user.id, room.code))
        except mysql.connector.Error as error:
            assert "no booking to check in to" in error.msg
            return False
        finally:
            connection.close()
        admin_sql("DELETE FROM CheckIn WHERE booking_id = %s", (booking_id,))
        admin_sql("UPDATE Booking SET status = 'Confirmed' WHERE booking_id = %s", (booking_id,))
        return True

    second = timedelta(seconds=1)
    assert [can_check_in(moment) for moment in (opens - second, opens, closes - second, closes)] == \
        [False, True, True, False]


def test_the_button_is_there_when_check_in_is_open(make_user, add_booking, now, setting, admin_sql):
    user, friend = make_user(), make_user()
    start = now.replace(minute=now.minute // 15 * 15, second=0) + timedelta(minutes=30)     # 15 to 30 minutes from now
    if f"{start:%H:%M}" == "23:45":
        start += timedelta(minutes=15)      # a booking ends on the day on which it starts
    booking_id = add_booking(user, friend, start=start, end=start + timedelta(minutes=15))

    def buttons():
        return [re.findall(r"(Check in|Check out)</a>", person.client.get(address).text)
                for person in (user, friend) for address in ("/", "/bookings")]
    setting("checkin_open_minutes", "0")
    assert buttons() == [[]] * 4
    setting("checkin_open_minutes", "60")
    assert buttons() == [["Check in"]] * 4
    admin_sql("UPDATE Booking SET status = 'CheckedIn' WHERE booking_id = %s", (booking_id,))
    assert buttons() == [["Check out"]] * 4


def test_no_button_when_the_time_to_check_in_is_over(make_user, add_booking_now, setting):
    user = make_user()
    add_booking_now(user)
    assert "Check in</a>" in user.client.get("/").text
    setting("noshow_grace_minutes", "0")        # the event has not closed the booking yet
    assert "Check in</a>" not in user.client.get("/").text


def test_other_bookings_show_no_check_in_times(make_user, add_booking, add_booking_now, now):
    user = make_user()
    add_booking(user)                                       # another day
    add_booking_now(user, status="CheckedIn")
    add_booking_now(user, status="Cancelled")
    midnight = now.replace(hour=0, minute=0, second=0)
    if now - midnight > timedelta(minutes=15):              # over, but not closed by the event yet
        add_booking_now(user, start=midnight, end=midnight + timedelta(minutes=15))
    assert "Check in between" not in user.client.get("/bookings").text


# ---------- Clear names, and the marked menu item ----------

def test_links_say_which_booking_they_are_for(make_user, room, add_booking, now):
    """A screen reader can list all links of a page, and then "Edit, Edit, Edit" helps nobody."""
    user = make_user()
    start = (now + timedelta(days=2)).replace(hour=9, minute=0, second=0)
    add_booking(user, start=start)
    add_booking(user, start=start + timedelta(hours=2))
    page = user.client.get("/bookings").text
    for word in ("Edit", "Cancel", "Add to calendar"):
        assert re.findall(rf'aria-label="{word}: (.+?)"', page) == \
            [f"{room.name}, {start:%d %B}, 09:00", f"{room.name}, {start:%d %B}, 11:00"]


def test_the_menu_shows_which_part_a_booking_page_belongs_to(make_user, add_booking):
    user, librarian = make_user(), make_user("Librarian")
    booking_id = add_booking(user)
    for person, address, item in ((user, "/bookings/new", "Find a room"),
                                  (user, f"/bookings/{booking_id}/edit", "My bookings"),
                                  (user, f"/bookings/{booking_id}/cancel", "My bookings"),
                                  (librarian, f"/admin/bookings/{booking_id}/edit", "Bookings"),
                                  (librarian, f"/admin/bookings/{booking_id}/cancel", "Bookings")):
        menu = re.search(r'<nav class="site-nav".*?</nav>', person.client.get(address).text, re.S).group()
        assert re.findall(r'aria-current="page">.*?<span>(.*?)</span>', menu, re.S) == [item], address


# ---------- Add to calendar ----------

def read_calendar(reply):
    """Read a calendar file: {"VEVENT": {"SUMMARY": ...}, "VALARM": {...}, ...}."""
    assert reply.status_code == 200 and reply.content_type == "text/calendar; charset=utf-8"
    lines = reply.data.split(b"\r\n")
    assert lines.pop() == b""                       # the last line ends with a line break too
    assert all(len(line) <= 75 and b"\r" not in line and b"\n" not in line for line in lines)
    assert [line.decode() for line in lines]        # no letter is cut in half

    parts, open_parts = {}, []
    for line in reply.text.replace("\r\n ", "").split("\r\n")[:-1]:
        name, value = line.split(":", 1)
        if name == "BEGIN":
            open_parts.append(value)
            parts[value] = {}
        elif name == "END":
            assert open_parts.pop() == value
        else:
            assert name not in parts[open_parts[-1]]
            # "\\;" means ";" and "\\n" means a new line. A loose ";" or "," is a mistake.
            assert not re.search(r"[;,]", re.sub(r"\\.", "", value)), line
            parts[open_parts[-1]][name] = re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], value)
    assert open_parts == []
    return parts


def vietnam_time(text):
    """'20261230T070000Z' is 14:00 in Vietnam."""
    return datetime.strptime(text, "%Y%m%dT%H%M%SZ") + timedelta(hours=7)


def test_calendar_file(make_user, room, add_booking, admin_sql, now):
    user, friend = make_user(), make_user()
    booking_id = add_booking(user, friend, purpose="Secret surprise party")
    booking = admin_sql("SELECT start_time, end_time FROM Booking WHERE booking_id = %s", (booking_id,))[0]

    for person in (user, friend):
        assert f"/bookings/{booking_id}/calendar.ics" in person.client.get("/bookings").text
        reply = person.client.get(f"/bookings/{booking_id}/calendar.ics")
        assert f"room-booking-{booking_id}.ics" in reply.headers["Content-Disposition"]
        parts = read_calendar(reply)
        event = parts["VEVENT"]
        assert parts["VCALENDAR"]["VERSION"] == "2.0" and parts["VCALENDAR"]["PRODID"]
        assert vietnam_time(event["DTSTART"]) == booking["start_time"]
        assert vietnam_time(event["DTEND"]) == booking["end_time"]
        assert timedelta(0) <= vietnam_time(event["DTSTAMP"]) - now < timedelta(minutes=1)
        assert event["SUMMARY"] == f"{room.name}, VinUni Library"
        assert event["LOCATION"] == f"{room.name}, floor 9, VinUni Library"
        assert event["DESCRIPTION"] == \
            "Check in between 09:50 and 10:10.\nIf the booking changes, this event does not."
        assert parts["VALARM"] == {"ACTION": "DISPLAY", "TRIGGER": "-PT10M",
                                   "DESCRIPTION": f"Check-in is open for {room.name}"}
        # Many people share their calendar, so the rest stays private
        for private in ("Secret", "surprise", "@vinuni.edu.vn", "Name of", user.email[:17], friend.email[:17]):
            assert private not in reply.text.replace("\r\n ", "")


def test_calendar_file_keeps_its_uid(make_user, add_booking, admin_sql):
    """The UID tells a calendar app that a second file is about the same booking."""
    user = make_user()
    first, second = add_booking(user), add_booking(user)

    def uid(booking_id):
        return read_calendar(user.client.get(f"/bookings/{booking_id}/calendar.ics"))["VEVENT"]["UID"]

    before = uid(first)
    admin_sql("UPDATE Booking SET start_time = start_time - INTERVAL 1 HOUR WHERE booking_id = %s", (first,))
    assert uid(first) == before != uid(second)


@pytest.mark.parametrize("name", [
    "Phòng họp số 1; tầng 2, dãy A", 'A\\B "C": <b>&amp;', "🎉" * 40, "x" * 41, "a,b;c\\n,\\;", "Two\nlines"])
def test_odd_room_names_in_a_calendar_file(make_user, room, add_booking, admin_sql, name):
    name = f"{name} {room.code}"                    # a room name must be unique
    admin_sql("UPDATE Room SET room_name = %s WHERE room_id = %s", (name, room.id))
    user = make_user()
    event = read_calendar(user.client.get(f"/bookings/{add_booking(user)}/calendar.ics"))["VEVENT"]
    assert event["SUMMARY"] == f"{name}, VinUni Library"


@pytest.mark.parametrize("minutes", ["0", "45", "60"])
def test_calendar_reminder_follows_the_setting(make_user, add_booking, setting, minutes):
    setting("checkin_open_minutes", minutes)
    user = make_user()
    parts = read_calendar(user.client.get(f"/bookings/{add_booking(user)}/calendar.ics"))
    assert parts["VALARM"]["TRIGGER"] == f"-PT{minutes}M"


def test_calendar_file_is_only_for_the_group(client, make_user, add_booking):
    user, friend = make_user(), make_user()
    address = f"/bookings/{add_booking(user, friend)}/calendar.ics"
    assert make_user().client.get(address).status_code == 404
    assert make_user("Librarian").client.get(address).status_code == 403
    assert client.get(address).location.startswith("/login")
    assert user.client.get(f"/bookings/{'9' * 30}/calendar.ics").status_code == 404


def test_no_calendar_file_for_a_booking_that_is_over(make_user, add_booking, now):
    user = make_user()
    yesterday = now.replace(hour=10, minute=0, second=0) - timedelta(days=1)
    for changes in ({"status": "Cancelled"}, {"start": yesterday, "status": "Completed"},
                    {"start": yesterday, "status": "NoShow"}):
        booking_id = add_booking(user, **changes)
        assert user.client.get(f"/bookings/{booking_id}/calendar.ics").status_code == 404
    assert "calendar.ics" not in user.client.get("/bookings").text


# ---------- Book again ----------

@pytest.fixture
def old_booking(add_booking, now):
    """Insert a booking that ended 9 days ago."""
    start = now.replace(hour=14, minute=30, second=0) - timedelta(days=9)

    def insert(user, *members, **changes):
        return add_booking(user, *members, **{"start": start, "status": "Completed", **changes})
    insert.start = start
    return insert


def form_values(page):
    """What the browser sends if the user changes nothing in the booking form."""
    def chosen(name):
        options = re.search(rf'<select[^>]*name="{name}".*?</select>', page, re.S).group()
        return re.search(r'<option (?:value="(\d*)" )?selected[^>]*>\s*([^<\n]*)', options)

    room = chosen("room_id")
    return {"room_id": room[1] if room else "",
            "date": re.search(r'name="date" value="([^"]*)"', page)[1],
            "start": chosen("start")[2], "end": chosen("end")[2],
            "purpose": html.unescape(re.search(r'name="purpose"[^>]*value="([^"]*)"', page)[1]),
            "members": html.unescape(re.search(r'name="members"[^>]*>([^<]*)<', page)[1])}


def test_book_again(make_user, room, old_booking, admin_sql, now):
    user, *friends = [make_user() for _ in range(3)]
    old_booking(user, *friends, purpose='Thesis & "slides"')
    page = user.client.get("/bookings").text
    link = re.search(r'href="(/bookings/new\?[^"]*)"', page)[1]
    assert re.fullmatch(r"/bookings/new\?again=\d+", link)     # no email address in the address

    form = form_values(user.client.get(link).text)
    day = datetime.strptime(form["date"], "%Y-%m-%d")
    assert day.weekday() == old_booking.start.weekday()
    assert now < day.replace(hour=14, minute=30) <= now + timedelta(days=7)
    assert form == {"room_id": str(room.id), "date": form["date"], "start": "14:30", "end": "15:30",
                    "purpose": 'Thesis & "slides"', "members": "\n".join(sorted(f.email for f in friends))}

    count = "SELECT COUNT(*) AS n FROM Booking WHERE user_id = %s"
    assert admin_sql(count, (user.id,))[0]["n"] == 1        # opening the form books nothing
    assert post(user.client, link, form).location == "/bookings"
    new = admin_sql("SELECT * FROM Booking WHERE user_id = %s ORDER BY booking_id DESC LIMIT 1", (user.id,))[0]
    assert (new["room_id"], new["start_time"], new["status"]) == \
        (room.id, day.replace(hour=14, minute=30), "Confirmed")


def test_next_same_weekday():
    """Every hour of a week, for old bookings on every weekday."""
    week = [datetime(2026, 12, 28) + timedelta(hours=hour) for hour in range(7 * 24)]
    for now in (moment + timedelta(minutes=5) for moment in week):
        for start in (datetime(2026, 11, day, 14, 30) for day in range(2, 9)):
            day = next_same_weekday(start, now, 7)
            assert (day.weekday(), day.hour, day.minute) == (start.weekday(), 14, 30)
            assert now < day < now + timedelta(days=7)      # the next one, not a later one


def test_next_same_weekday_that_is_too_far_ahead():
    """Then it is the first day on which the time is not over yet."""
    thursday = datetime(2026, 12, 31, 12, 0)
    for start, expected in ((datetime(2026, 12, 21, 14, 30), datetime(2026, 12, 31, 14, 30)),
                            (datetime(2026, 12, 21, 9, 0), datetime(2027, 1, 1, 9, 0))):
        assert next_same_weekday(start, thursday, 3) == expected


def test_book_again_follows_the_booking_window(make_user, old_booking, setting, now):
    setting("max_advance_days", "1")
    user = make_user()
    form = form_values(user.client.get(f"/bookings/new?again={old_booking(user)}").text)
    first = now if now < now.replace(hour=14, minute=30, second=0) else now + timedelta(days=1)
    assert (form["date"], form["start"]) == (f"{first:%Y-%m-%d}", "14:30")


def test_book_again_in_a_room_that_is_closed_now(make_user, room, old_booking, admin_sql):
    user, friend = make_user(), make_user()
    booking_id = old_booking(user, friend)
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room.id,))
    reply = user.client.get(f"/bookings/new?again={booking_id}")
    assert reply.status_code == 200
    assert f"{room.name} cannot be booked at the moment. Please choose another room." in text_of(reply.text)
    form = form_values(reply.text)
    assert form["room_id"] == "" and form["start"] == "14:30" and form["members"] == friend.email
    assert f'value="{room.id}"' not in reply.text       # and it is not in the list of rooms


def test_book_again_with_someone_whose_account_is_inactive(make_user, old_booking, admin_sql):
    """Rule 16: they cannot book, but they can still be in someone else's booking."""
    user, friend = make_user(), make_user()
    link = f"/bookings/new?again={old_booking(user, friend)}"
    admin_sql("UPDATE `User` SET status = 'Inactive' WHERE user_id = %s", (friend.id,))
    form = form_values(user.client.get(link).text)
    assert form["members"] == friend.email
    assert post(user.client, link, form).location == "/bookings"


def test_only_the_creator_can_book_again(client, make_user, old_booking):
    user, member = make_user(), make_user()
    link = f"/bookings/new?again={old_booking(user, member)}"
    assert "Book again" in user.client.get("/bookings").text
    assert "Book again" not in member.client.get("/bookings").text
    for person in (member, make_user()):
        assert person.client.get(link).status_code == 404
    assert make_user("Librarian").client.get(link).status_code == 403
    for odd in ("", "x", "0", "-1", "9" * 30):
        assert user.client.get(f"/bookings/new?again={odd}").status_code == 404

    login = client.get(link).location       # after the login, the link still works
    assert log_in(client, "student.demo@vinuni.edu.vn", url=login).location == link


def test_no_book_again_for_current_bookings_or_a_banned_user(make_user, add_booking, old_booking, admin_sql):
    user = make_user()
    add_booking(user)
    assert "Book again" not in user.client.get("/bookings").text
    old_booking(user, status="Cancelled")
    assert user.client.get("/bookings").text.count(">Book again<") == 1
    admin_sql("INSERT INTO Ban (user_id, start_date, end_date, reason) "
              "VALUES (%s, NOW(), NOW() + INTERVAL 1 DAY, 'Test')", (user.id,))
    assert "Book again" not in user.client.get("/bookings").text
