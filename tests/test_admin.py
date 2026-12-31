"""The librarian pages: bookings, rooms, amenities, users and settings."""

import html
import re
import time
import uuid
from datetime import timedelta

import mysql.connector
import pytest
import segno
from conftest import PASSWORD, log_in, new_email, post
from flask import g

from app.admin import CODE_LETTERS
from app.db import transaction

ODD_TEXTS = ["' OR 1=1 -- ", "%", "\\", "<script>alert(1)</script>", "9" * 40]


@pytest.fixture
def librarian(make_user):
    return make_user("Librarian")


@pytest.fixture
def insert_booking(admin_sql, room, now):
    """Insert a booking of 15 minutes. By default: tomorrow at 10:00."""
    def insert(user, *members, start=None, status="Confirmed", purpose="Group project"):
        start = start or (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose, status) "
                  "VALUES (%s, %s, %s, %s, %s, %s)",
                  (user.id, room.id, start, start + timedelta(minutes=15), purpose, status))
        booking_id = admin_sql("SELECT LAST_INSERT_ID() AS id")[0]["id"]
        for member in members:
            admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, member.id))
        return booking_id
    return insert


@pytest.fixture
def all_settings(admin_sql):
    """The settings as a form. They are put back after the test."""
    rows = admin_sql("SELECT setting_key, setting_value FROM System_Setting")
    yield {row["setting_key"]: row["setting_value"] for row in rows}
    for row in rows:
        admin_sql("UPDATE System_Setting SET setting_value = %s WHERE setting_key = %s",
                  (row["setting_value"], row["setting_key"]))


def text_of(reply):
    """The visible text of a page, with single spaces."""
    body = reply.text.split("<main", 1)[1]
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())


# ---------- Who may open these pages ----------

def admin_addresses(app):
    """Every address below /admin, found automatically, so a new page is tested too."""
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith("/admin"):
            for method in rule.methods & {"GET", "POST"}:
                yield method, re.sub(r"<int:\w+>", "1", rule.rule)


@pytest.mark.parametrize("role", ["Student", "Staff"])
def test_others_get_403_on_every_page(app, make_user, role):
    client = make_user(role).client
    addresses = list(admin_addresses(app))
    assert len(addresses) >= 20
    for method, address in addresses:
        reply = client.get(address) if method == "GET" else post(client, address)
        assert reply.status_code == 403, (method, address)


def test_every_form_needs_a_csrf_token(app, librarian):
    for method, address in admin_addresses(app):
        if method == "POST":
            assert librarian.client.post(address).status_code == 400, address


# ---------- Bookings ----------

def test_booking_list_shows_today_first(make_user, librarian, room, now, insert_booking):
    user = make_user()
    today = now.replace(hour=9, minute=0, second=0, microsecond=0)
    insert_booking(user, start=today, status="Completed", purpose="From today")
    insert_booking(user, purpose="From tomorrow")
    page = librarian.client.get(f"/admin/?view=list&room={room.id}").text
    assert "From today" in page and "From tomorrow" not in page
    page = librarian.client.get(f"/admin/?room={room.id}&from=&to=").text
    assert page.index("From tomorrow") < page.index("From today")


def test_bookings_of_a_period(make_user, librarian, room, now, insert_booking):
    """Both days belong to the period, from their first to their last minute."""
    user = make_user()
    days = [(now + timedelta(days=100 + number)).replace(minute=0, second=0, microsecond=0) for number in range(6)]
    insert_booking(user, start=days[1].replace(hour=23, minute=30), purpose="On day 1")     # until 23:45
    insert_booking(user, start=days[2].replace(hour=0), purpose="On day 2")
    insert_booking(user, start=days[3].replace(hour=12), purpose="On day 3")
    insert_booking(user, start=days[4].replace(hour=23, minute=30), purpose="On day 4")
    insert_booking(user, start=days[5].replace(hour=0), purpose="On day 5")

    def found(first, last):
        page = librarian.client.get("/admin/", query_string={
            "view": "list", "room": room.id, "from": first and f"{first:%Y-%m-%d}", "to": last and f"{last:%Y-%m-%d}"}).text
        return "".join(re.findall(r"On day (\d)", page)), html.unescape(re.search(r"<h2[^>]*>(.*?)</h2>", page)[1])

    name = [f"{day:%d %B %Y}" for day in days]
    assert found(days[2], days[4]) == ("234", f"{name[2]} to {name[4]}: 3 bookings")
    assert found(days[4], days[2]) == found(days[2], days[4]), "the wrong way round is the same period"
    assert found(days[3], days[3]) == ("3", f"{days[3]:%A} {name[3]}: 1 booking")
    assert found(days[4], "") == ("45", f"From {name[4]}: 2 bookings")
    assert found("", days[2]) == ("21", f"Until {name[2]}: 2 bookings"), "without a first day, the newest is on top"
    assert found("", "") == found("", days[5].replace(year=9999, month=12, day=31))[:1] + ("All days: 5 bookings",)


def press(client, page, name, **changes):
    """Press a button of the filter form, after some fields of it were changed. As in a
    browser, the address has all fields of the form and the value of this one button."""
    form = re.search(r'<form id="filter".*?</form>', page, re.DOTALL)[0]
    fields = dict(re.findall(r'<input[^>]* name="(\w+)" value="([^"]*)"', form))
    fields["room"] = (re.findall(r'<option value="(\d*)" selected', form) or [""])[0]
    button = re.search(rf'<button[^>]* name="(\w+)" value="([^"]*)"[^>]*>{name}\b', page)
    fields.update(changes)
    if button:                      # "Show" has no value of its own
        fields[button[1]] = button[2]
    return client.get("/admin/", query_string=fields).text


def test_quick_periods_keep_the_other_filters(make_user, librarian, room, now, insert_booking):
    user = make_user()
    for days in (-8, -7, -1, 0, 6, 7):
        insert_booking(user, start=(now + timedelta(days=days)).replace(hour=9, minute=0, second=0, microsecond=0),
                       purpose=f"In {days} days.")
    page = librarian.client.get(f"/admin/?view=list&status=Confirmed&person={user.email}").text
    for name, found in [("Today", [0]), ("Next 7 days", [0, 6]), ("Last 7 days", [-7, -1]),
                        ("All days", [7, 6, 0, -1, -7, -8])]:
        page = press(librarian.client, page, name, room=room.id)
        assert re.findall(r"In (-?\d+) days\.", page) == [str(number) for number in found], name
        assert re.findall(r'chip" name="period" value="([^"]*)" aria-current="true"', page) == [name]
        assert f'value="{user.email}"' in page and f'value="{room.id}" selected' in page
        assert re.findall(r'aria-current="true">([^<]*) <span>', page) == ["Confirmed"]


def test_every_status_is_a_tab_with_its_number(make_user, librarian, room, now, insert_booking):
    """The numbers follow the other filters, and are the same whichever tab is open."""
    user, start = make_user(), now.replace(hour=9, minute=0, second=0, microsecond=0)
    for days, status in enumerate(["Confirmed", "Completed", "Completed", "NoShow"]):
        insert_booking(user, start=start + timedelta(days=days), status=status)
    page = librarian.client.get(f"/admin/?from={start:%Y-%m-%d}&to=").text
    numbers = {"All": "4", "Confirmed": "1", "Checked in": "0", "Completed": "2", "Cancelled": "0", "No-show": "1"}
    for name, shown in numbers.items():
        # The room is chosen in the form, but "Show" was not pressed: the tab must send it
        page = press(librarian.client, page, name, room=room.id)
        assert dict(re.findall(r">([A-Z][\w -]+) <span>([\d,]+)</span></button>", page)) == numbers
        assert re.findall(r'aria-current="true">([^<]*) <span>', page) == [name]
        assert page.count("/admin/bookings/") == int(shown)
        page = press(librarian.client, page, "Show")
        assert re.findall(r'aria-current="true">([^<]*) <span>', page) == [name], "Show keeps the tab"
    page = librarian.client.get(f"/admin/?room={room.id}&from={start:%Y-%m-%d}&to=&status=Nonsense").text
    assert page.count("/admin/bookings/") == 4 and re.findall(r'aria-current="true">([^<]*) <span>', page) == ["All"]


def test_booking_list_has_a_heading_for_every_day(make_user, librarian, room, now, insert_booking):
    user, day = make_user(), now.replace(minute=0, second=0, microsecond=0)
    names = [f"Today, {now:%A %d %B %Y}", f"{now + timedelta(days=1):%A %d %B %Y}", f"{now + timedelta(days=3):%A %d %B %Y}"]
    for days, hour in [(0, 9), (0, 11), (1, 9), (3, 8), (3, 10)]:
        insert_booking(user, start=day.replace(hour=hour) + timedelta(days=days), purpose=f"At {hour}.")
    page = librarian.client.get(f"/admin/?room={room.id}&to=").text
    assert re.findall(r'<h3 class="day-name">(.*?)</h3>|At (\d+)\.', page) == \
        [(names[0], ""), ("", "9"), ("", "11"), (names[1], ""), ("", "9"), (names[2], ""), ("", "8"), ("", "10")]
    assert "day-name" not in librarian.client.get(f"/admin/?room={room.id}").text      # one day: the page has its name
    # All days: the newest day is on top, but each day goes from the morning to the evening
    page = librarian.client.get(f"/admin/?room={room.id}&from=&to=").text
    assert re.findall(r"At (\d+)\.", page) == ["8", "10", "9", "9", "11"]


def test_bookings_as_a_map(make_user, librarian, room, now, insert_booking):
    """Today is a map: one row for each room, and every booking is a link with its details."""
    user, start = make_user(), now.replace(hour=9, minute=0, second=0, microsecond=0)
    cancelled = insert_booking(user, start=start, status="Cancelled")
    kept = insert_booking(user, start=start)                               # at the same time: a second lane
    after = insert_booking(user, start=start + timedelta(minutes=15))      # the first lane is free again
    insert_booking(user, start=start + timedelta(days=1))

    def blocks(page):
        return {int(number): (tip.split("\n"), top, height) for number, tip, top, height in re.findall(
            r'<a href="/admin/bookings/(\d+)"[^>]* data-tip="([^"]*)">.*?y="([\d.]+)%" height="([\d.]+)%"', page, re.S)}

    page = librarian.client.get("/admin/").text
    assert page.count('class="day-grid booking-map"') == 1 and f">{room.name}</a>" in page and ">A102</a>" in page
    found = blocks(page)
    lines = [f"Booking {kept}", user.name, "Confirmed"]
    assert found[kept] == (["09:00 to 09:15"] + lines, "50.0", "50.0")
    assert found[cancelled][1:] == ("0.0", "50.0") and found[after][1:] == ("0.0", "50.0")

    page = librarian.client.get(f"/admin/?room={room.id}&status=Confirmed&to={now + timedelta(days=6):%Y-%m-%d}").text
    assert page.count('class="day-grid booking-map"') == 2 and ">A102</a>" not in page
    assert len(blocks(page)) == 3 and blocks(page)[kept][1:] == ("0.0", "100.0")


def test_map_and_list(make_user, librarian, room, now, insert_booking):
    """The chosen view stays when something else is pressed. A long period is always a list."""
    insert_booking(make_user(), start=now.replace(hour=9, minute=0, second=0, microsecond=0))
    client, is_map = librarian.client, lambda page: "booking-map" in page
    page = client.get(f"/admin/?room={room.id}").text
    assert is_map(page)
    page = press(client, page, "All days")
    assert not is_map(page) and re.search(r'value="map"\s+disabled', page)
    page = press(client, page, "Today")
    assert is_map(page), "back to the map"
    page = client.get("/admin/", query_string={"room": room.id, "show": "list"}).text
    assert not is_map(page) and not is_map(press(client, page, "Confirmed"))
    for days, map_fits in ((6, True), (7, False)):
        assert is_map(client.get(f"/admin/?room={room.id}&to={now + timedelta(days=days):%Y-%m-%d}").text) == map_fits


def test_booking_filters(make_user, librarian, room, insert_booking):
    user = make_user()
    booking_id = insert_booking(user)
    link = f"/admin/bookings/{booking_id}"
    for filters, found in [("", True), ("&status=Confirmed", True), ("&status=Cancelled", False),
                           (f"&person={user.email}", True), (f"&person={user.email[:17].upper()}", True),
                           ("&person=somebody.else", False), (f"&room={room.id}", True), ("&room=1", False)]:
        page = librarian.client.get(f"/admin/?from=&to=&person={user.email}{filters}" if "person" not in filters
                                    else f"/admin/?from=&to={filters}").text
        assert (link in page) == found, filters


def test_empty_booking_list_offers_all_days(make_user, librarian, room, insert_booking):
    insert_booking(make_user(), purpose="From tomorrow")
    page = librarian.client.get(f"/admin/?room={room.id}").text
    assert "No bookings match these filters on this day." in page
    link = re.search(r'href="([^"]*)"[^>]*>Look at all days', page)[1]
    assert "From tomorrow" in librarian.client.get(html.unescape(link)).text
    page = librarian.client.get(f"/admin/?room={room.id}&to=").text     # from today on
    assert "From tomorrow" in page
    page = librarian.client.get(f"/admin/?room={room.id}&from=2020-01-01&to=2020-01-31").text
    assert "No bookings match these filters in this period." in page and "Look at all days" in page
    page = librarian.client.get(f"/admin/?room={room.id}&from=&to=&person=nobody").text
    assert "No bookings match these filters." in page and "Look at all days" not in page


def test_booking_list_has_pages_that_keep_the_filters(make_user, librarian, room, now, insert_booking):
    user = make_user()
    for number in range(30):
        insert_booking(user, start=now.replace(minute=0, second=0, microsecond=0) + timedelta(days=100 + number))
    first_reply = librarian.client.get(f"/admin/?from=&to=&room={room.id}")
    first = first_reply.text
    assert first.count("/admin/bookings/") == 25 and "30 bookings" in first and "Page 1 of 2" in first
    link = html.unescape(re.search(r'href="(/admin/\?page=2[^"]*)">Next<', first).group(1))
    second = librarian.client.get(link).text
    assert second.count("/admin/bookings/") == 5 and "Page 2 of 2" in second and ">Next<" not in second
    # A page that no longer exists, because the list became shorter: start again
    # (Compare what the visitor sees: the hidden token of the forms changes every second.)
    assert text_of(librarian.client.get(link.replace("page=2", "page=9"))) == text_of(first_reply)


@pytest.mark.parametrize("text", ODD_TEXTS)
def test_odd_filters_are_harmless(librarian, text):
    for address, names in [("/admin/", ("from", "to", "room", "status", "person", "page")),
                           ("/admin/rooms", ("name", "status", "sort", "page")),
                           ("/admin/users", ("person", "role", "status", "page"))]:
        for name in names:
            reply = librarian.client.get(address, query_string={name: text})
            assert reply.status_code == 200 and "<script>alert" not in reply.text, (address, name)


def test_far_away_dates_and_unknown_ids(librarian):
    for days in ("from=9999-12-31", "to=9999-12-31", "from=0001-01-01&to=0001-01-01"):
        assert librarian.client.get(f"/admin/?{days}").status_code == 200, days
    for page in ("bookings", "rooms", "users"):
        for number in (0, 999_999_999, int("9" * 30)):
            assert librarian.client.get(f"/admin/{page}/{number}").status_code == 404, (page, number)


def test_pages_about_one_thing_link_back_to_their_list(make_user, librarian, room, now, insert_booking):
    user, day = make_user(), f"{now + timedelta(days=1):%Y-%m-%d}"
    for page, its_list in [(f"/admin/bookings/{insert_booking(user)}", f"/admin/?from={day}&to={day}"),
                           (f"/admin/users/{user.id}", "/admin/users"), (f"/admin/rooms/{room.id}", "/admin/rooms"),
                           ("/admin/rooms/new", "/admin/rooms"), ("/admin/rooms/qr", "/admin/rooms"),
                           ("/admin/amenities", "/admin/rooms")]:
        assert f'class="list-link" href="{its_list}"' in html.unescape(librarian.client.get(page).text), page


def test_booking_page_shows_everything(make_user, librarian, room, admin_sql, insert_booking):
    creator, member = make_user(), make_user()
    booking_id = insert_booking(creator, member, purpose="<b>Thesis</b>")
    page = librarian.client.get(f"/admin/bookings/{booking_id}")
    text = text_of(page)
    assert "<b>Thesis" not in page.text and "<b>Thesis</b>" in html.unescape(page.text)
    for part in (room.name, creator.email, member.email, "Confirmed", "by the system", "Edit", "Cancel"):
        assert part in text, part

    admin_sql("UPDATE Booking SET status = 'CheckedIn' WHERE booking_id = %s", (booking_id,))
    admin_sql("INSERT INTO CheckIn (booking_id, checked_in_by) VALUES (%s, %s)", (booking_id, member.id))
    text = text_of(librarian.client.get(f"/admin/bookings/{booking_id}"))
    assert f"Name of {member.email[:17]} checked in at" in text and "Checked in" in text
    assert "Edit" not in text and "checked out" not in text


def test_booking_page_marks_the_booking_in_the_week_of_its_room(make_user, librarian, room, admin_sql, insert_booking):
    this, other = insert_booking(make_user()), insert_booking(make_user())
    # Two weeks ago on a Wednesday, so both are in the same week and are over
    for booking_id, start, end, status in ((this, 10, 12, "Cancelled"), (other, 13, 14, "Completed")):
        admin_sql("UPDATE Booking SET status = %s, "
                  "start_time = CURDATE() - INTERVAL WEEKDAY(CURDATE()) + 12 DAY + INTERVAL %s HOUR, "
                  "end_time = CURDATE() - INTERVAL WEEKDAY(CURDATE()) + 12 DAY + INTERVAL %s HOUR "
                  "WHERE booking_id = %s", (status, start, end, booking_id))
    page = librarian.client.get(f"/admin/bookings/{this}").text
    assert page.count('class="day-bar week-bar"') == 7
    assert re.findall(r'<rect class="(chosen|busy)".*?<title>(.*?)</title>', page) == [
        ("busy", "Booked 13:00 to 14:00"), ("chosen", "This booking, 10:00 to 12:00")]
    # A cancelled booking of somebody else is not shown: the time is free again
    page = librarian.client.get(f"/admin/bookings/{other}").text
    assert re.findall(r'<rect class="(chosen|busy)"', page) == ["chosen"]


def test_librarian_edits_a_booking(make_user, librarian, room, now, admin_sql, insert_booking):
    creator, member, other = make_user(), make_user(), make_user()
    booking_id = insert_booking(creator, member)
    address = f"/admin/bookings/{booking_id}/edit"
    page = librarian.client.get(address).text
    assert creator.email in page and f"{member.email}</textarea>" in page and "/admin/bookings/" in page

    form = {"room_id": room.id, "date": f"{now + timedelta(days=1):%Y-%m-%d}", "start": "11:00",
            "end": "12:00", "purpose": "Moved by the library", "members": other.email}
    assert post(librarian.client, address, form).location == f"/admin/bookings/{booking_id}"
    row = admin_sql("SELECT * FROM Booking WHERE booking_id = %s", (booking_id,))[0]
    assert (row["user_id"], row["start_time"].hour, row["purpose"]) == (creator.id, 11, "Moved by the library")
    text = text_of(librarian.client.get(address))
    assert f"The booking is changed: {room.name}, " in text
    assert f"Please tell {creator.name}: {creator.email}." in text and "Librarians can see this" not in text

    # The rules also apply to librarians
    reply = post(librarian.client, address, {**form, "end": "15:00"})
    assert "longer than allowed" in reply.text and "Moved by the library" in reply.text


def test_librarian_cancels_a_booking(make_user, librarian, admin_sql, insert_booking):
    creator = make_user()
    booking_id = insert_booking(creator)
    address = f"/admin/bookings/{booking_id}/cancel"
    text = text_of(librarian.client.get(address))
    assert f"{creator.name} gets no penalty" in text and f"please tell {creator.name}: {creator.email}" in text
    assert post(librarian.client, address).location == f"/admin/bookings/{booking_id}"
    text = text_of(librarian.client.get(f"/admin/bookings/{booking_id}"))
    assert "The booking is cancelled: " in text and "got a penalty" not in text
    assert f"Please tell {creator.name}: {creator.email}." in text
    last = admin_sql("SELECT * FROM Booking_Log WHERE booking_id = %s ORDER BY log_id DESC LIMIT 1", (booking_id,))[0]
    assert (last["new_status"], last["changed_by"]) == ("Cancelled", librarian.id)
    assert "Only upcoming bookings can be changed" in \
        librarian.client.get(post(librarian.client, address).location).text


def test_librarian_changes_the_status(make_user, librarian, now, admin_sql, insert_booking):
    """The form offers only what is possible now. Students cannot use it."""
    start = (now - timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    student = make_user()
    booking_id = insert_booking(student, start=start, status="NoShow")
    admin_sql("INSERT INTO Penalty (booking_id, reason) VALUES (%s, 'NoShow')", (booking_id,))
    address = f"/admin/bookings/{booking_id}"
    page = librarian.client.get(address).text
    assert re.findall(r'<option value="(\w+)">', page) == ["Completed", "Cancelled"]
    assert post(student.client, f"{address}/status", {"status": "Completed"}).status_code == 403
    post(librarian.client, f"{address}/status", {"status": "Completed"})
    reply = librarian.client.get(address)
    assert "The status is now Completed." in text_of(reply) and "got a penalty" not in text_of(reply)
    assert librarian.name in text_of(reply).split("What happened ")[1]
    for wrong in ("Confirmed", "Nonsense"):
        post(librarian.client, f"{address}/status", {"status": wrong})
        reply = librarian.client.get(address)
        assert "This booking cannot get this status now" in text_of(reply)
    # An upcoming booking has "Cancel" instead
    assert "Change the status" not in librarian.client.get(f"/admin/bookings/{insert_booking(student)}").text


def test_late_cancel_warns_that_the_creator_gets_the_penalty(make_user, librarian, now, admin_sql, insert_booking):
    creator = make_user()
    soon = now.replace(second=0, microsecond=0) + timedelta(minutes=15 - now.minute % 15)
    booking_id = insert_booking(creator, start=soon)
    address = f"/admin/bookings/{booking_id}/cancel"
    assert f"Name of {creator.email[:17]} gets a penalty" in text_of(librarian.client.get(address))
    post(librarian.client, address)
    assert admin_sql("SELECT reason FROM Penalty WHERE booking_id = %s", (booking_id,))[0]["reason"] == "LateCancel"
    assert "got a penalty" in text_of(librarian.client.get(f"/admin/bookings/{booking_id}"))
    assert "Late cancellation" in text_of(librarian.client.get(f"/admin/users/{creator.id}"))


# ---------- Rooms ----------

@pytest.fixture
def room_form(admin_sql):
    """A form for a new room. The rooms it makes are removed after the test."""
    prefix = f"Lab {uuid.uuid4().hex[:8]}"
    yield {"room_name": prefix, "floor": "3", "capacity": "6", "status": "Active"}
    admin_sql("DELETE FROM Room WHERE room_name LIKE CONCAT(%s, '%')", (prefix,))


def rooms_named(admin_sql, name):
    return admin_sql("SELECT r.*, (SELECT GROUP_CONCAT(amenity_id ORDER BY amenity_id) FROM Room_Amenity ra "
                     "WHERE ra.room_id = r.room_id) AS amenities FROM Room r WHERE room_name = %s", (name,))


def test_add_and_edit_a_room(librarian, admin_sql, room_form):
    name = room_form["room_name"]
    amenities = [str(row["amenity_id"]) for row in
                 admin_sql("SELECT amenity_id FROM Amenity ORDER BY amenity_id LIMIT 3")]
    post(librarian.client, "/admin/rooms/new", {**room_form, "amenity": amenities[:2]})
    new = rooms_named(admin_sql, name)[0]
    assert (new["floor"], new["capacity"], new["status"]) == (3, 6, "Active")
    assert new["amenities"] == ",".join(amenities[:2])
    assert len(new["checkin_code"]) == 6 and set(new["checkin_code"]) <= set(CODE_LETTERS)

    address = f"/admin/rooms/{new['room_id']}"
    page = librarian.client.get(address).text
    assert f'value="{name}"' in page and page.count("checked>") == 2
    post(librarian.client, address, {**room_form, "room_name": f"{name} B", "capacity": "8",
                                     "status": "Inactive", "amenity": amenities[2:]})
    changed = rooms_named(admin_sql, f"{name} B")[0]
    assert (changed["room_id"], changed["capacity"], changed["status"]) == (new["room_id"], 8, "Inactive")
    assert changed["amenities"] == amenities[2] and changed["checkin_code"] == new["checkin_code"]


@pytest.mark.parametrize("change, message", [
    ({"room_name": "  "}, "Please fill in"),
    ({"floor": ""}, "Please fill in"),
    ({"capacity": "many"}, "Please fill in"),
    ({"status": "Broken"}, "Please fill in"),
    ({"capacity": "1"}, "at least 2 people"),
    ({"capacity": "500"}, "too large or too small"),
    ({"capacity": "9" * 30}, "too large or too small"),
    ({"room_name": "x" * 51}, "too long"),
])
def test_wrong_room_forms_are_refused(librarian, admin_sql, room_form, change, message):
    before = admin_sql("SELECT COUNT(*) AS n FROM Room")
    reply = post(librarian.client, "/admin/rooms/new", {**room_form, **change})
    assert reply.status_code == 200 and message in reply.text
    assert admin_sql("SELECT COUNT(*) AS n FROM Room") == before


def test_refused_room_change_saves_nothing(librarian, room, admin_sql):
    """The new name is taken, so the other changes in the form are not saved either."""
    amenity = admin_sql("SELECT MIN(amenity_id) AS id FROM Amenity")[0]["id"]
    admin_sql("INSERT INTO Room_Amenity VALUES (%s, %s)", (room.id, amenity))
    before = rooms_named(admin_sql, room.name)
    taken = admin_sql("SELECT room_name FROM Room WHERE room_id <> %s LIMIT 1", (room.id,))[0]["room_name"]
    reply = post(librarian.client, f"/admin/rooms/{room.id}",
                 {"room_name": taken, "floor": "1", "capacity": "9", "status": "Active"})
    assert "already a room with this name" in reply.text and f'value="{taken}"' in reply.text
    assert rooms_named(admin_sql, room.name) == before


def test_transaction_saves_everything_or_nothing(app, librarian, room, admin_sql):
    """The second statement is refused, so the first one is undone."""
    before = rooms_named(admin_sql, room.name)
    with app.test_request_context():
        g.user = {"role": "Librarian", "user_id": librarian.id}
        with pytest.raises(mysql.connector.Error, match="chk_room_capacity"), transaction() as execute:
            execute("UPDATE Room SET floor = 1 WHERE room_id = %s", (room.id,))
            execute("UPDATE Room SET capacity = 1 WHERE room_id = %s", (room.id,))
    assert rooms_named(admin_sql, room.name) == before


def test_room_with_bookings_cannot_be_deleted(make_user, librarian, room, admin_sql, insert_booking):
    insert_booking(make_user())
    text = text_of(librarian.client.get(f"/admin/rooms/{room.id}"))
    assert "This room has 1 upcoming booking." in text and "cannot be deleted" in text
    post(librarian.client, f"/admin/rooms/{room.id}/delete")
    assert "Make it inactive instead" in librarian.client.get("/admin/rooms").text
    assert rooms_named(admin_sql, room.name)


def test_unused_room_can_be_deleted(librarian, admin_sql, room_form):
    post(librarian.client, "/admin/rooms/new", room_form)
    room_id = rooms_named(admin_sql, room_form["room_name"])[0]["room_id"]
    assert "Nobody has booked this room" in librarian.client.get(f"/admin/rooms/{room_id}").text
    post(librarian.client, f"/admin/rooms/{room_id}/delete")
    assert rooms_named(admin_sql, room_form["room_name"]) == []


def test_room_list_sorts_and_filters(librarian, room, admin_sql):
    def names(**filters):
        page = librarian.client.get("/admin/rooms", query_string=filters).text
        return re.findall(r'<div class="main"><strong>([^<]+)</strong>', page)

    for sort in ("room_name", "floor", "capacity"):
        expected = admin_sql(f"SELECT room_name FROM Room WHERE status = 'Active' ORDER BY {sort}, room_name LIMIT 25")
        assert names(sort=sort, status="Active") == [row["room_name"] for row in expected]
    most = admin_sql("SELECT r.room_name FROM Room r LEFT JOIN Booking b ON b.room_id = r.room_id "
                     "AND b.status = 'Confirmed' AND b.start_time > NOW() WHERE r.status = 'Active' "
                     "GROUP BY r.room_id ORDER BY COUNT(b.booking_id) DESC, r.room_name LIMIT 25")
    assert names(sort="upcoming DESC", status="Active") == [row["room_name"] for row in most]
    assert names(name=room.name.upper()) == [room.name]
    assert names(name=room.name, status="Inactive") == []


def test_links_from_a_room_to_its_upcoming_bookings(make_user, librarian, room, now, insert_booking):
    """In the list of the rooms and on the page of the room. The next booking is on top."""
    user = make_user()
    insert_booking(user, purpose="From tomorrow", status="Cancelled")
    for days in (3, 1, 2):
        insert_booking(user, start=now.replace(minute=0, second=0, microsecond=0) + timedelta(days=days),
                       purpose=f"Number {days}.")
    for address, text in [(f"/admin/rooms?name={room.name}", "3 upcoming"), (f"/admin/rooms/{room.id}", "See the bookings")]:
        page = librarian.client.get(address).text
        link = html.unescape(re.search(rf'href="(/admin/[^"]*)"[^>]*>{text}</a>', page)[1])
        page = librarian.client.get(link).text
        assert re.findall(r"Number (\d)\.", page) == ["1", "2", "3"] and "From tomorrow" not in page


def test_qr_code_opens_the_checkin_page(make_user, librarian, room):
    link = f"http://localhost/checkin/{room.code}"
    page = librarian.client.get(f"/admin/rooms/{room.id}/qr").text
    assert segno.make(link).svg_data_uri(scale=8) in html.unescape(page)
    assert room.code in page and "only\n    works on this computer" in page
    assert f'value="{room.code}"' in make_user().client.get(link).text
    address = "http://192.168.1.20:5001"
    with librarian.client.session_transaction(base_url=address) as session:
        session["user_id"], session["login_at"] = librarian.id, time.time()
    page = librarian.client.get("/admin/rooms/qr", base_url=address).text
    assert room.code in page and "works on this computer" not in page


# ---------- Amenities ----------

def test_amenities(librarian, room, admin_sql):
    name = f"Lamp {uuid.uuid4().hex[:8]}"

    def find(text):
        return admin_sql("SELECT amenity_id FROM Amenity WHERE amenity_name = %s", (text,))

    post(librarian.client, "/admin/amenities", {"amenity_name": f" {name} "})
    amenity_id = find(name)[0]["amenity_id"]
    admin_sql("INSERT INTO Room_Amenity VALUES (%s, %s)", (room.id, amenity_id))
    assert f"Delete {name}? It is removed from 1 room." in librarian.client.get("/admin/amenities").text

    for form, message in [({"amenity_name": name}, "already an amenity"), ({"amenity_name": " "}, "enter a name"),
                          ({"amenity_name": "x" * 51}, "too long")]:
        post(librarian.client, "/admin/amenities", form)
        assert message in librarian.client.get("/admin/amenities").text

    post(librarian.client, f"/admin/amenities/{amenity_id}", {"amenity_name": f"{name} 2"})
    assert find(f"{name} 2")[0]["amenity_id"] == amenity_id
    post(librarian.client, f"/admin/amenities/{amenity_id}/delete")
    assert find(f"{name} 2") == []
    assert admin_sql("SELECT * FROM Room_Amenity WHERE room_id = %s", (room.id,)) == []


# ---------- Users and bans ----------

def test_user_filters(make_user, librarian, ban):
    staff, banned, was_banned = make_user("Staff"), make_user(), make_user()
    ban(banned)
    ban(was_banned, days=-1)
    for user, filters, found in [(staff, "", True), (staff, "&role=Staff", True), (staff, "&role=Student", False),
                                 (staff, "&status=Active", True), (staff, "&status=Inactive", False),
                                 (staff, "&status=Banned", False), (banned, "&status=Banned", True),
                                 (was_banned, "&status=Banned", False)]:
        page = librarian.client.get(f"/admin/users?person={user.email}{filters}").text
        assert (f"/admin/users/{user.id}" in page) == found, filters
        assert ("Banned until" in page) == (user is banned)


def test_user_list_never_says_banned_and_active(make_user, librarian, ban, admin_sql):
    user, banned = make_user(), make_user()
    ban(banned)

    def statuses(person):
        text = text_of(librarian.client.get(f"/admin/users?person={person.email}")).split("1 user ")[1]
        return [status for status in ("Banned until", "Active", "Inactive") if status in text]

    assert statuses(user) == ["Active"] and statuses(banned) == ["Banned until"]
    admin_sql("UPDATE `User` SET status = 'Inactive' WHERE user_id IN (%s, %s)", (user.id, banned.id))
    assert statuses(user) == ["Inactive"] and statuses(banned) == ["Banned until", "Inactive"]


def test_role_and_status_apply_at_once(make_user, librarian):
    user = make_user()
    address = f"/admin/users/{user.id}"
    post(librarian.client, address, {"role": "Librarian", "status": "Active"})
    assert user.client.get("/admin/").status_code == 200
    post(librarian.client, address, {"role": "Staff", "status": "Active"})
    assert user.client.get("/admin/").status_code == 403
    post(librarian.client, address, {"role": "Staff", "status": "Inactive"})
    assert user.client.get("/").location.startswith("/login")
    assert post(librarian.client, address, {"role": "Boss", "status": "Active"}).status_code == 400


def test_librarian_cannot_change_own_account(librarian, admin_sql):
    address = f"/admin/users/{librarian.id}"
    assert "Only another librarian" in librarian.client.get(address).text
    post(librarian.client, address, {"role": "Student", "status": "Inactive"})
    assert "You cannot change your own account" in librarian.client.get(address).text
    assert admin_sql("SELECT role, status FROM `User` WHERE user_id = %s", (librarian.id,)) == \
        [{"role": "Librarian", "status": "Active"}]


def test_lift_a_ban(make_user, librarian, room, now, ban, admin_sql):
    user, friend = make_user(), make_user()
    ban(user)
    form = {"room_id": room.id, "date": f"{now + timedelta(days=1):%Y-%m-%d}", "start": "10:00",
            "end": "11:00", "purpose": "Study", "members": friend.email}
    assert "banned from booking" in post(user.client, "/bookings/new", form).text
    address = f"/admin/users/{user.id}"
    assert "Lift the ban" in librarian.client.get(address).text
    post(librarian.client, f"{address}/lift-ban")
    page = librarian.client.get(address).text
    assert "The ban is lifted" in page and "Lift the ban" not in page and "Banned from" in page
    assert post(user.client, "/bookings/new", form).status_code == 302
    post(librarian.client, f"{address}/lift-ban")
    assert "This user is not banned now" in librarian.client.get(address).text


def test_database_refuses_a_ban_lifted_by_a_student(make_user, ban, admin_sql):
    user = make_user()
    ban(user)
    with pytest.raises(mysql.connector.Error, match="Only a librarian can lift a ban"):
        admin_sql("CALL sp_lift_ban(%s, %s)", (user.id, user.id))
    assert len(admin_sql("SELECT * FROM Ban WHERE user_id = %s AND end_date > NOW()", (user.id,))) == 1


def test_librarian_gives_a_new_password(app, librarian, admin_sql):
    email = new_email()
    post(app.test_client(), "/register", {"full_name": "Has forgotten it", "email": email,
                                          "password": PASSWORD, "password_again": PASSWORD})
    user_id = admin_sql("SELECT user_id FROM `User` WHERE email = %s", (email,))[0]["user_id"]
    url = f"/admin/users/{user_id}"
    assert post(librarian.client, f"{url}/password").location == url
    password = re.search(r"The new password of Has forgotten it is (\w{10})\.", librarian.client.get(url).text).group(1)
    assert password not in librarian.client.get(url).text, "only once"
    assert "Wrong email or password." in log_in(app.test_client(), email).text
    assert log_in(app.test_client(), email, password).location == "/"
    # The log says who did it, but not the password
    log = admin_sql("SELECT changed_by, old_value, new_value FROM Admin_Log WHERE user_id = %s", (user_id,))
    assert log == [{"changed_by": librarian.id, "old_value": "Old password", "new_value": "New password"}]


def test_new_passwords_only_by_librarians_and_not_for_themselves(librarian, make_user, admin_sql):
    student, other = make_user(), make_user()
    read = "SELECT password_iv FROM `User` WHERE user_id = %s"
    for client, user, code in ((student.client, other, 403), (librarian.client, librarian, 302)):
        before = admin_sql(read, (user.id,))
        assert post(client, f"/admin/users/{user.id}/password").status_code == code
        assert admin_sql(read, (user.id,)) == before
    assert post(librarian.client, "/admin/users/999999999/password").status_code == 404
    # The procedure itself refuses too
    with pytest.raises(mysql.connector.Error, match="Only a librarian can give somebody else a new password"):
        admin_sql("CALL sp_set_password(%s, %s, 'x', 'x')", (student.id, other.id))


# ---------- Settings ----------

def test_new_setting_applies_to_the_next_booking(make_user, librarian, room, now, all_settings, admin_sql):
    user, friend = make_user(), make_user()
    form = {"room_id": room.id, "date": f"{now + timedelta(days=1):%Y-%m-%d}", "start": "10:00",
            "end": "10:30", "purpose": "Study", "members": friend.email}
    reply = post(librarian.client, "/admin/settings", {**all_settings, "max_bookings_per_day": "1"})
    assert reply.location == "/admin/settings"
    assert post(user.client, "/bookings/new", form).status_code == 302
    second = {**form, "start": "12:00", "end": "12:30"}
    assert "daily booking limit" in post(user.client, "/bookings/new", second).text
    post(librarian.client, "/admin/settings", {**all_settings, "max_bookings_per_day": "2"})
    assert post(user.client, "/bookings/new", second).status_code == 302


@pytest.mark.parametrize("key, value, message", [
    ("max_duration_minutes", "0", "from 15 to 780"), ("max_duration_minutes", "100", "in steps of 15"),
    ("max_duration_minutes", "795", "from 15 to 780"), ("max_advance_days", "seven", "from 0 to 60"),
    ("max_advance_days", "-1", "from 0 to 60"), ("min_group_size", "", "from 1 to 10"),
    ("max_bookings_per_day", "2.5", "from 1 to 20"), ("max_bookings_per_day", "٣", "from 1 to 20"),
    ("max_bookings_per_week", "1", "lower than the daily"), ("noshow_grace_minutes", "0", "from 1 to 60"),
    ("ban_days", "9999999999", "from 1 to 365"), ("open_time", "8am", "15-minute mark"),
    ("open_time", "08:10", "15-minute mark"), ("open_time", "21:00", "open before it closes"),
    ("close_time", "24:00", "15-minute mark"), ("weekend_open_time", "09:05", "15-minute mark"),
    ("weekend_close_time", "", "15-minute mark"),
    ("weekend_open_time", "21:00", "On Saturday and Sunday too, the library must open before it closes"),
])
def test_wrong_settings_are_refused(librarian, all_settings, admin_sql, key, value, message):
    """One wrong value means that nothing is saved, not even the good changes."""
    good_change = {"late_cancel_minutes": "45"}
    reply = post(librarian.client, "/admin/settings", {**all_settings, **good_change, key: value})
    assert reply.status_code == 200 and message in html.unescape(reply.text)
    assert 'value="45"' in reply.text      # the form keeps what was typed
    rows = admin_sql("SELECT setting_key, setting_value FROM System_Setting")
    assert {row["setting_key"]: row["setting_value"] for row in rows} == all_settings


def test_weekend_hours_can_be_changed(librarian, make_user, all_settings):
    reply = post(librarian.client, "/admin/settings",
                 {**all_settings, "weekend_open_time": "10:15", "weekend_close_time": "16:30"})
    assert reply.location == "/admin/settings"
    assert "Open 08:00 to 21:00, on weekends 10:15 to 16:30." in text_of(make_user().client.get("/search"))
    post(librarian.client, "/admin/settings", all_settings)         # the same hours every day
    assert "Open 08:00 to 21:00." in text_of(make_user().client.get("/search"))


def test_settings_page_has_a_field_for_every_setting(librarian, all_settings):
    page = librarian.client.get("/admin/settings").text
    for key, value in all_settings.items():
        assert re.search(rf'id="{key}" name="{key}" value="{value}"', page), key
    assert len(all_settings) == 15


# ---------- Who changed what ----------

@pytest.fixture
def admin_log(admin_sql):
    """The new rows in Admin_Log: (who, which user, which setting, old value, new value)."""
    last = admin_sql("SELECT COALESCE(MAX(log_id), 0) AS id FROM Admin_Log")[0]["id"]

    def read():
        rows = admin_sql("SELECT changed_by, user_id, setting_key, old_value, new_value FROM Admin_Log "
                         "WHERE log_id > %s ORDER BY log_id", (last,))
        return [tuple(row.values()) for row in rows]
    return read


def test_log_of_a_user(make_user, librarian, admin_sql, admin_log):
    user = make_user()
    address = f"/admin/users/{user.id}"
    assert "Nobody has changed the role" in librarian.client.get(address).text
    post(librarian.client, address, {"role": "Staff", "status": "Active"})
    rows = [(librarian.id, user.id, None, "Student", "Staff")]
    assert admin_log() == rows

    post(librarian.client, address, {"role": "Staff", "status": "Active"})      # nothing new
    post(librarian.client, address, {"role": "Boss", "status": "Inactive"})     # refused
    # The own account: refused too
    post(librarian.client, f"/admin/users/{librarian.id}", {"role": "Staff", "status": "Active"})
    assert admin_log() == rows

    post(librarian.client, address, {"role": "Librarian", "status": "Inactive"})
    rows += [(librarian.id, user.id, None, "Staff", "Librarian"), (librarian.id, user.id, None, "Active", "Inactive")]
    # A new password. The hash itself must not be in the log.
    admin_sql("SET @actor = %s", (librarian.id,))
    admin_sql("UPDATE `User` SET password_hash = 'secret' WHERE user_id = %s", (user.id,))
    admin_sql("SET @actor = NULL")
    # A change without the app: nobody is known
    admin_sql("UPDATE `User` SET status = 'Active' WHERE user_id = %s", (user.id,))
    rows += [(librarian.id, user.id, None, "Old password", "New password"), (None, user.id, None, "Inactive", "Active")]
    assert admin_log() == rows

    page = text_of(librarian.client.get(address))
    assert re.findall(r"(\w+(?: password)?) instead of (\w+(?: password)?) \d+ \w+ \d+, [\d:]+, (\w+)", page) == \
        [("Active", "Inactive", "directly"), ("New password", "Old password", "Name"), ("Inactive", "Active", "Name"),
         ("Librarian", "Staff", "Name"), ("Staff", "Student", "Name")]
    assert page.count(librarian.name) == 4


def test_log_of_the_settings(librarian, all_settings, admin_sql, admin_log):
    changed = {**all_settings, "ban_days": "9", "late_cancel_minutes": "45"}
    post(librarian.client, "/admin/settings", changed)
    rows = [(librarian.id, None, key, all_settings[key], changed[key]) for key in ("ban_days", "late_cancel_minutes")]
    assert sorted(admin_log(), key=str) == sorted(rows, key=str)    # and no row for the other settings
    post(librarian.client, "/admin/settings", changed)                              # nothing new
    post(librarian.client, "/admin/settings", {**changed, "ban_days": "8", "min_group_size": "0"})     # refused
    assert len(admin_log()) == 2
    page = text_of(librarian.client.get("/admin/settings"))
    assert f"Length of a ban in days: 9 instead of {all_settings['ban_days']} " in page

    # The page shows the latest 10
    for days in range(10, 21):
        admin_sql("UPDATE System_Setting SET setting_value = %s WHERE setting_key = 'ban_days'", (days,))
    page = text_of(librarian.client.get("/admin/settings"))
    assert re.findall(r"days: (\d+) instead", page) == [str(days) for days in range(20, 10, -1)]
    assert page.count("directly in the database") == 10


def test_undone_change_is_not_in_the_log(app, make_user, librarian, room, admin_log):
    with app.test_request_context():
        g.user = {"role": "Librarian", "user_id": librarian.id}
        with pytest.raises(mysql.connector.Error, match="chk_room_capacity"), transaction() as execute:
            execute("UPDATE `User` SET status = 'Inactive' WHERE user_id = %s", (make_user().id,))
            execute("UPDATE Room SET capacity = 1 WHERE room_id = %s", (room.id,))
    assert admin_log() == []


def test_a_log_row_is_about_one_user_or_one_setting(librarian, admin_sql):
    for user_id, key in ((None, None), (librarian.id, "ban_days")):
        with pytest.raises(mysql.connector.Error, match="3819.*'chk_admin_log_subject'"):
            admin_sql("INSERT INTO Admin_Log (user_id, setting_key, old_value, new_value) "
                      "VALUES (%s, %s, '1', '2')", (user_id, key))


def test_history_of_a_booking_shows_who_moved_it(make_user, librarian, room, now, insert_booking):
    creator, member = make_user(), make_user()
    booking_id = insert_booking(creator, member)        # tomorrow, 10:00 to 10:15
    day = now + timedelta(days=1)
    post(librarian.client, f"/admin/bookings/{booking_id}/edit",
         {"room_id": room.id, "date": f"{day:%Y-%m-%d}", "start": "11:00", "end": "12:30",
          "purpose": "Group project", "members": member.email})
    page = text_of(librarian.client.get(f"/admin/bookings/{booking_id}")).split("What happened ")[1]
    where = f"{room.name}, {day.day} {day:%b}"
    assert re.fullmatch(rf"Confirmed .*, by the system Changed {where} 10:00 to 10:15, "
                        rf"moved to {where} 11:00 to 12:30 .*, {librarian.name} .*", page)


def test_students_cannot_see_the_logs(make_user, insert_booking):
    """Also not about themselves. MySQL refuses it too: see database/check_security.py."""
    user = make_user()
    for address in (f"/admin/users/{user.id}", "/admin/settings", f"/admin/bookings/{insert_booking(user)}"):
        assert user.client.get(address).status_code == 403, address
