# Database scripts

How to build the local database and load sample data.

| File | What it is |
|---|---|
| `schema.sql` | Tables and constraints. **Currently a draft** of the core tables, written so the seed generator could be tested. Hung owns this file and will check and update it. |
| `seed.sql` | Sample data. **Generated**: do not edit by hand, run `generate_seed.py` instead. |
| `procedures.sql` | Stored procedures, triggers and events (not written yet). |
| `views.sql` | Views and indexes (not written yet). |
| `reset_db.sh` | Drops the database, recreates it and loads the files above in order. |
| `generate_seed.py` | Writes `seed.sql`. |

## Setup (once)

1. Install MySQL 8.0 or later and make sure the `mysql` command works.
2. Copy `.env.example` to `.env` in the repository root and fill in `DB_HOST`, `DB_USER`, `DB_PASSWORD` and `DB_NAME`.
3. Create a virtual environment and install the Python packages:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

## Rebuild the database

```bash
./database/reset_db.sh
```

> ⚠️ This **deletes** the database named by `DB_NAME` and builds it again. Only point it at a local development database.

The script:
- stops at the first SQL error and shows it;
- stops before dropping anything if `schema.sql` is missing;
- skips any other file that does not exist yet, with a warning;
- warns if MySQL's event scheduler is off, because the no-show event will not run without it.

To use a different settings file, set `ENV_FILE`, for example `ENV_FILE=test.env ./database/reset_db.sh`.

## Regenerate the sample data

```bash
.venv/bin/python database/generate_seed.py
./database/reset_db.sh
```

Settings such as the number of users, the date range and the no-show rate are at the top of `generate_seed.py`. Table and column names are in the `COLUMNS` dictionary just below them: update it if `schema.sql` renames anything.

**Demo accounts** (all users share the password `vinuni123`):
`student.demo@vinuni.edu.vn`, `staff.demo@vinuni.edu.vn`, `librarian.demo@vinuni.edu.vn`.

### What the data looks like
- About 300 users (mostly students, some staff, 5 librarians; a few inactive), 20 rooms (2 inactive), 6 amenities.
- About 5,000 bookings: the past 60 days plus the next 7.
- Every booking follows the rules: no overlapping bookings in a room, at most 2 hours, at most 2 bookings per user per day, 08:00–21:00 only, booked at most 7 days ahead, never by an inactive user or a librarian, never in an inactive room.
- Statuses match the time: past bookings are Completed, NoShow or Cancelled; bookings happening now can be CheckedIn; future ones are Confirmed or Cancelled.
- Busier in the afternoon and on weekdays. A few users often do not show up, so the penalty reports have something to show.
- The same random seed is used every time, so everyone gets the same data. Only the dates shift with the day you run it.

## Dates go stale: regenerate before a demo

All dates are relative to the moment `generate_seed.py` runs (the time is written at the top of `seed.sql`). If you load an old `seed.sql`, bookings that were "upcoming" are now in the past but still `Confirmed`. Once the no-show event exists, its first run will mark them all as no-shows and create penalties and bans in bulk.

**Run the generator again before a demo, and whenever the data is more than a day or two old.**

## Load order and its limitation

Files load in this order:

1. `schema.sql`
2. `seed.sql`
3. `procedures.sql`
4. `views.sql`

Sample data goes in **before** the triggers, procedures and events exist, because:
- the triggers will reject bookings that start in the past, which is exactly what historical sample data is;
- the logging trigger would stamp every Booking_Log row with the load time, not the time the change actually happened;
- the ban trigger would hand out bans based on load order, not the timeline.

**The limitation:** nothing in the database checks the sample data, and nothing creates the rows that triggers would normally create. Today `seed.sql` has bookings marked `NoShow` and `Cancelled` with no matching Penalty, Ban, CheckIn or Booking_Log rows, because those tables are not in the draft schema yet.

### How to overcome it in future development

1. **Generate the derived rows in the seed generator (planned next step).** `generate_seed.py` already simulates the library day by day, and it works out when each booking was checked in or cancelled. Extend it to write:
   - CheckIn rows for CheckedIn and Completed bookings;
   - Penalty rows for each no-show and each cancellation less than 30 minutes before the start;
   - Ban rows, worked out in time order (3 penalties in 30 days → a 7-day ban), and skipping banned users when assigning bookings;
   - Booking_Log rows with the simulated timestamps;
   - Booking_Member rows, respecting room capacity and the minimum for group rooms.
2. **Check the sample data after loading.** The triggers never see the sample data, so run checks that should return zero rows: overlapping bookings in a room, users with more than 2 bookings in a day, bookings made during a ban, NoShow bookings with a CheckIn row, and so on. The same queries also test the triggers and procedures later.
3. **If the triggers should run on sample data**, load `procedures.sql` before `seed.sql`, and make the rules that cannot apply to history skip themselves while seeding. For example, `seed.sql` starts with `SET @seeding = 1;` and the trigger checks `IF @seeding IS NULL THEN ... END IF;`. A session variable only lasts for one connection, so the app is never affected. The log trigger would also need to accept a given timestamp.
4. **Or split the file**: keep tables, views and indexes before the seed, and put only triggers and events in a file loaded after it. That needs a new file name and an update to `FILES` in `reset_db.sh`.
