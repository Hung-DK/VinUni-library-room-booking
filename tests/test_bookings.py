"""Search, booking, editing, cancelling, check-in and check-out in the web app."""

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import mysql.connector
import pytest
from conftest import log_in, new_email, post, text_of

from app.db import connect, run

LIBRARIAN = "librarian.demo@vinuni.edu.vn"


@pytest.fixture
def tomorrow(now):
    return f"{now + timedelta(days=1):%Y-%m-%d}"


@pytest.fixture
def book(room, tomorrow):
    """Send the booking form: by default this room, tomorrow from 10:00 to 11:00."""
    def send(user, *members, url="/bookings/new", **changes):
        form = {"room_id": room.id, "date": tomorrow, "start": "10:00", "end": "11:00",
                "purpose": "Group project", "members": "\n".join(m.email for m in members)}
        return post(user.client, url, {**form, **changes})
    return send


@pytest.fixture
def soon(admin_sql, room, now):
    """Insert a booking that starts at the next 15-minute mark."""
    def insert(user, *members):
        start = now.replace(second=0, microsecond=0) + timedelta(minutes=15 - now.minute % 15)
        admin_sql("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
                  "VALUES (%s, %s, %s, %s, 'Starts soon')",
                  (user.id, room.id, start, start + timedelta(minutes=15)))
        booking_id = admin_sql("SELECT MAX(booking_id) AS id FROM Booking WHERE user_id = %s",
                               (user.id,))[0]["id"]
        for member in members:
            admin_sql("INSERT INTO Booking_Member VALUES (%s, %s)", (booking_id, member.id))
        return booking_id
    return insert


@pytest.fixture
def bookings_of(admin_sql):
    def read(user):
        return admin_sql("SELECT * FROM Booking WHERE user_id = %s ORDER BY booking_id", (user.id,))
    return read


def search_url(date, start="10:00", end="11:00", people=2, more=""):
    return f"/search?date={date}&start={start}&end={end}&people={people}{more}"


# ---------- Search ----------

def test_search_to_booking_in_three_steps(make_user, room, tomorrow, book, bookings_of):
    user, friend = make_user(), make_user()
    results = user.client.get(search_url(tomorrow)).text                                  # 1
    link = f"/bookings/new?room_id={room.id}&date={tomorrow}&start=10:00&end=11:00"
    assert room.name in results and link.replace("&", "&amp;") in results
    form = user.client.get(link).text                                                     # 2
    assert f'value="{room.id}" selected' in form and "<option selected>10:00" in form
    reply = book(user, friend)                                                            # 3
    booking, = bookings_of(user)
    assert reply.location == f"/bookings/{booking['booking_id']}"

    page = user.client.get(reply.location).text
    day = datetime.strptime(tomorrow, "%Y-%m-%d")
    assert "Your room is booked" in page and f"{room.name}, {day:%A %d %B}, 10:00 to 11:00" in page
    assert "Group project" in user.client.get("/bookings").text


def test_page_after_booking_says_what_happens_next(make_user, room, tomorrow, book, soon, setting):
    setting("checkin_open_minutes", "20")
    setting("noshow_grace_minutes", "5")
    setting("late_cancel_minutes", "45")
    user, friend, stranger = make_user(), make_user(), make_user()
    address = book(user, friend).location
    day = datetime.strptime(tomorrow, "%Y-%m-%d")
    page = text_of(user.client.get(address).text)
    assert f"With {friend.name}" in page and "between 09:40 and 10:05" in page and "you get a penalty" in page
    assert f"Cancel until {day:%A %d %B}, 09:15 to avoid a penalty" in page

    assert f'id="details">{room.name}, {day:%A %d %B}, 10:00 to 11:00</p>' in user.client.get(address).text      # to copy
    links = [f"{address}/calendar.ics", f"{address}/edit", f"{address}/cancel"]
    assert [link in user.client.get(address).text for link in links] == [True, True, True]
    assert [link in friend.client.get(address).text for link in links] == [True, False, False]
    page = text_of(friend.client.get(address).text)
    assert f"Booked by {user.name}" in page and f"{user.name} gets a penalty" in page
    assert f"Only {user.name} can change or cancel this booking" in page
    assert stranger.client.get(address).status_code == 404

    late = text_of(user.client.get(f"/bookings/{soon(user, friend)}").text)      # starts in 15 minutes or less
    assert "you get a penalty if you cancel now" in late and "Cancel until" not in late


def test_page_after_booking_is_only_for_a_booking_that_has_not_started(make_user, soon, book, setting, admin_sql):
    setting("noshow_grace_minutes", "60")      # so the event does not close it during the test
    user, friend = make_user(), make_user()
    started = soon(user, friend)
    admin_sql("UPDATE Booking SET start_time = start_time - INTERVAL 15 MINUTE WHERE booking_id = %s", (started,))
    assert user.client.get(f"/bookings/{started}").location == "/bookings"
    cancelled = book(user, friend).location
    post(user.client, f"{cancelled}/cancel")
    # The Back button leads here after cancelling. The calendar file is gone.
    assert user.client.get(cancelled).location == "/bookings"
    assert user.client.get(f"{cancelled}/calendar.ics").status_code == 404


def test_back_to_search_shows_the_same_search_again(make_user, room, tomorrow, admin_sql):
    """Also after the booking form was refused."""
    client, more = make_user().client, "&amenity={}&amenity={}&sort=capacity"
    amenities = [row["amenity_id"] for row in admin_sql("SELECT amenity_id FROM Amenity ORDER BY amenity_id LIMIT 2")]
    for amenity in amenities:
        admin_sql("INSERT INTO Room_Amenity VALUES (%s, %s)", (room.id, amenity))
    search = search_url(tomorrow, people=4, more=more.format(*amenities))
    results = html.unescape(client.get(search).text)
    link = re.search(rf'href="(/bookings/new\?room_id={room.id}&[^"]*)"', results)[1]
    for page in (client.get(link).text, post(client, link, {"date": tomorrow, "start": "10:00", "end": "11:00"}).text):
        assert f'href="{search}#results"' in html.unescape(page)
    page = client.get(f"/bookings/new?date={tomorrow}&start=10:00&end=11:00").text      # not from a search
    assert f'href="/search?date={tomorrow}&start=10:00&end=11:00#results"' in html.unescape(page)


def test_booked_room_is_not_offered_until_it_is_cancelled(make_user, room, tomorrow, book, bookings_of):
    user, friend = make_user(), make_user()

    def offered(start, end):
        page = user.client.get(search_url(tomorrow, start, end)).text
        return room.name in page.split('id="results"')[1]      # above it, a message can name the room

    book(user, friend)
    assert not offered("10:45", "11:45")
    assert offered("11:00", "12:00") and offered("09:00", "10:00")
    post(user.client, f"/bookings/{bookings_of(user)[0]['booking_id']}/cancel")
    assert offered("10:45", "11:45")


def test_search_filters(make_user, room, tomorrow, admin_sql):
    client = make_user().client
    assert room.name in client.get(search_url(tomorrow, people=4)).text
    assert room.name not in client.get(search_url(tomorrow, people=5)).text
    first, second = [row["amenity_id"] for row in
                     admin_sql("SELECT amenity_id FROM Amenity ORDER BY amenity_id LIMIT 2")]
    admin_sql("INSERT INTO Room_Amenity VALUES (%s, %s)", (room.id, first))
    page = client.get(search_url(tomorrow, more=f"&amenity={first}")).text
    assert room.name in page and f'id="amenity-{first}" checked' in page and f'id="amenity-{second}" checked' not in page
    assert f'{page.count("Book ")} free room' in page
    assert room.name not in client.get(search_url(tomorrow, more=f"&amenity={first}&amenity={second}")).text


def test_search_sorting(make_user, room, tomorrow):
    client = make_user().client

    def sizes(more):
        page = client.get(search_url(tomorrow, more=more)).text
        return [int(size) for size in re.findall(r"up to (\d+) people", page)]

    assert sizes("&sort=capacity") == sorted(sizes("&sort=room_name")) != sizes("&sort=room_name")
    assert 'value="room_name" selected' in client.get(search_url(tomorrow, more="&sort=room_name")).text
    # The smallest rooms first, also if the wanted order is not in the allowed list
    assert sizes("") == sizes("&sort=checkin_code") == sizes("&sort=capacity")


@pytest.mark.parametrize("day, start, end, message", [
    (1, "11:00", "10:00", "end time must be after"),
    (1, "10:00", "10:00", "end time must be after"),
    (-1, "10:00", "11:00", "cannot start in the past"),
    (9, "10:00", "11:00", "too far ahead"),
    (1, "10:00", "12:15", "longer than allowed"),
    (1, "07:45", "09:00", "outside opening hours"),
    (1, "20:00", "21:15", "outside opening hours"),
    (1, "", "11:00", "Please choose a date"),
    (1, "25:00", "26:00", "Please choose a date"),
])
def test_search_refuses_times_that_cannot_be_booked(make_user, now, day, start, end, message):
    page = make_user().client.get(search_url(f"{now + timedelta(days=day):%Y-%m-%d}", start, end))
    assert page.status_code == 200 and "free room" not in page.text
    # The message is in the results, because the page opens there after a search
    before, results = page.text.split('id="results"')
    assert message in results and message not in before


@pytest.mark.parametrize("more", [
    "&amenity=1 OR 1=1", "&amenity='", "&people=x", "&people=", "&sort=room_name;DROP TABLE Room"])
def test_odd_search_values_do_no_harm(make_user, tomorrow, more):
    assert make_user().client.get(search_url(tomorrow, more=more)).status_code == 200


def test_first_visit_shows_the_next_free_hour(make_user, room, now):
    """Without a search, the page already shows the rooms that are free in the next hour."""
    page = make_user().client.get("/search").text
    assert "alert-danger" not in page and page.count("option selected") == 2
    date = re.search(r'id="date" name="date" value="([^"]+)"', page)[1]
    start, end = re.findall(r"<option selected>(\d\d:\d\d)</option>", page)
    assert datetime.fromisoformat(f"{date} {start}") > now
    results = page.split('id="results"')[1]
    assert f"{start} to {end}</p>" in results and f'aria-label="Book {room.name}"' in results


def test_search_js_finds_its_parts(make_user, tomorrow):
    """It sends the form in the background and takes only the results out of the answer."""
    page = make_user().client.get(search_url(tomorrow)).text
    assert "/static/search.js" in page and page.count('<div id="results">') == 1
    assert page.count('<form id="search"') == 1 and page.count('id="number-found" role="status"></p>') == 1
    form = page.split('<form id="search"')[1].split("</form>")[0]
    assert all(f'name="{name}"' in form for name in ("date", "start", "end", "people", "amenity", "sort"))


# ---------- Booking ----------

@pytest.mark.parametrize("changes, message", [
    ({"purpose": ""}, "enter the purpose"),
    ({"purpose": "   "}, "enter the purpose"),
    ({"purpose": "\t\r\n"}, "enter the purpose"),
    ({"members": ""}, "group is too small. Please add more people."),
    ({"members": "nobody@vinuni.edu.vn"}, "Not registered: nobody@vinuni.edu.vn"),
    ({"members": "' OR 1=1 -- "}, "Not registered"),
    ({"start": "10:05"}, "15-minute mark"),
    ({"end": "10:50"}, "15-minute mark"),
    ({"end": "09:00"}, "end time must be after"),
    ({"end": "12:15"}, "longer than allowed"),
    ({"room_id": ""}, "not available for booking"),
    ({"room_id": "x"}, "not available for booking"),
    ({"date": ""}, "Please choose a date"),
])
def test_booking_refused_with_a_clear_message(make_user, book, bookings_of, changes, message):
    user, friend = make_user(), make_user()
    response = book(user, friend, **changes)
    assert response.status_code == 200 and message in response.text
    # A problem with the group is also beside its field, and the page opens there
    assert ("is-invalid" in response.text) == ("autofocus" in response.text) == ("members" in changes)
    assert bookings_of(user) == []


def test_wrong_groups_are_refused(make_user, book):
    user, friend, *others = [make_user() for _ in range(5)]
    assert re.search('id="members-problem">Add each person only once', book(user, user).text)
    assert "each person only once" in book(user, friend, friend).text
    assert "larger than the room" in book(user, friend, *others).text


def test_refused_form_keeps_what_was_typed(make_user, book, room, tomorrow):
    page = book(make_user(), purpose="Thesis & slides", members="nobody@vinuni.edu.vn", start="10:15").text
    assert 'value="Thesis &amp; slides"' in page and ">nobody@vinuni.edu.vn</textarea>" in page
    assert f'value="{room.id}" selected' in page and "<option selected>10:15" in page and tomorrow in page


def test_members_can_be_separated_in_any_way(make_user, book, bookings_of):
    user, one, two = make_user(), make_user(), make_user()
    book(user, members=f"  {one.email.upper()},\r\n\r\n {two.email} ")
    book(user, start="14:00", end="15:00", members=f"{one.email};{two.email}; ")
    assert len(bookings_of(user)) == 2


def test_double_booking_is_refused(make_user, book, bookings_of):
    user, other, friend = make_user(), make_user(), make_user()
    book(user, friend)
    assert "already booked at this time" in book(other, friend, start="10:30", end="11:30").text
    assert bookings_of(other) == []


def test_a_member_can_leave(make_user, book, bookings_of, admin_sql):
    creator, member, other = make_user(), make_user(), make_user()
    book(creator, member, other)
    url = f"/bookings/{bookings_of(creator)[0]['booking_id']}"

    def people():
        return admin_sql("SELECT COUNT(*) AS n FROM Booking_Member m JOIN Booking b USING (booking_id) "
                         "WHERE b.user_id = %s", (creator.id,))[0]["n"]
    for page in ("/bookings", url):
        assert f'action="{url}/leave"' in member.client.get(page).text
        assert f'action="{url}/leave"' not in creator.client.get(page).text
    assert post(make_user().client, f"{url}/leave").status_code == 404 and people() == 2, "a stranger"
    assert post(creator.client, f"{url}/leave").location == "/bookings" and people() == 2
    assert "You are not a member of this booking" in creator.client.get("/bookings").text

    assert post(member.client, f"{url}/leave").location == "/bookings" and people() == 1
    page = member.client.get("/bookings").text
    assert f"please tell {creator.name}." in page and url not in page
    log = admin_sql("SELECT changed_by, details FROM Booking_Log WHERE booking_id = %s ORDER BY log_id",
                    (url.split("/")[2],))
    assert log == [{"changed_by": creator.id, "details": None}, {"changed_by": member.id, "details": "Left the group"}]
    # The last one cannot leave, because one person alone may not have a room
    post(other.client, f"{url}/leave")
    assert "Without you, the group is too small." in other.client.get("/bookings").text and people() == 1


def test_members_who_leave_together_leave_enough_people(app, make_user, book, bookings_of, admin_sql):
    """All three members leave at the same moment. One must stay, because of rule 8."""
    creator, *members = [make_user() for _ in range(4)]
    book(creator, *members)
    booking_id = bookings_of(creator)[0]["booking_id"]

    def leave(user):
        with app.app_context():
            connection = connect("member")
        try:
            run(connection, "CALL sp_leave_booking(%s, %s)", (user.id, booking_id))
            return "left"
        except mysql.connector.Error as error:
            return error.msg
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=3) as pool:
        answers = list(pool.map(leave, members))
    assert sorted(answer[:11] for answer in answers) == ["Without you", "left", "left"], answers
    stay = admin_sql("SELECT COUNT(*) AS n FROM Booking_Member WHERE booking_id = %s", (booking_id,))[0]["n"]
    assert stay == 1


def test_nobody_leaves_a_booking_that_has_begun(make_user, soon, admin_sql):
    creator, member, other = make_user(), make_user(), make_user()
    booking_id = soon(creator, member, other)
    admin_sql("UPDATE Booking SET status = 'CheckedIn' WHERE booking_id = %s", (booking_id,))
    assert "/leave" not in member.client.get("/bookings").text
    post(member.client, f"/bookings/{booking_id}/leave")
    assert "Only upcoming bookings can be changed" in member.client.get("/bookings").text


def test_a_chosen_room_and_time_need_only_one_line(make_user, book, room, tomorrow, bookings_of):
    """Step 1 of the form is closed then. It is open if there is still something to choose, or to correct."""
    def is_open(page):
        return re.search(r'<details class="panel mb-4" id="when" (open)?\s*>', page).group(1) == "open"
    user, friend = make_user(), make_user()
    chosen = {"room_id": room.id, "date": tomorrow, "start": "10:00", "end": "11:15"}
    page = user.client.get("/bookings/new", query_string=chosen).text
    assert not is_open(page) and f'<span id="when-text">{room.name}, {tomorrow}, 10:00 to 11:15</span>' in page
    for missing in chosen:
        some = {name: value for name, value in chosen.items() if name != missing}
        assert is_open(user.client.get("/bookings/new", query_string=some).text), missing
    # A problem with the people has nothing to do with step 1
    page = book(user, members="nobody@vinuni.edu.vn").text
    assert not is_open(page) and "Not registered" in page and "http://localhost/register" in page
    book(user, friend)
    assert "already booked at this time" in (page := book(friend, user).text) and is_open(page)
    assert is_open(user.client.get(f"/bookings/{bookings_of(user)[0]['booking_id']}/edit").text)


def suggested(page):
    """The rooms that the form offers after a refusal, as in the page."""
    return [int(number) for number in re.findall(r'data-room="(\d+)"', page)]


def test_other_free_rooms_are_suggested(make_user, book, room, tomorrow, admin_sql, bookings_of):
    """Compare with our own query: free at this time, large enough, the smallest first."""
    def free_rooms(people):
        rows = admin_sql("SELECT room_id FROM Room WHERE status = 'Active' AND capacity >= %s "
                         "AND room_id NOT IN (SELECT room_id FROM Booking WHERE status = 'Confirmed' "
                         "AND start_time < %s AND end_time > %s) ORDER BY capacity, room_name LIMIT 6",
                         (people, f"{tomorrow} 11:00", f"{tomorrow} 10:00"))
        return [row["room_id"] for row in rows]

    # Two rooms that are certainly free: in the sample data, every room could be booked at this time
    for capacity in (2, 8):
        admin_sql("INSERT INTO Room (room_name, floor, capacity, checkin_code) VALUES (%s, 9, %s, %s)",
                  (f"{room.name} for {capacity}", capacity, f"{room.code}{capacity}"))
    user, other, friend, *more = [make_user() for _ in range(7)]
    book(user, friend)
    page = book(other, friend, friend, purpose="Thesis").text       # typed twice, but one person
    assert "each person only once" in page and suggested(page) == []
    page = book(other, friend, purpose="Thesis").text
    assert "already booked at this time" in page and 'value="Thesis"' in page
    assert suggested(page) == free_rooms(2) != [] and room.id not in free_rooms(2)
    page = book(other, friend, *more).text
    assert "larger than the room" in page and suggested(page) == free_rooms(6) != free_rooms(2)

    # Also when a booking is changed, and if the room is closed now
    assert book(other, friend, start="14:00", end="15:00").status_code == 302
    url = f"/bookings/{bookings_of(other)[0]['booking_id']}/edit"
    page = book(other, friend, url=url).text
    assert "already booked at this time" in page and suggested(page) == free_rooms(2)
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room.id,))
    page = book(other, friend, url=url).text
    assert "not available for booking" in page and suggested(page) == free_rooms(2)
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_name LIKE %s", (f"{room.name} for %",))


def test_no_rooms_are_suggested_if_another_room_does_not_help(make_user, book, setting):
    user, friend = make_user(), make_user()
    setting("max_bookings_per_day", "1")
    assert book(user, friend).status_code == 302
    for changes in ({}, {"start": "10:05"}, {"members": ""}, {"end": "20:00"}, {"date": ""}):
        page = book(user, friend, **changes).text
        assert "alert-danger" in page and suggested(page) == [] and "at this time</h2>" not in page


def test_ten_people_book_one_room_at_once(make_user, book, admin_sql, room):
    users, friend = [make_user() for _ in range(10)], make_user()
    with ThreadPoolExecutor(10) as pool:
        replies = list(pool.map(lambda user: book(user, friend), users))
    assert sum(reply.status_code == 302 for reply in replies) == 1
    assert sum("already booked at this time" in reply.text for reply in replies) == 9
    assert admin_sql("SELECT COUNT(*) AS n FROM Booking WHERE room_id = %s", (room.id,))[0]["n"] == 1


def test_daily_limit_follows_the_setting(make_user, book, setting):
    user, friend = make_user(), make_user()
    setting("max_bookings_per_day", "1")
    assert book(user, friend).status_code == 302
    assert "daily booking limit" in book(user, friend, start="14:00", end="15:00").text
    setting("max_bookings_per_day", "2")
    assert book(user, friend, start="14:00", end="15:00").status_code == 302


def test_user_id_in_the_form_is_ignored(make_user, book, bookings_of):
    user, victim, friend = make_user(), make_user(), make_user()
    book(user, friend, user_id=victim.id)
    assert len(bookings_of(user)) == 1 and bookings_of(victim) == []


def test_text_from_users_is_escaped(make_user, book):
    user, friend = make_user(), make_user()
    book(user, friend, purpose="<script>alert(1)</script>")
    for page in (user.client.get("/bookings").text, book(user, purpose="x", members="<b>x</b>").text):
        assert "<script>alert(1)" not in page and "<b>x</b>" not in page


# ---------- Editing and cancelling ----------

def test_edit(make_user, book, bookings_of, admin_sql):
    user, friend, other = make_user(), make_user(), make_user()
    book(user, friend)
    booking_id = bookings_of(user)[0]["booking_id"]
    page = user.client.get(f"/bookings/{booking_id}/edit").text
    assert "<option selected>10:00" in page and friend.email in page and 'value="Group project"' in page
    assert "Other free rooms" not in page       # that link leads to a new booking

    reply = book(user, other, url=f"/bookings/{booking_id}/edit", start="10:15", end="12:00", purpose="New plan")
    assert reply.location == "/bookings"
    assert re.search(r"The booking is changed: .*, 10:15 to 12:00\.", user.client.get("/bookings").text)
    booking, = bookings_of(user)
    assert (f"{booking['start_time']:%H:%M}", f"{booking['end_time']:%H:%M}", booking["purpose"]) == \
        ("10:15", "12:00", "New plan")
    members = admin_sql("SELECT user_id FROM Booking_Member WHERE booking_id = %s", (booking_id,))
    assert [row["user_id"] for row in members] == [other.id]


def test_edit_form_lists_everyone_in_a_big_group(make_user, soon, admin_sql):
    user = make_user()
    booking_id = soon(user)
    admin_sql("INSERT INTO Booking_Member SELECT %s, user_id FROM `User` "
              "WHERE role = 'Student' AND user_id <> %s ORDER BY user_id LIMIT 80", (booking_id, user.id))
    page = user.client.get(f"/bookings/{booking_id}/edit").text
    assert page.split('id="members"')[1].split("</textarea>")[0].count("@vinuni.edu.vn") == 80


def test_refused_edit_changes_nothing(make_user, book, bookings_of):
    user, other, friend = make_user(), make_user(), make_user()
    book(user, friend)
    book(other, friend, start="14:00", end="15:00")
    before = bookings_of(user)
    reply = book(user, friend, url=f"/bookings/{before[0]['booking_id']}/edit", start="14:30", end="15:30")
    assert "already booked at this time" in reply.text and bookings_of(user) == before


def test_only_the_creator_can_change_a_booking(make_user, book, bookings_of):
    user, member, stranger = make_user(), make_user(), make_user()
    book(user, member)
    booking_id = bookings_of(user)[0]["booking_id"]
    before = bookings_of(user)
    for other in (member, stranger):
        assert other.client.get(f"/bookings/{booking_id}/edit").status_code == 404
        assert other.client.get(f"/bookings/{booking_id}/cancel").status_code == 404
        assert book(other, user, url=f"/bookings/{booking_id}/edit", start="16:00", end="17:00").status_code == 404
        assert post(other.client, f"/bookings/{booking_id}/cancel").status_code == 404
    assert bookings_of(user) == before
    assert f"/bookings/{booking_id}/edit" in user.client.get("/bookings").text
    page = member.client.get("/bookings").text      # sees it, but gets no buttons to change it
    assert "Group project" in page
    assert f"/bookings/{booking_id}/edit" not in page and f"/bookings/{booking_id}/cancel" not in page
    assert "Group project" not in stranger.client.get("/bookings").text


def test_early_cancel_has_no_penalty(make_user, book, bookings_of, admin_sql, tomorrow):
    user, friend = make_user(), make_user()
    book(user, friend)                                      # from 10:00
    booking_id = bookings_of(user)[0]["booking_id"]
    page = text_of(user.client.get(f"/bookings/{booking_id}/cancel").text)
    day = datetime.strptime(tomorrow, "%Y-%m-%d")
    assert f"You can cancel without a penalty until {day:%A %d %B}, 09:30" in page and "you get a penalty" not in page
    assert bookings_of(user)[0]["status"] == "Confirmed"    # opening the page cancels nothing
    post(user.client, f"/bookings/{booking_id}/cancel")
    assert bookings_of(user)[0]["status"] == "Cancelled"
    page = text_of(user.client.get("/bookings").text)
    assert "The booking is cancelled: " in page and "Please tell" not in page
    assert admin_sql("SELECT * FROM Penalty WHERE booking_id = %s", (booking_id,)) == []


def test_late_cancel_warns_and_gives_a_penalty(make_user, soon, admin_sql):
    user, friend = make_user(), make_user()
    booking_id = soon(user, friend)
    assert "you get a penalty" in user.client.get(f"/bookings/{booking_id}/cancel").text
    post(user.client, f"/bookings/{booking_id}/cancel")
    assert admin_sql("SELECT reason FROM Penalty WHERE booking_id = %s", (booking_id,))[0]["reason"] == "LateCancel"


def test_booking_that_starts_soon_cannot_be_moved_later(make_user, soon, book, bookings_of, admin_sql):
    """The form says it to the creator, before the change is refused."""
    user, friend, librarian = make_user(), make_user(), make_user("Librarian")
    notice = "so you cannot move it to a later time any more"
    url = f"/bookings/{soon(user, friend)}/edit"
    before = bookings_of(user)
    assert notice in user.client.get(url).text and notice not in librarian.client.get(f"/admin{url}").text
    assert "This booking starts soon" in book(user, friend, url=url).text       # to tomorrow
    assert bookings_of(user) == before
    book(user, friend, start="14:00", end="15:00")
    assert notice not in user.client.get(f"/bookings/{bookings_of(user)[1]['booking_id']}/edit").text
    assert notice not in user.client.get("/bookings/new").text
    admin_sql("UPDATE Booking SET start_time = start_time - INTERVAL 15 MINUTE WHERE booking_id = %s",
              (before[0]["booking_id"],))
    assert notice not in user.client.get(url).text      # it has started: nothing can be changed any more


def test_banned_user_sees_why_and_cannot_book(make_user, soon, book, tomorrow):
    user, friend = make_user(), make_user()
    for _ in range(3):
        post(user.client, f"/bookings/{soon(user, friend)}/cancel")
    for page in ("/", "/search", search_url(tomorrow), "/bookings/new", "/bookings"):
        assert user.client.get(page).text.count("You cannot book rooms until") == 1
        assert "You cannot book rooms until" not in friend.client.get(page).text
    assert "banned from booking" in book(user, friend).text
    assert book(friend, user).status_code == 302        # can still be a member


def test_booking_that_has_started_cannot_be_changed(make_user, soon, book, admin_sql, bookings_of, setting):
    setting("noshow_grace_minutes", "60")   # so the event does not close it during the test
    user, friend = make_user(), make_user()
    booking_id = soon(user, friend)
    admin_sql("UPDATE Booking SET start_time = start_time - INTERVAL 15 MINUTE WHERE booking_id = %s", (booking_id,))
    assert f"/bookings/{booking_id}/" not in user.client.get("/bookings").text
    assert "Only upcoming bookings" in book(user, friend, url=f"/bookings/{booking_id}/edit").text
    reply = post(user.client, f"/bookings/{booking_id}/cancel")
    assert "Only upcoming bookings" in user.client.get(reply.location).text
    assert bookings_of(user)[0]["status"] == "Confirmed"


# ---------- Check in and out ----------

@pytest.fixture
def checkin_open(setting):
    """The next 15-minute mark is at most 15 minutes away, so check-in is open."""
    setting("checkin_open_minutes", "15")


def test_member_checks_in_and_out(make_user, soon, room, checkin_open, bookings_of, admin_sql):
    user, member = make_user(), make_user()
    booking_id = soon(user, member)
    page = member.client.get(f"/checkin/{room.code}").text
    assert f'value="{room.code}"' in page
    assert bookings_of(user)[0]["status"] == "Confirmed"    # opening the QR link changes nothing

    assert post(member.client, "/checkin", {"code": f" {room.code.lower()} "}).location == "/bookings"
    assert f"checked in to {room.name}" in member.client.get("/bookings").text
    assert bookings_of(user)[0]["status"] == "CheckedIn"
    assert admin_sql("SELECT checked_in_by FROM CheckIn WHERE booking_id = %s",
                     (booking_id,))[0]["checked_in_by"] == member.id

    assert post(user.client, "/checkout", {"code": room.code}).location == "/bookings"
    assert "checked out of" in user.client.get("/bookings").text
    assert bookings_of(user)[0]["status"] == "Completed"


def test_check_in_page_shows_the_next_booking(make_user, soon, book, room, now):
    """So it is clear which room it is, and from when check-in is possible."""
    user, friend = make_user(), make_user()
    assert "You have no upcoming bookings." in user.client.get("/checkin").text
    book(user, friend, start="16:00", end="17:00")
    page = text_of(friend.client.get("/checkin").text)
    assert "Your next booking" in page and room.name in page and "16:00 to 17:00" in page
    soon(user, friend)          # before the other one, so now this is the next booking
    page = text_of(friend.client.get(f"/checkin/{room.code}").text)
    assert "Starts soon" in page and "16:00 to 17:00" not in page
    # Also if the check-in is refused
    assert "Starts soon" in post(friend.client, "/checkin", {"code": "WRONG"}).text


def test_check_in_refused(make_user, soon, room, checkin_open, bookings_of):
    user, friend, stranger = make_user(), make_user(), make_user()
    soon(user, friend)
    for who, code in ((stranger, room.code), (user, "WRONG"), (user, ""), (user, "' OR '1'='1")):
        reply = post(who.client, "/checkin", {"code": code[:10]})
        assert reply.status_code == 200 and "no booking to check in to" in reply.text
    assert "no booking to check out of" in post(user.client, "/checkout", {"code": room.code}).text
    assert bookings_of(user)[0]["status"] == "Confirmed"


def test_too_early_to_check_in(make_user, book, room):
    user, friend = make_user(), make_user()
    book(user, friend)
    assert "no booking to check in to" in post(user.client, "/checkin", {"code": room.code}).text


def test_qr_link_works_after_login(client):
    reply = client.get("/checkin/ABC123")
    assert reply.location == "/login?next=/checkin/ABC123"
    assert log_in(client, "student.demo@vinuni.edu.vn", url=reply.location).location == "/checkin/ABC123"


# ---------- Access ----------

PAGES = ["/search", "/bookings", "/bookings/new", "/bookings/1", "/bookings/1/edit", "/bookings/1/cancel",
         "/checkin", "/checkin/ABC123"]
FORMS = ["/bookings/new", "/bookings/1/edit", "/bookings/1/cancel", "/checkin", "/checkout"]


def test_librarians_cannot_use_booking_pages(client):
    log_in(client, LIBRARIAN)
    assert [client.get(url).status_code for url in PAGES] == [403] * len(PAGES)
    assert [post(client, url).status_code for url in FORMS] == [403] * len(FORMS)


def test_booking_pages_need_a_login(client):
    assert all(client.get(url).location.startswith("/login") for url in PAGES)


def test_booking_forms_need_a_csrf_token(make_user):
    client = make_user().client
    assert [client.post(url).status_code for url in FORMS] == [400] * len(FORMS)


def test_home_page_shows_free_rooms(make_user, room, admin_sql):
    client = make_user().client
    assert room.name in client.get("/").text
    admin_sql("UPDATE Room SET status = 'Inactive' WHERE room_id = %s", (room.id,))
    assert room.name not in client.get("/").text


def test_new_user_books_a_room(client, make_user, room, tomorrow):
    """The whole path with a real registration and login."""
    email, friend = new_email(), make_user()
    post(client, "/register", {"full_name": "New Student", "email": email,
                               "password": "vinuni123", "password_again": "vinuni123"})
    log_in(client, email)
    reply = post(client, "/bookings/new", {"room_id": room.id, "date": tomorrow, "start": "10:00",
                                           "end": "11:00", "purpose": "Study", "members": friend.email})
    assert "Booked by You" in text_of(client.get(reply.location).text)
    assert "Booked by New Student" in friend.client.get("/bookings").text.replace("\n", " ").replace("  ", " ")


def test_numbers_that_do_not_fit_in_mysql(make_user, book, room, tomorrow):
    """They must not crash the app: the driver cannot send more than 64 bits."""
    user, friend, huge = make_user(), make_user(), "9" * 30
    assert user.client.get(f"/bookings/{huge}/edit").status_code == 404
    assert "too large" in user.client.get(search_url(tomorrow, people=huge)).text
    assert "too large" in book(user, friend, room_id=huge).text
