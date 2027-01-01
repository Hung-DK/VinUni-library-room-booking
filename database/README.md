# Database scripts

How to build the local database and load sample data.

| File | What it is |
|---|---|
| `schema.sql` | The 12 tables, their constraints and the default settings (the booking rules). Hung owns this file. |
| `seed.sql` | Sample data. **Generated**: do not edit by hand, run `generate_seed.py` instead. |
| `procedures.sql` | Stored procedures, triggers and the scheduled event. |
| `views.sql` | Indexes and reporting views. |
| `security.sql` | The MySQL accounts and what each one may do. |
| `check_seed.sql` | Checks the loaded sample data against the booking rules. |
| `check_security.py` | Checks what each MySQL account may and may not do. |
| `reset_db.sh` | Drops the database, recreates it and loads the files above in order. |
| `backup.sh` | Writes a backup of the database, or brings one back. |
| `generate_seed.py` | Writes `seed.sql`. |
| `Dockerfile`, `start_online.sh` | MySQL for the [online version](../docs/online.md). They have no use on your own computer. |
| `discussion-rooms.csv` | The library's 19 group discussion rooms: name, floor, people, TV screens, boards. `generate_seed.py` reads it. |

## Setup (once)

"Run the App" in the [main README](../README.md) has all steps, from downloading the code to running the tests. This is the part about the database.

1. Install MySQL 26.7.0 (the `CHECK` constraints need 8.0.16 or later) and make sure the `mysql` command works. On Windows, use Git Bash for all commands here. If it says `mysql: command not found`, add MySQL's `bin` folder to `PATH`, with your version number:
   ```bash
   export PATH="$PATH:/c/Program Files/MySQL/MySQL Server 26.7/bin"
   ```
   This lasts until you close the terminal. Put the line in `~/.bashrc` to keep it.
2. Create a virtual environment and install the Python packages:
   ```bash
   # Windows
   py -3.14 -m venv .venv
   .venv/Scripts/python -m pip install -r requirements.txt

   # macOS / Linux
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` in the repository root and fill in `DB_HOST`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `PASSWORD_KEY` and the four account passwords. `DB_USER` must be allowed to create databases and accounts, for example `root`. To make a key or a password, run this and paste the result into `.env`. Use a different value for each:
   ```bash
   .venv/Scripts/python -c "import secrets; print(secrets.token_hex(32))"   # macOS / Linux: .venv/bin/python
   ```

## Rebuild the database

```bash
./database/reset_db.sh
```

> ⚠️ This **deletes** the database named by `DB_NAME` and builds it again. Only point it at a local development database.

The script:
- stops at the first SQL error and shows it;
- stops before dropping anything if `schema.sql`, `PASSWORD_KEY` or an account password is missing;
- skips any other file that does not exist yet, with a warning;
- warns if MySQL's event scheduler is off, because the no-show event will not run without it.

To use a different settings file, set `ENV_FILE`, for example `ENV_FILE=test.env ./database/reset_db.sh`.

## Back up and restore

```bash
./database/backup.sh                    # writes backups/<database>_<date>_<time>.sql
./database/backup.sh restore <file>     # DELETES the database and loads the backup instead
```

A backup is one SQL file with everything in the database named by `DB_NAME`: the tables with all rows, the views, procedures, functions, triggers and the event. The app can keep running meanwhile: every table is saved as it was at the same moment. `ENV_FILE` works as in `reset_db.sh`.

> ⚠️ `restore` **deletes** the database named by `DB_NAME`. It continues only after you type that name. It stops before deleting anything if the file is missing, empty, incomplete, or not from this script.

- **Keep backups private.** They hold names, email addresses and password hashes. Git ignores `backups/`. On macOS and Linux only you can read the files. On Windows, the rights of the folder count.
- **`PASSWORD_KEY` is not in the backup.** With another key, the restored data is complete, but nobody can log in. Keep the key too, in another place.
- **The four MySQL accounts and their rights are not in the backup**, because they belong to the MySQL server. After a restore of the same database they still work. On another computer, or for another `DB_NAME`, run `reset_db.sh` first: it creates them. Then restore.
- **The event starts again at once.** If the backup is old, it marks the bookings that have started since then as no-shows, with penalties and bans, as with [old sample data](#dates-go-stale-regenerate-before-a-demo). With our sample data and a backup from 3 days ago, that is 208 penalties and 32 bans.
- A backup from macOS or Windows does not work on Linux. MySQL writes some table names in small letters there, and on Linux `booking` and `Booking` are two tables.

## Password encryption

Passwords are protected twice. The app turns a password into a scrypt hash, and MySQL encrypts that hash with AES-256 before storing it. Someone who copies only the database cannot even start guessing passwords.

- The key is `PASSWORD_KEY` in `.env`. It is never stored in the database or in Git.
- Each user has a random `password_iv`, so two users with the same password have different values in `password_hash`.
- `seed.sql` holds the plain scrypt hash of the demo password and encrypts it while loading. Load it with `reset_db.sh`, which sets the key: on its own, it stops with an error.
- If you change `PASSWORD_KEY`, rebuild the database. The stored hashes cannot be read with a different key.
- Each team member can use their own key, because everyone has their own local database.

## MySQL accounts

`security.sql` creates four accounts. The app connects with the one that fits the logged-in user, and never as `DB_USER`, which is for setup only.

| Account | Password in `.env` | Used for | May do |
|---|---|---|---|
| `lib_admin` | `DB_ADMIN_PASSWORD` | Maintenance | Everything, on this database only |
| `lib_member` | `DB_MEMBER_PASSWORD` | Login, registration, students and staff | Run the login, registration, search, booking and check-in procedures, and count the bookings of a user. Read bookings, bans, settings, amenities, rooms without `checkin_code`, and users without the password columns. Cannot change any table directly |
| `lib_librarian` | `DB_LIBRARIAN_PASSWORD` | Logged-in librarians | Modify and cancel bookings and lift bans through the procedures. Read every table, except the password columns. Change rooms and amenities, setting values, and users' role and status |
| `lib_report` | `DB_REPORT_PASSWORD` | Reports page | Read the six reporting views, and nothing else |

- Each account gets its rights from a MySQL role, for example `role_lib_member`.
- The accounts can only connect from `localhost`, the computer MySQL runs on. Only the [online version](../docs/online.md) sets `DB_ACCOUNT_HOST=%`, because the app runs on another computer there.
- If you add a procedure or view that the app uses, also grant it in `security.sql`. Otherwise the app gets error 1370 (procedure) or 1142 (view).
- After changing a view or procedure, load it with `reset_db.sh`, not as `lib_admin`. A view uses the rights of the account that created it, and a view created by `lib_admin` fails with error 1356.
- Accounts belong to the whole MySQL server, so rebuilding or dropping a database does not remove them. To change a password, edit `.env` and run `reset_db.sh`.
- Running `security.sql` again adds rights but never takes any away. If you delete a `GRANT` from it, drop the role first (for example `DROP ROLE role_lib_member;`), then rebuild every database that uses it.

To check the accounts, run this after `reset_db.sh`. Every line should start with `PASS`. It changes nothing in the database.

```bash
.venv/Scripts/python database/check_security.py   # macOS / Linux: .venv/bin/python
```

## Stored procedures

The application changes bookings only through these, and uses them to search for rooms and to register and log in users. Each booking procedure runs in its own transaction, so do not call it inside another.

| Procedure | Parameters | Returns |
|---|---|---|
| `sp_search_rooms` | start, end, people, amenities | Free rooms: `room_id`, `room_name`, `floor`, `capacity`, `amenities` |
| `sp_create_booking` | user, room, start, end, purpose, members | `booking_id` |
| `sp_modify_booking` | acting user, booking, room, start, end, purpose, members | |
| `sp_cancel_booking` | acting user, booking | |
| `sp_leave_booking` | member, booking | |
| `sp_check_in` | user, room's `checkin_code` | `booking_id` |
| `sp_check_out` | user, room's `checkin_code` | `booking_id` |
| `sp_set_booking_status` | librarian, booking, new status | |
| `sp_lift_ban` | librarian, user | |
| `sp_register_user` | name, email, scrypt hash, `PASSWORD_KEY` | `user_id` |
| `sp_get_login` | email, `PASSWORD_KEY` | `user_id`, `full_name`, `role`, `status`, `password_hash` |
| `sp_set_password` | acting user, user, scrypt hash, `PASSWORD_KEY` | |

- *Members* is a JSON array with the ids of the other people, for example `'[12, 57]'`. Do not include the creator.
- *Amenities* is a JSON array of amenity ids, for example `'[1, 3]'`. The rooms found have all of them. Use `'[]'` for any room.
- The *acting user* is the creator or a librarian.
- Less than 30 minutes (`late_cancel_minutes`) before the start, `sp_modify_booking` refuses a later start if the acting user is the creator. Otherwise a student could move a booking to another day and cancel it there without a penalty. A librarian can still move it.
- `sp_leave_booking` takes a member out of an upcoming booking. It raises error 1644 if the group would then be too small, because a booking never breaks its own rules.
- `sp_set_password` is for the user, or for a librarian who helps somebody that forgot the password. The app checks the old password first, because only the app can compare it with the hash.
- `sp_set_booking_status` lets a librarian correct a status, for example if a group was there but forgot to check in. The function `fn_next_statuses` says which statuses are possible now: *Confirmed* only before the start, *CheckedIn* from 10 minutes before the start until the end, *Completed* and *Cancelled* after the start, *NoShow* after the 10 minutes. *NoShow* gives the creator a penalty, and any other status takes the booking's penalty back. A ban that has already begun stays. If another group has the room at that time, it raises error 1644.
- `sp_lift_ban` ends the user's current ban now. It raises error 1644 if the user is not banned, or if the first id is not an active librarian.
- `sp_search_rooms` and the booking procedures check the time with the same procedure, `sp_check_booking_time`. The functions `fn_open_time` and `fn_close_time` tell it when the library opens and closes on that day, because weekends have their own hours.
- The booking procedures and the booking page count a user's bookings with the same function, `fn_bookings_made` (user, first day, number of days, booking to leave out), so the page always agrees with the daily and weekly limits. Cancelled bookings do not count.
- A broken rule raises error 1644 (SQLSTATE 45000) with a message that can be shown to the user. Times that are not on a 15-minute mark, an end before the start, or a blank purpose raise error 3819 from the `CHECK` constraints.
- `sp_register_user` always creates an active Student. An email that is already registered raises error 1644, and one outside `@vinuni.edu.vn` raises error 3819.
- `sp_get_login` returns no row for an unknown email. With the wrong key, `password_hash` is NULL or unreadable: treat it as a failed login. It does not check the password or the status, so the app must check the password and refuse inactive users.
- `ev_close_expired_bookings` runs every minute. It marks no-shows and completes bookings that have ended. To run it by hand: `CALL sp_close_expired_bookings();`

## Who changed what

Triggers in `procedures.sql` write two logs, so a change is logged no matter which page or program makes it.

| Table | One row for | Who did it (`changed_by`) |
|---|---|---|
| `Booking_Log` | Each new status of a booking, and each change of its room or time. `details` says from what to what. `sp_leave_booking` adds a row if a member leaves | `@booking_actor`, set by the booking procedures. NULL: the scheduled event |
| `Admin_Log` | Each new role, status or password of a user, and each new value of a setting | `@actor`, set by `transaction()` in `app/db.py`. NULL: changed without the app |

- For a password, `Admin_Log` only has the words "Old password" and "New password", never the hash.
- A new procedure that changes a user or a setting has to set `@actor` first, and back to NULL at the end, also after an error.
- Both variables belong to one connection, so two users never mix.

## Regenerate the sample data

```bash
.venv/Scripts/python database/generate_seed.py   # macOS / Linux: .venv/bin/python
./database/reset_db.sh
```

Settings such as the number of users, the date range and the no-show rate are at the top of `generate_seed.py`. To change the rooms, edit `discussion-rooms.csv` and run both commands again. Table and column names are in the `COLUMNS` dictionary just below them: update it if `schema.sql` renames anything.

**Demo accounts** (all users share the password `vinuni123`):
`student.demo@vinuni.edu.vn`, `staff.demo@vinuni.edu.vn`, `librarian.demo@vinuni.edu.vn`.

### What the data looks like
- 300 users (mostly students, some staff, 5 librarians; a few inactive), all invented.
- 19 rooms, the real group discussion rooms of the library: 13 on floor 1 and 6 on floor 2, for 3 to 10 people. Each has a TV screen and a whiteboard. A107 and A113 have two boards, so they also have the amenity "Second whiteboard".
- About 5,000 bookings: the past 60 days plus the next 7.
- Every booking follows the rules: no overlapping bookings in a room, at most 2 hours, at most 2 bookings per user per day and 4 per week (Monday to Sunday), only while the library is open (08:00–21:00, on weekends 09:00–17:00), on 15-minute marks, booked at most 7 days ahead, never by a banned user, an inactive user or a librarian.
- Statuses match the time: past bookings are Completed, NoShow or Cancelled; bookings happening now can be CheckedIn; future ones are Confirmed or Cancelled.
- Every booking has a creator and at least one member, and fits the room.
- Check-ins, penalties, bans and log rows come from the same simulation, so they match the booking statuses.
- Busier in the afternoon and on weekdays. A few users often do not show up, so the penalty reports have something to show.
- The same random seed is used every time, so everyone gets the same data. Only the dates shift with the day you run it.

## Dates go stale: regenerate before a demo

All dates are relative to the moment `generate_seed.py` runs (the time is written at the top of `seed.sql`). If you load an old `seed.sql`, bookings that were "upcoming" are now in the past but still `Confirmed`. The first run of the no-show event will mark them all as no-shows and create penalties and bans in bulk.

**Run the generator again before a demo, and whenever the data is more than a day or two old.**

## Load order and its limitation

Files load in this order:

1. `schema.sql`
2. `seed.sql`
3. `procedures.sql`
4. `views.sql`
5. `security.sql`, last because it can only grant rights on tables, procedures and views that already exist

Sample data goes in **before** the triggers, procedures and events exist, because:
- the logging trigger would stamp every Booking_Log row with the load time, not the time the change actually happened;
- the ban trigger would hand out bans based on load order, not the timeline.

**The limitation:** the database does not check the sample data as it loads. So `generate_seed.py` writes the rows that triggers would normally create (Penalty, Ban, Booking_Log), and `check_seed.sql` checks the result.

## Check the sample data

Run this after `reset_db.sh`. Every line should show 0 problems.

```bash
mysql -u <user> -p -t <database> < database/check_seed.sql
```

It covers overlaps, limits, opening hours, group sizes, bans, check-ins, penalties and the log. The rule values come from `System_Setting`, so if you change a setting there, change the matching constant in `generate_seed.py` too.

## If the triggers should run on sample data

Load `procedures.sql` before `seed.sql`, and make the rules that cannot apply to history skip themselves while seeding. For example, `seed.sql` starts with `SET @seeding = 1;` and the trigger checks `IF @seeding IS NULL THEN ... END IF;`. A session variable only lasts for one connection, so the app is never affected.
