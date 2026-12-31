"""Generate database/seed.sql: fake data that obeys the booking rules.

Only the rooms are real: they come from discussion-rooms.csv.
Covers every table except System_Setting, whose defaults are in schema.sql.
Bookings are produced by simulating the library one day at a time. Members,
check-ins, penalties, bans and log rows come from the same simulation, so
they agree with each other. Run check_seed.sql after loading to confirm it.

Run from the repository root:
    .venv/bin/python database/generate_seed.py

For a larger database, for example for benchmark.py:
    .venv/bin/python database/generate_seed.py --days-past 700 --output /tmp/big.sql
"""

import argparse
import csv
import os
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

# Booking rules: keep these equal to the System_Setting defaults in schema.sql
OPEN_HOUR, CLOSE_HOUR = 8, 21                   # Monday to Friday
WEEKEND_OPEN_HOUR, WEEKEND_CLOSE_HOUR = 9, 17
MAX_DURATION_MIN = 120
MAX_BOOKINGS_PER_DAY = 2
MAX_BOOKINGS_PER_WEEK = 4     # Monday to Sunday
MIN_GROUP_SIZE = 2            # including the creator
MAX_ADVANCE_DAYS = 7
CHECKIN_OPENS_MIN = 10        # check-in opens this long before the start
NOSHOW_GRACE_MIN = 10         # no check-in this long after the start = no-show
LATE_CANCEL_MIN = 30          # cancelling later than this before the start = penalty
BAN_THRESHOLD = 3             # penalties within the window that trigger a ban
BAN_WINDOW_DAYS = 30
BAN_DAYS = 7
STEP_MIN = 15                 # bookings start and end on 15-minute marks
MIN_LEAD_MIN = 30             # sample bookings are made at least this long before the start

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
CHECKOUT_RATE = 0.7           # the rest leave without checking out

# This one is public. The online version uses private ones, and another one for the librarians,
# because they can change everything (see docs/online.md).
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "vinuni123")
LIBRARIAN_PASSWORD = os.environ.get("LIBRARIAN_PASSWORD", DEMO_PASSWORD)
EMAIL_DOMAIN = "vinuni.edu.vn"
OUTPUT = Path(__file__).with_name("seed.sql")
# The library's rooms, one per line: name, floor, people, TV screens, boards
ROOM_LIST = Path(__file__).with_name("discussion-rooms.csv")

# Table and column names, as in schema.sql. If the schema renames
# them, change them here; rows are written in this column order.
COLUMNS = {
    "`User`": ["user_id", "full_name", "email", "password_hash", "password_iv",
                "role", "status"],
    "Room": ["room_id", "room_name", "floor", "capacity", "checkin_code", "status"],
    "Amenity": ["amenity_id", "amenity_name"],
    "Room_Amenity": ["room_id", "amenity_id"],
    "Booking": ["booking_id", "user_id", "room_id", "start_time", "end_time",
                "purpose", "status", "created_at"],
    "Booking_Member": ["booking_id", "user_id"],
    "CheckIn": ["booking_id", "checked_in_by", "checkin_time", "checkout_time"],
    "Penalty": ["booking_id", "reason", "created_at"],
    "Ban": ["user_id", "start_date", "end_date", "reason"],
    "Booking_Log": ["booking_id", "old_status", "new_status", "changed_at", "changed_by"],
}

# Runs right after the users are inserted. The key is not in this file:
# reset_db.sh sets @password_key from PASSWORD_KEY in .env.
ENCRYPT_PASSWORDS = """\
-- Encrypt the password hashes, with a new random IV for every user
SET SESSION block_encryption_mode = 'aes-256-cbc';
UPDATE `User` SET password_iv = RANDOM_BYTES(16),
    password_hash = AES_ENCRYPT(password_hash, UNHEX(SHA2(@password_key, 256)), password_iv);
"""

# --- Reference data -----------------------------------------------------------

FAMILY_NAMES = ["Nguyen", "Tran", "Le", "Pham", "Hoang", "Huynh", "Phan", "Vu",
                "Vo", "Dang", "Bui", "Do", "Ho", "Ngo", "Duong", "Ly"]
MIDDLE_NAMES = ["Van", "Thi", "Minh", "Duc", "Ngoc", "Thanh", "Quoc", "Gia",
                "Hoang", "Bao", "Anh", "Khanh"]
GIVEN_NAMES = ["An", "Binh", "Chau", "Dung", "Giang", "Ha", "Hai", "Hieu", "Hoa",
               "Hung", "Khanh", "Lan", "Linh", "Long", "Mai", "My", "Nam", "Ngan",
               "Nhi", "Phuc", "Phuong", "Quan", "Quynh", "Son", "Tam", "Thao",
               "Trang", "Tuan", "Viet", "Vy", "Yen", "Duy", "Khoa", "Huong"]

# The equipment in the room list, see make_room_amenities
AMENITIES = ["TV screen", "Whiteboard", "Second whiteboard"]

PURPOSES = ["Group project meeting", "Exam revision", "Thesis writing",
            "Presentation practice", "Assignment discussion", "Group study",
            "Research meeting"]
COURSES = ["COMP3030", "COMP2020", "MATH1010", "BUSI2010", "ECON1010",
           "ENGR2030", "BIOL1010", "NURS2010"]


# --- Generators ---------------------------------------------------------------

def make_users(rng):
    password_hash = generate_password_hash(DEMO_PASSWORD)  # slow, so hash each password once
    librarian_hash = generate_password_hash(LIBRARIAN_PASSWORD)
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
        u["password_hash"] = librarian_hash if u["role"] == "Librarian" else password_hash
        u["activity"] = rng.expovariate(1.0) + 0.05   # how often they book
        unreliable = rng.random() < UNRELIABLE_USER_RATE
        u["noshow_rate"] = UNRELIABLE_NOSHOW_RATE if unreliable else NOSHOW_RATE
        u["busy"] = {}        # day -> [(start, end)], as creator or member
        u["created"] = {}     # day or (year, week) -> bookings created
        u["penalties"] = []   # times
        u["bans"] = []        # (start, end)
    return users


def make_rooms(rng):
    """The rooms of the library. Only the check-in code and the popularity are made up."""
    with open(ROOM_LIST, encoding="utf-8-sig", newline="") as f:
        lines = list(csv.reader(f))[1:]     # the first line has the headings
    rooms, used_codes = [], set()
    for room_id, (name, floor, capacity, screens, boards) in enumerate(lines, start=1):
        code = ""
        while not code or code in used_codes:
            code = "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))
        used_codes.add(code)
        rooms.append({"id": room_id, "name": name, "floor": int(floor), "capacity": int(capacity),
                      "screens": int(screens), "boards": int(boards), "code": code,
                      "popularity": rng.uniform(0.6, 1.4)})
    return rooms


def make_room_amenities(rooms):
    """Pairs of room id and amenity id. The table has no column for a number,
    so a room with two boards has a "Whiteboard" and a "Second whiteboard"."""
    pairs = []
    for room in rooms:
        has = [room["screens"] >= 1, room["boards"] >= 1, room["boards"] >= 2]
        pairs += [(room["id"], amenity_id) for amenity_id, yes in enumerate(has, start=1) if yes]
    return pairs


def room_timeline(rng, room, day, day_factor):
    """Walk one room's day from opening to closing. Bookings are placed one
    after another, so they can never overlap."""
    is_weekend = day.weekday() >= 5
    t = day.replace(hour=WEEKEND_OPEN_HOUR if is_weekend else OPEN_HOUR)
    close = day.replace(hour=WEEKEND_CLOSE_HOUR if is_weekend else CLOSE_HOUR)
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


def bans_for(penalty_times):
    """The bans a user gets from these penalties, as (start, end) pairs. A ban
    clears the slate: penalties before its end do not count toward the next."""
    bans, counted = [], []
    for t in sorted(penalty_times):
        if bans and t < bans[-1][1]:
            continue
        counted = [c for c in counted if c > t - timedelta(days=BAN_WINDOW_DAYS)] + [t]
        if len(counted) >= BAN_THRESHOLD:
            bans.append((t, t + timedelta(days=BAN_DAYS)))
            counted = []
    return bans


def is_free(user, start, end):
    """True if the user is in no other booking, as creator or member, at this time."""
    return all(end <= s or start >= e for s, e in user["busy"].get(start.date(), []))


def pick_creator(rng, bookers, weights, start, end, created_at):
    """A weighted random user who may create this booking. None if no one fits."""
    day, week = start.date(), start.isocalendar()[:2]
    for _ in range(60):
        user = rng.choices(bookers, weights)[0]
        if (user["created"].get(day, 0) < MAX_BOOKINGS_PER_DAY
                and user["created"].get(week, 0) < MAX_BOOKINGS_PER_WEEK
                and is_free(user, start, end)
                and not any(s <= created_at < e for s, e in user["bans"])):
            return user
    return None


def pick_members(rng, bookers, weights, creator, room, start, end):
    """The other people in the group. Small groups are more common."""
    sizes = range(MIN_GROUP_SIZE, room["capacity"] + 1)
    size = rng.choices(sizes, [1 / n for n in sizes])[0]
    members = []
    for _ in range(200):
        if len(members) == size - 1:
            break
        user = rng.choices(bookers, weights)[0]
        if user is not creator and user not in members and is_free(user, start, end):
            members.append(user)
    return members


def status_at(now, outcome, start, end, cancel_at, checkin_at, checkout_at):
    """The booking's status as seen at `now`, given what will happen to it."""
    if outcome == "cancel":
        return "Cancelled" if cancel_at <= now else "Confirmed"
    if outcome == "noshow":
        return "NoShow" if now >= start + timedelta(minutes=NOSHOW_GRACE_MIN) else "Confirmed"
    if now < checkin_at:
        return "Confirmed"
    return "CheckedIn" if now < (checkout_at or end) else "Completed"


def simulate_bookings(rng, users, rooms, now, days_past):
    bookers = [u for u in users if u["status"] == "Active" and u["role"] != "Librarian"]
    weights = [u["activity"] for u in bookers]
    today = now.replace(hour=0, minute=0)
    latest_start = now + timedelta(days=MAX_ADVANCE_DAYS)
    bookings = []

    for offset in range(-days_past, DAYS_FUTURE + 1):
        day = today + timedelta(days=offset)
        day_factor = WEEKEND_FACTOR if day.weekday() >= 5 else 1.0
        slots = [s for room in rooms for s in room_timeline(rng, room, day, day_factor)]
        slots.sort(key=lambda s: (s[0], s[2]["id"]))

        for start, end, room in slots:
            if start > latest_start:   # beyond the advance-booking window
                continue
            # Booked up to 7 days ahead, mostly close to the start, and never
            # later than now.
            min_lead = max(timedelta(minutes=MIN_LEAD_MIN), start - now)
            max_lead = timedelta(days=MAX_ADVANCE_DAYS, minutes=-1)
            lead = min_lead + max(max_lead - min_lead, timedelta()) * rng.random() ** 3
            created_at = (start - lead).replace(second=0, microsecond=0)

            user = pick_creator(rng, bookers, weights, start, end, created_at)
            if user is None:
                continue
            members = pick_members(rng, bookers, weights, user, room, start, end)
            if len(members) + 1 < MIN_GROUP_SIZE:
                continue
            for person in [user] + members:
                person["busy"].setdefault(start.date(), []).append((start, end))
            # Cancelled bookings do not count toward the limits, but counting
            # them here is simpler and still never breaks a limit.
            for key in (start.date(), start.isocalendar()[:2]):
                user["created"][key] = user["created"].get(key, 0) + 1

            r = rng.random()
            outcome = ("cancel" if r < CANCEL_RATE
                       else "noshow" if r < CANCEL_RATE + user["noshow_rate"]
                       else "show")
            cancel_at = created_at + (start - created_at) * rng.random()
            cancel_at = cancel_at.replace(second=0, microsecond=0)
            checkin_at = start + timedelta(minutes=rng.randint(-CHECKIN_OPENS_MIN, NOSHOW_GRACE_MIN - 1))
            checkout_at = None
            if rng.random() < CHECKOUT_RATE:
                checkout_at = end - timedelta(minutes=rng.randint(0, 4))
            purpose = rng.choice(PURPOSES)
            if rng.random() < 0.5:
                purpose += f" - {rng.choice(COURSES)}"
            status = status_at(now, outcome, start, end, cancel_at, checkin_at, checkout_at)

            booking = {
                "id": len(bookings) + 1, "user_id": user["id"], "room_id": room["id"],
                "start": start, "end": end, "purpose": purpose, "created_at": created_at,
                "status": status, "members": [m["id"] for m in members],
                "checkin": None, "penalty": None,
                "log": [(None, "Confirmed", created_at, user["id"])],
            }
            if status in ("CheckedIn", "Completed"):
                person = rng.choice([user] + members)["id"]
                booking["checkin"] = (person, checkin_at, checkout_at if status == "Completed" else None)
                booking["log"].append(("Confirmed", "CheckedIn", checkin_at, person))
                if status == "Completed":   # by check-out, or by the event at the end time
                    booking["log"].append(("CheckedIn", "Completed", checkout_at or end,
                                           person if checkout_at else None))
            elif status == "Cancelled":
                booking["log"].append(("Confirmed", "Cancelled", cancel_at, user["id"]))
                if cancel_at > start - timedelta(minutes=LATE_CANCEL_MIN):
                    booking["penalty"] = ("LateCancel", cancel_at)
            elif status == "NoShow":
                noshow_at = start + timedelta(minutes=NOSHOW_GRACE_MIN)
                booking["log"].append(("Confirmed", "NoShow", noshow_at, None))
                booking["penalty"] = ("NoShow", noshow_at)
            if booking["penalty"]:
                user["penalties"].append(booking["penalty"][1])
                user["bans"] = bans_for(user["penalties"])
            bookings.append(booking)
    return bookings


# --- SQL output ----------------------------------------------------------------

def sql_value(v):
    if v is None:
        return "NULL"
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
        # The empty password_iv is a placeholder: ENCRYPT_PASSWORDS sets the real one.
        "`User`": [(u["id"], u["name"], u["email"], u["password_hash"], "", u["role"], u["status"])
                   for u in users],
        "Room": [(r["id"], r["name"], r["floor"], r["capacity"], r["code"], "Active") for r in rooms],
        "Amenity": list(enumerate(AMENITIES, start=1)),
        "Room_Amenity": room_amenities,
        "Booking": [(b["id"], b["user_id"], b["room_id"], b["start"], b["end"],
                     b["purpose"], b["status"], b["created_at"]) for b in bookings],
        "Booking_Member": [(b["id"], m) for b in bookings for m in b["members"]],
        "CheckIn": [(b["id"], *b["checkin"]) for b in bookings if b["checkin"]],
        "Penalty": [(b["id"], *b["penalty"]) for b in bookings if b["penalty"]],
        "Ban": [(u["id"], start, end, f"{BAN_THRESHOLD} penalties within {BAN_WINDOW_DAYS} days")
                for u in users for start, end in u["bans"]],
        "Booking_Log": sorted(((b["id"], *entry) for b in bookings for entry in b["log"]),
                              key=lambda row: (row[3], row[0])),
    }
    demo_emails = ", ".join(u["email"] for u in users[:3])
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"-- Generated by database/generate_seed.py at {now:%Y-%m-%d %H:%M}.\n"
                "-- Do not edit by hand: change the generator and run it again.\n"
                "-- Dates are relative to that time. Regenerate before a demo (see database/README.md).\n"
                f"-- Demo accounts: {demo_emails}\n\n")
        for table, rows in tables.items():
            f.write(f"-- {table}: {len(rows)} rows\n")
            for statement in insert_statements(table, rows):
                f.write(statement + "\n")
            if table == "`User`":
                f.write(ENCRYPT_PASSWORDS + "\n")


def main():
    parser = argparse.ArgumentParser(description="Generate sample data that obeys the booking rules.")
    parser.add_argument("--days-past", type=int, default=DAYS_PAST, help="days of history")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="the SQL file to write")
    args = parser.parse_args()

    rng = random.Random(RANDOM_SEED)
    now = datetime.now().replace(second=0, microsecond=0)
    users = make_users(rng)
    rooms = make_rooms(rng)
    room_amenities = make_room_amenities(rooms)
    bookings = simulate_bookings(rng, users, rooms, now, args.days_past)
    write_sql(args.output, now, users, rooms, room_amenities, bookings)

    counts = {}
    for b in bookings:
        counts[b["status"]] = counts.get(b["status"], 0) + 1
    print(f"Wrote {args.output}: {len(users)} users, {len(rooms)} rooms, "
          f"{len(room_amenities)} room amenities, {len(bookings)} bookings {counts}, "
          f"{sum(len(u['bans']) for u in users)} bans")


if __name__ == "__main__":
    main()
