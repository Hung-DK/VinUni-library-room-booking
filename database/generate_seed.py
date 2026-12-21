"""Generate database/seed.sql: fake data for the core tables that obeys the booking rules.

Covers User, Room, Amenity, Room_Amenity and Booking. Bookings are produced by
simulating the library one day at a time, so that later versions can add
CheckIn, Penalty, Ban and Booking_Log rows from the same simulation.

Run from the repository root:
    .venv/bin/python database/generate_seed.py
"""

import random
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

# --- Settings ---------------------------------------------------------------

RANDOM_SEED = 42
NUM_USERS = 300               # includes the 3 demo accounts
NUM_LIBRARIANS = 5
NUM_STAFF = 25
INACTIVE_USER_RATE = 0.03
DAYS_PAST = 60                # history, for reports
DAYS_FUTURE = 7               # upcoming bookings (the advance-booking window)

# Booking rules (README business rules 1, 2, 3, 5, 9, 15)
OPEN_HOUR, CLOSE_HOUR = 8, 21
MAX_DURATION_MIN = 120
MAX_BOOKINGS_PER_DAY = 2
MAX_ADVANCE_DAYS = 7
CHECKIN_OPENS_MIN = 10        # check-in opens this long before the start
NOSHOW_GRACE_MIN = 10         # no check-in this long after the start = no-show
STEP_MIN = 15                 # booking times are rounded to 15 minutes

# Behaviour, tuned for about 5,000 bookings
BASE_START_PROB = 0.17        # chance a booking starts in a free 15-minute step
WEEKEND_FACTOR = 0.5
HOUR_WEIGHT = {8: 0.5, 9: 0.8, 10: 1.0, 11: 1.0, 12: 0.7, 13: 1.1, 14: 1.3,
               15: 1.3, 16: 1.2, 17: 1.0, 18: 0.9, 19: 0.8, 20: 0.5}
DURATIONS_MIN = [30, 45, 60, 75, 90, 105, 120]
DURATION_WEIGHTS = [1, 1, 4, 2, 4, 1, 4]
CANCEL_RATE = 0.07
NOSHOW_RATE = 0.06            # most users
UNRELIABLE_USER_RATE = 0.06   # share of users who often do not show up
UNRELIABLE_NOSHOW_RATE = 0.35

DEMO_PASSWORD = "vinuni123"
EMAIL_DOMAIN = "vinuni.edu.vn"
OUTPUT = Path(__file__).with_name("seed.sql")

# Table and column names, as in the draft schema.sql. If the schema renames
# them, change them here; rows are written in this column order.
COLUMNS = {
    "`User`": ["user_id", "full_name", "email", "password_hash", "role", "status"],
    "Room": ["room_id", "room_name", "floor", "capacity", "room_type", "checkin_code", "status"],
    "Amenity": ["amenity_id", "amenity_name"],
    "Room_Amenity": ["room_id", "amenity_id"],
    "Booking": ["booking_id", "user_id", "room_id", "start_time", "end_time",
                "purpose", "status", "created_at"],
}

# --- Reference data -----------------------------------------------------------

FAMILY_NAMES = ["Nguyen", "Tran", "Le", "Pham", "Hoang", "Huynh", "Phan", "Vu",
                "Vo", "Dang", "Bui", "Do", "Ho", "Ngo", "Duong", "Ly"]
MIDDLE_NAMES = ["Van", "Thi", "Minh", "Duc", "Ngoc", "Thanh", "Quoc", "Gia",
                "Hoang", "Bao", "Anh", "Khanh"]
GIVEN_NAMES = ["An", "Binh", "Chau", "Dung", "Giang", "Ha", "Hai", "Hieu", "Hoa",
               "Hung", "Khanh", "Lan", "Linh", "Long", "Mai", "My", "Nam", "Ngan",
               "Nhi", "Phuc", "Phuong", "Quan", "Quynh", "Son", "Tam", "Thao",
               "Trang", "Tuan", "Viet", "Vy", "Yen", "Duy", "Khoa", "Huong"]

# (room_type, capacity, how many)
ROOM_SPECS = [("Individual", 2, 6), ("Group", 4, 6), ("Group", 6, 4),
              ("Group", 8, 2), ("Group", 10, 2)]
INACTIVE_ROOMS = 2

# (amenity, chance an individual room has it, chance a group room has it)
AMENITIES = [("Power outlets", 1.0, 1.0), ("Whiteboard", 0.3, 0.9),
             ("TV screen", 0.0, 0.6), ("Projector", 0.0, 0.3),
             ("Video conferencing", 0.0, 0.25), ("Desk lamp", 0.8, 0.1)]

PURPOSES = ["Group project meeting", "Exam revision", "Thesis writing",
            "Presentation practice", "Assignment discussion", "Self-study",
            "Research meeting"]
COURSES = ["COMP3030", "COMP2020", "MATH1010", "BUSI2010", "ECON1010",
           "ENGR2030", "BIOL1010", "NURS2010"]


# --- Generators ---------------------------------------------------------------

def make_users(rng):
    password_hash = generate_password_hash(DEMO_PASSWORD)  # slow, so hash once
    users = [
        {"name": "Demo Student", "email": f"student.demo@{EMAIL_DOMAIN}", "role": "Student"},
        {"name": "Demo Staff", "email": f"staff.demo@{EMAIL_DOMAIN}", "role": "Staff"},
        {"name": "Demo Librarian", "email": f"librarian.demo@{EMAIL_DOMAIN}", "role": "Librarian"},
    ]
    for u in users:
        u["status"] = "Active"

    roles = (["Librarian"] * (NUM_LIBRARIANS - 1) + ["Staff"] * (NUM_STAFF - 1))
    roles += ["Student"] * (NUM_USERS - len(users) - len(roles))
    rng.shuffle(roles)

    used_emails = {u["email"] for u in users}
    for role in roles:
        family, middle, given = rng.choice(FAMILY_NAMES), rng.choice(MIDDLE_NAMES), rng.choice(GIVEN_NAMES)
        if role == "Student":
            local = f"{rng.randint(21, 25)}{given}.{family[0]}{middle[0]}"
        else:
            local = f"{given}.{family}"
        local, email, n = local.lower(), "", 1
        while not email or email in used_emails:
            email = f"{local}{n if n > 1 else ''}@{EMAIL_DOMAIN}"
            n += 1
        used_emails.add(email)
        status = "Inactive" if rng.random() < INACTIVE_USER_RATE else "Active"
        users.append({"name": f"{family} {middle} {given}", "email": email,
                      "role": role, "status": status})

    for user_id, u in enumerate(users, start=1):
        u["id"] = user_id
        u["password_hash"] = password_hash
        u["activity"] = rng.expovariate(1.0) + 0.05   # how often they book
        unreliable = rng.random() < UNRELIABLE_USER_RATE
        u["noshow_rate"] = UNRELIABLE_NOSHOW_RATE if unreliable else NOSHOW_RATE
    return users


def make_rooms(rng):
    rooms, used_codes = [], set()
    specs = [(rtype, cap) for rtype, cap, count in ROOM_SPECS for _ in range(count)]
    for i, (rtype, cap) in enumerate(specs):
        code = ""
        while not code or code in used_codes:
            code = "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))
        used_codes.add(code)
        floor = 2 + i // 7
        rooms.append({"id": i + 1, "name": f"Room {floor}.{i % 7 + 1:02d}", "floor": floor,
                      "capacity": cap, "type": rtype, "code": code, "status": "Active",
                      "popularity": rng.uniform(0.6, 1.4)})
    for room in rng.sample(rooms, INACTIVE_ROOMS):
        room["status"] = "Inactive"
    return rooms


def make_room_amenities(rng, rooms):
    pairs = []
    for room in rooms:
        for amenity_id, (_, p_individual, p_group) in enumerate(AMENITIES, start=1):
            p = p_individual if room["type"] == "Individual" else p_group
            if rng.random() < p:
                pairs.append((room["id"], amenity_id))
    return pairs


def room_timeline(rng, room, day, day_factor):
    """Walk one room's day from opening to closing. Bookings are placed one
    after another, so they can never overlap."""
    t = day.replace(hour=OPEN_HOUR)
    close = day.replace(hour=CLOSE_HOUR)
    slots = []
    while t < close:
        p = BASE_START_PROB * HOUR_WEIGHT[t.hour] * day_factor * room["popularity"]
        if rng.random() < p:
            end = t + timedelta(minutes=rng.choices(DURATIONS_MIN, DURATION_WEIGHTS)[0])
            if end <= close:
                slots.append((t, end, room))
                t = end
                continue
        t += timedelta(minutes=STEP_MIN)
    return slots


def pick_user(rng, bookers, weights, todays, start, end):
    """A weighted random user who has room left in today's limit and is not
    already in another booking at this time. None if no one fits."""
    for _ in range(30):
        user = rng.choices(bookers, weights)[0]
        mine = todays.get(user["id"], [])
        if len(mine) < MAX_BOOKINGS_PER_DAY and all(end <= s or start >= e for s, e in mine):
            return user
    return None


def status_at(now, outcome, start, end, cancel_at, checkin_at):
    """The booking's status as seen at `now`, given what will happen to it."""
    if outcome == "cancel":
        return "Cancelled" if cancel_at <= now else "Confirmed"
    if outcome == "noshow":
        return "NoShow" if now >= start + timedelta(minutes=NOSHOW_GRACE_MIN) else "Confirmed"
    if now < checkin_at:
        return "Confirmed"
    return "CheckedIn" if now < end else "Completed"


def simulate_bookings(rng, users, rooms, now):
    bookers = [u for u in users if u["status"] == "Active" and u["role"] != "Librarian"]
    weights = [u["activity"] for u in bookers]
    active_rooms = [r for r in rooms if r["status"] == "Active"]
    today = now.replace(hour=0, minute=0)
    latest_start = now + timedelta(days=MAX_ADVANCE_DAYS)
    bookings = []

    for offset in range(-DAYS_PAST, DAYS_FUTURE + 1):
        day = today + timedelta(days=offset)
        day_factor = WEEKEND_FACTOR if day.weekday() >= 5 else 1.0
        slots = [s for room in active_rooms for s in room_timeline(rng, room, day, day_factor)]
        slots.sort(key=lambda s: (s[0], s[2]["id"]))
        todays = {}  # user id -> [(start, end)] booked today

        for start, end, room in slots:
            if start > latest_start:   # beyond the advance-booking window
                continue
            user = pick_user(rng, bookers, weights, todays, start, end)
            if user is None:
                continue
            todays.setdefault(user["id"], []).append((start, end))

            # Booked between 5 minutes and 7 days ahead, mostly close to the
            # start, and never later than now.
            min_lead = max(timedelta(minutes=5), start - now)
            max_lead = timedelta(days=MAX_ADVANCE_DAYS)
            lead = min_lead + (max_lead - min_lead) * rng.random() ** 3
            created_at = (start - lead).replace(second=0, microsecond=0)

            r = rng.random()
            outcome = ("cancel" if r < CANCEL_RATE
                       else "noshow" if r < CANCEL_RATE + user["noshow_rate"]
                       else "show")
            cancel_at = created_at + (start - created_at) * rng.random()
            checkin_at = start + timedelta(minutes=rng.randint(-CHECKIN_OPENS_MIN, NOSHOW_GRACE_MIN - 1))
            purpose = rng.choice(PURPOSES)
            if rng.random() < 0.5:
                purpose += f" - {rng.choice(COURSES)}"

            bookings.append({
                "id": len(bookings) + 1, "user_id": user["id"], "room_id": room["id"],
                "start": start, "end": end, "purpose": purpose, "created_at": created_at,
                "status": status_at(now, outcome, start, end, cancel_at, checkin_at),
            })
    return bookings


# --- SQL output ----------------------------------------------------------------

def sql_value(v):
    if isinstance(v, int):
        return str(v)
    if isinstance(v, datetime):
        return f"'{v:%Y-%m-%d %H:%M:%S}'"
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def insert_statements(table, rows, batch_size=500):
    columns = ", ".join(COLUMNS[table])
    for i in range(0, len(rows), batch_size):
        values = ",\n".join("  (" + ", ".join(sql_value(v) for v in row) + ")"
                            for row in rows[i:i + batch_size])
        yield f"INSERT INTO {table} ({columns}) VALUES\n{values};\n"


def write_sql(path, now, users, rooms, room_amenities, bookings):
    tables = {
        "`User`": [(u["id"], u["name"], u["email"], u["password_hash"], u["role"], u["status"])
                   for u in users],
        "Room": [(r["id"], r["name"], r["floor"], r["capacity"], r["type"], r["code"], r["status"])
                 for r in rooms],
        "Amenity": [(i, name) for i, (name, _, _) in enumerate(AMENITIES, start=1)],
        "Room_Amenity": room_amenities,
        "Booking": [(b["id"], b["user_id"], b["room_id"], b["start"], b["end"],
                     b["purpose"], b["status"], b["created_at"]) for b in bookings],
    }
    demo_emails = ", ".join(u["email"] for u in users[:3])
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"-- Generated by database/generate_seed.py at {now:%Y-%m-%d %H:%M}.\n"
                "-- Do not edit by hand: change the generator and run it again.\n"
                "-- Dates are relative to that time. Regenerate before a demo (see database/README.md).\n"
                f"-- Demo accounts (password: {DEMO_PASSWORD}): {demo_emails}\n\n")
        for table, rows in tables.items():
            f.write(f"-- {table}: {len(rows)} rows\n")
            for statement in insert_statements(table, rows):
                f.write(statement + "\n")


def main():
    rng = random.Random(RANDOM_SEED)
    now = datetime.now().replace(second=0, microsecond=0)
    users = make_users(rng)
    rooms = make_rooms(rng)
    room_amenities = make_room_amenities(rng, rooms)
    bookings = simulate_bookings(rng, users, rooms, now)
    write_sql(OUTPUT, now, users, rooms, room_amenities, bookings)

    counts = {}
    for b in bookings:
        counts[b["status"]] = counts.get(b["status"], 0) + 1
    print(f"Wrote {OUTPUT}: {len(users)} users, {len(rooms)} rooms, "
          f"{len(room_amenities)} room amenities, {len(bookings)} bookings {counts}")


if __name__ == "__main__":
    main()
