# 📚 VinUni Library Study Room Booking System

> COMP3030 – Databases and Database Systems · Final Group Project
> Team: Tam Thái Tử

---

## 📄 Brief Description

Students at VinUniversity often struggle to find an available study room in the library, especially during exam periods. Rooms may appear "reserved" while sitting empty because the person who booked them never showed up, and there is no easy way to see which rooms are free right now. Library staff also have little data on how rooms are actually used.

The **VinUni Library Study Room Booking System** is a web application backed by a relational database that lets students and staff:

- **search** for study rooms that are free during any time window they choose,
- **book** a room with a flexible start and end time, in 15-minute steps,
- **check in** when they arrive, so unused bookings are automatically released,
- and lets librarians **manage rooms, enforce booking rules, and analyse usage**.

The system addresses three problems:

1. **No visibility:** users cannot see room availability in real time.
2. **No-shows waste space:** bookings are not tied to actual use.
3. **No usage data:** the library cannot make data-driven decisions about its rooms.

> **Scope:** This project covers **study rooms only**. Individual seat booking is out of scope. The sample data uses the library's 19 real group discussion rooms; its users and bookings are invented.

---

## 🎯 Requirements

### User Roles

| Role | Description |
|---|---|
| **Student** | Searches, books, checks in to and cancels study room bookings |
| **Staff / Lecturer** | Same as Student |
| **Librarian (Admin)** | Manages rooms and settings, changes or cancels bookings and corrects their status, handles penalties, views reports |

### Functional Requirements

| ID | Requirement |
|---|---|
| FR1 | Users can register, log in, log out and change their password; each user has exactly one role. A librarian can give a new password to somebody who forgot the old one. |
| FR2 | Users can search for rooms available within a chosen date and time range, filtered by capacity and amenities. |
| FR3 | Users can create a booking with a **start and end time on 15-minute marks**, subject to the booking rules. |
| FR4 | Users can add other registered users as members of a group booking. |
| FR5 | Users can view, modify and cancel their upcoming bookings. Members can leave a booking. |
| FR6 | The creator or any member can check in to (and check out of) a booking by scanning the room's QR code. Each room has one code. |
| FR7 | The system automatically marks a booking as **No-show** if there is no check-in within 10 minutes of the start time (per library policy), and releases the room. |
| FR8 | The system records a penalty for each no-show or late cancellation and automatically bans a user after repeated penalties. |
| FR9 | Librarians can add, edit, deactivate, search, filter and sort rooms, and manage amenities. |
| FR10 | Librarians can change the booking rules, which are stored as settings (e.g. maximum duration, advance booking window, no-show grace period, bookings per day). |
| FR11 | Librarians can view, change or cancel any booking, and correct its status. |
| FR12 | Librarians can view reports: room occupancy by hour/day, most-used rooms, no-show rates and users with the most penalties. |

### Business Rules

Rules are based on the official [VinUni Library Policies for Users](https://policy.vinuni.edu.vn/all-policies/library-policies-for-users/) (Section 3.2, *Using Library Functional Rooms*, and Section 1.2, *Access*) and the library's [room booking page](https://library.vinuni.edu.vn/room-booking/). Each rule is labelled with its source:

- 📘 **Official**: stated in the VinUni library policy or on its room booking page.
- 🛠️ **Our design**: not in the policy; a decision made by our team to make the system work.

| # | Rule | Source | Enforced by |
|---|---|---|---|
| 1 | Rooms can be booked **same day or up to 7 days ahead**. | 📘 Official | Procedure, using `System_Setting` |
| 2 | Maximum **2 hours** per booking. | 📘 Official | Procedure, using `System_Setting` |
| 3 | Maximum **2 bookings (sessions) per user per day and 4 per week** (Monday to Sunday), counted across all rooms combined. Cancelled bookings do not count; no-shows do. | 📘 Official | Procedure, using `System_Setting` |
| 4 | Rooms are **first come, first served**: a room cannot have two overlapping active bookings. | 📘 Official | Procedure with row locks |
| 5 | A booking is **released as a no-show if nobody has checked in 10 minutes after the start**. | 📘 Official | Scheduled event |
| 6 | Bookings start and end on **15-minute marks**. | 🛠️ Our design | Two `CHECK` constraints |
| 7 | Only users with a **valid VinUni ID** (students, faculty, staff) may use the system. | 📘 Official | `CHECK` (a VinUni address) and `UNIQUE` on `email` |
| 8 | A booking needs **at least 2 people**, including the creator. | 📘 Official | Procedure, using `System_Setting` |
| 9 | The end is after the start, on the same day. | 🛠️ Our design | Two `CHECK` constraints |
| 10 | A booking cannot start in the past. | 🛠️ Our design | Procedure |
| 11 | The group, including the creator, must not exceed the room's capacity. | 🛠️ Our design | Procedure |
| 12 | **Only the creator** uses booking quota and receives penalties. Joining someone else's booking does not count toward a user's limits. | 🛠️ Our design | Procedure; `Penalty` refers only to the booking |
| 13 | Check-in opens **10 minutes before** the start time. The creator or any member scans the room's QR code. | 🛠️ Our design | Procedure; `UNIQUE` on `CheckIn.booking_id` |
| 14 | Cancelling less than **30 minutes** before the start time earns a penalty, like a no-show. In this time, the creator also cannot move the booking to a later start, because that would avoid the penalty. | 🛠️ Our design | Procedure; `UNIQUE` on `Penalty.booking_id` |
| 15 | **3 penalties within 30 days** result in a **7-day booking ban**. Penalties from before a ban ends do not count toward the next ban. | 🛠️ Our design (the policy only says violations follow the Student Code of Conduct, so librarians can override) | Trigger on `Penalty` |
| 16 | Only active students and staff can create bookings, and only in active rooms. Librarians cannot book rooms for themselves. Banned or inactive users cannot create bookings, but can still be members of someone else's booking. | 🛠️ Our design | Procedure |
| 17 | Bookings are only allowed while the library is open: **8:00 to 21:00** from Monday to Friday, and **9:00 to 17:00** on Saturday and Sunday. The policy has the hours of the main entrance on weekdays, and the library's [opening hours](https://library.vinuni.edu.vn/about-us/hours-and-access/) those of the weekend. The 24/7 learning space is always open. | 📘 Partly official, 🛠️ our assumption for rooms | Procedure, using `System_Setting` |

> **Usage policy (📘 Official):** Rooms are for academic use only. The system cannot verify this, so it is not a numbered rule. Users must state a purpose when booking, and librarians can review bookings and cancel any that break the policy.

> **Note:** The policy applies the 2-session limit across *all* functional rooms (group rooms, studios, AR/VR room). Our system covers study rooms only, so it can only count bookings made inside our system.

### Non-functional Requirements

| Category | Requirement |
|---|---|
| **Data integrity** | Business rules are enforced at the database level (PK/FK, `CHECK`, `UNIQUE`, triggers, stored procedures), not only in the application. |
| **Consistency & concurrency** | Simultaneous booking requests for the same room and time must never both succeed; booking creation runs inside a transaction with row locking. |
| **Performance** | Availability searches return in under 1 second for a realistic dataset (thousands of bookings), supported by appropriate indexes. |
| **Security** | Passwords are stored hashed, and the hashes are encrypted; access is role-based; all queries are parameterised to prevent SQL injection; after 5 wrong passwords a user has to wait a minute. |
| **Auditability** | Triggers log who changed what and when: the status, room and time of a booking, the role, status and password of a user, and every setting. |
| **Usability** | A user can complete a booking in 3 steps or fewer through a simple web interface. |
| **Maintainability** | The schema is normalised (at least 3NF), and booking rules live in the `System_Setting` table rather than being hard-coded. |

---

## 🧱 Core Entities

| Entity | Key Attributes | Description |
|---|---|---|
| **User** | `user_id` (PK), `full_name`, `email` (UNIQUE), `password_hash` (encrypted), `password_iv`, `role`, `status` | Students, staff and librarians |
| **Room** | `room_id` (PK), `room_name`, `floor`, `capacity`, `checkin_code` (UNIQUE), `status` | Bookable study rooms, for groups of 2 or more |
| **Amenity** | `amenity_id` (PK), `amenity_name` | e.g. TV screen, whiteboard, second whiteboard |
| **Room_Amenity** | `room_id` (PK, FK), `amenity_id` (PK, FK) | Junction table: rooms ↔ amenities (M:N) |
| **Booking** | `booking_id` (PK), `user_id` (FK), `room_id` (FK), `start_time`, `end_time`, `purpose`, `status`, `created_at` | Central table; status ∈ {Confirmed, CheckedIn, Completed, Cancelled, NoShow} |
| **Booking_Member** | `booking_id` (PK, FK), `user_id` (PK, FK) | Junction table: the other people in a booking, not the creator (M:N) |
| **CheckIn** | `checkin_id` (PK), `booking_id` (FK, UNIQUE), `checked_in_by` (FK), `checkin_time`, `checkout_time` | Actual usage of a booking (1:1 with Booking) |
| **Penalty** | `penalty_id` (PK), `booking_id` (FK, UNIQUE), `reason`, `created_at` | One record per no-show or late cancellation. The penalised user is the booking's creator |
| **Ban** | `ban_id` (PK), `user_id` (FK), `start_date`, `end_date`, `reason` | Created automatically when the penalty limit is reached |
| **System_Setting** | `setting_key` (PK), `setting_value`, `description` | Booking rules, e.g. `max_duration_minutes` = 120, `max_bookings_per_day` = 2, `noshow_grace_minutes` = 10, `ban_threshold` = 3, `ban_days` = 7 |
| **Booking_Log** | `log_id` (PK), `booking_id` (FK), `old_status`, `new_status`, `changed_at`, `changed_by` (FK), `details` | Audit trail of bookings: each new status, and each change of the room or time (in `details`) |
| **Admin_Log** | `log_id` (PK), `changed_at`, `changed_by` (FK), `user_id` (FK), `setting_key` (FK), `old_value`, `new_value` | Audit trail of users (role, status, password) and settings. Each row is about one user or one setting |

### Entity-Relationship Diagram

![Entity-relationship diagram in Crow's Foot notation](docs/erd.png)

### Database Features

Every procedure is described in [database/README.md](database/README.md#stored-procedures).

- **Overlap prevention:** because times are flexible, double bookings are prevented by an overlap check (`new_start < existing_end AND new_end > existing_start`) inside a transaction. The stored procedure `sp_create_booking` first locks the user's row and then the room's row with `SELECT … FOR UPDATE`.
- **Stored procedures:** the app changes bookings only through `sp_create_booking`, `sp_modify_booking`, `sp_cancel_booking`, `sp_leave_booking`, `sp_check_in`, `sp_check_out` and `sp_set_booking_status`. `sp_search_rooms` finds free rooms, `sp_register_user`, `sp_get_login` and `sp_set_password` are for accounts, and `sp_lift_ban` ends a ban early.
- **Triggers:** log every change of a booking's status, room or time, of a user and of a setting; create a `Ban` when a user reaches the penalty limit, counting only penalties since their last ban ended.
- **Scheduled event:** a MySQL `EVENT` runs every minute to mark no-shows, release their rooms and complete bookings that have ended.
- **Views:** current room status; opening minutes of each room; daily, hourly, monthly and yearly usage; penalties per user.
- **Indexes:** `Booking(room_id, start_time, end_time)` for the overlap check, `Booking(user_id, start_time)` for the limits, `Booking(status, start_time)` for the no-show event and the room search, `Ban(user_id, end_date)` and `Booking_Log(booking_id, changed_at)`.

---

## 🔧 Tech Stack

| Layer | Technology |
|---|---|
| Database | **MySQL 26.7.0** |
| Backend | **Python 3 + Flask** (`mysql-connector-python`) |
| Frontend | **HTML, CSS, Jinja2 templates**, Bootstrap 5 (CSS only), plain JavaScript, Chart.js for the reports |
| Online version | Railway, Docker, waitress |
| Tools | MySQL Workbench 26.7.0, Git & GitHub |

---

## ▶️ Run the App

These steps start from a computer without any part of the project. You need:

- **MySQL Server 26.7.0**, running on your computer, and the name and password of an account that may create databases and users, such as `root`
- **Python 3.14** and **Git** (on Windows, Git also installs **Git Bash**)
- an internet connection, to download the code and the Python packages

The commands are for **Git Bash on Windows**, where we tested them. Run all of them in the same window. On **macOS**, use the Terminal and change three things:

| Step | Instead of | Write |
|---|---|---|
| 1 | `/c/Program Files/MySQL/MySQL Server 26.7/bin` | `/usr/local/mysql/bin` |
| 2 | `py -3.14` | `python3` |
| All | `.venv/Scripts/python` | `.venv/bin/python` |

### Step 1: Download the code and find MySQL

```bash
git clone https://github.com/Hung-DK/VinUni-library-room-booking.git
cd VinUni-library-room-booking
export PATH="$PATH:/c/Program Files/MySQL/MySQL Server 26.7/bin"
mysql --version
```

The last command must show version 26.7.0. If it says "command not found", correct the folder in the line above it. The `export` line lasts until you close the window, so run it again in a new one.

### Step 2: Install the Python packages

```bash
py -3.14 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
```

### Step 3: Create the settings file

Copy the example file, and print six random values:

```bash
cp .env.example .env
.venv/Scripts/python -c "import secrets; [print(secrets.token_hex(32)) for _ in range(6)]"
```

Open `.env` in a text editor, fill it in like this, and save it:

| Setting | What to write |
|---|---|
| `DB_HOST`, `DB_NAME` | Leave them as they are |
| `DB_USER`, `DB_PASSWORD` | Your own MySQL account, for example `root` and its password |
| `SECRET_KEY`, `PASSWORD_KEY`, `DB_ADMIN_PASSWORD`, `DB_MEMBER_PASSWORD`, `DB_LIBRARIAN_PASSWORD`, `DB_REPORT_PASSWORD` | One of the six random values for each |

`.env` holds your passwords. Git ignores it, so it is never committed.

### Step 4: Build the database

> ⚠️ If you already have a database named `library_room_booking`, this **deletes it first**.

```bash
./database/reset_db.sh
```

The script creates the tables, sample data, procedures, views and MySQL accounts, and ends with "Done."

### Step 5: Start the app

```bash
.venv/Scripts/python run.py
```

Open http://localhost:5001 and log in with one of the demo accounts. All of them have the password `vinuni123`:

| Role | Email |
|---|---|
| Student | `student.demo@vinuni.edu.vn` |
| Staff | `staff.demo@vinuni.edu.vn` |
| Librarian | `librarian.demo@vinuni.edu.vn` |

Press Ctrl+C in Git Bash to stop the app.

### Step 6: Run the tests (optional)

The tests use a second database, `library_test`. The first line makes its settings file. The next three build it with fresh dates and then restore our sample data file. The last two run the tests, and check what each MySQL account may do:

```bash
sed 's/^DB_NAME=.*/DB_NAME=library_test/' .env > test.env
.venv/Scripts/python database/generate_seed.py
ENV_FILE=test.env ./database/reset_db.sh
git restore database/seed.sql
.venv/Scripts/python -m pytest
ENV_FILE=test.env .venv/Scripts/python database/check_security.py
```

All tests and all permission checks should pass. The tests take about a minute. A few of them skip themselves late in the evening.

### Step 7: Repeat the performance test (optional)

```bash
.venv/Scripts/python database/benchmark.py
.venv/Scripts/python database/benchmark.py --drop
```

The first command builds two databases with about 51,000 bookings, one without and one with our indexes, and prints how long the main queries take. This takes 2 to 3 minutes. Close other programs first, because they make the times less reliable. The second command deletes the two databases.

### Before a demo: refresh the sample data

The dates in the sample data are fixed, so after a few days there are no upcoming bookings left. These two commands make new data around the current time:

```bash
.venv/Scripts/python database/generate_seed.py
./database/reset_db.sh
```

> ⚠️ This deletes everything that you entered in the app.

### More details

You do not need these files for the steps above:

- [database/README.md](database/README.md): every stored procedure, the MySQL accounts, backups, and how the sample data is made
- [docs/test-results.md](docs/test-results.md): which test proves which business rule
- [docs/performance.md](docs/performance.md): how we measured the indexes, and the results
- [docs/online.md](docs/online.md): how the online version works, and how to update it

---

## 👥 Team Members and Roles

| Member | Role | Main Responsibilities |
|---|---|---|
| **Dinh Khai Hung** | Project Lead & Database Designer | Coordinates the timeline; requirements analysis; ERD, relational schema and normalisation; DDL scripts and constraints; security (password encryption, MySQL accounts, permission checks) |
| **Le Huy Dung** | Database Developer | Stored procedures, triggers, scheduled events, views and indexes; sample data generation; query performance testing |
| **Nguyen Duy Hieu** | Application Developer | Flask backend (routes, authentication, database connection); HTML frontend; reports page |

All members share responsibility for testing, documentation and the final presentation.

---

## 📅 Project Timeline

![Gantt chart, 7 December 2026 to 11 January 2027](docs/gantt.png)

| Activity | Deliverables | Due |
|---|---|---|
| **Team registration and topic** | README, public repository | 13 Dec |
| **Peer review** | Reviews of other teams' proposals | 18 Dec |
| **1. Conceptual & logical design** | Requirements, ERD, 3NF, DDL, design document | 28 Dec |
| **2. Physical implementation** | Schema, sample data, views, indexes, procedures, triggers, event, security | 28 Dec |
| **Web application** | Flask pages and reports | 30 Dec |
| **3. Verification & validation** | Rule, concurrency, security and end-to-end tests | 31 Dec to 1 Jan |
| **4. Performance testing** | Execution plans before and after indexing | 31 Dec |
| **5. Final submission** | PDF report, PDF slides, code on GitHub | 1 Jan |
| **Final presentation** | Demo and Q&A | 11 Jan |

---

## 📁 Repository Structure

```
├── README.md
├── LICENSE
├── run.py                # starts the app
├── online.py             # starts the app online
├── Dockerfile            # the app for the online version
├── deploy.sh             # puts the last commit of main online (Railway)
├── requirements.txt
├── .env.example          # copy to .env and fill in
├── docs/                 # ERD, test results, performance, online version, notes for the report
├── report/               # the final report (PDF and Word)
├── database/
│   ├── schema.sql        # tables and constraints
│   ├── discussion-rooms.csv # the library's rooms
│   ├── generate_seed.py  # reads the rooms and writes seed.sql
│   ├── seed.sql          # sample data (generated)
│   ├── procedures.sql    # stored procedures, triggers, event
│   ├── views.sql         # views and indexes
│   ├── security.sql      # MySQL accounts and what each one may do
│   ├── reset_db.sh       # rebuilds the database from these files
│   ├── backup.sh         # writes a backup of the database, or brings one back
│   ├── Dockerfile        # MySQL for the online version
│   ├── start_online.sh   # starts MySQL online, and rebuilds the database after new SQL files
│   ├── check_seed.sql    # checks the sample data against the rules
│   ├── check_security.py # checks what each account may do
│   └── benchmark.py      # measures the main queries without and with our indexes
├── app/                  # Flask application
│   ├── __init__.py       # settings, security headers, error pages
│   ├── db.py             # the only file that connects to MySQL
│   ├── auth.py           # register, log in, change the password, who may open a page
│   ├── home.py           # which rooms are free now, and the calendar of all rooms
│   ├── rooms.py          # the day bars and the week calendar
│   ├── bookings.py       # search, book, edit, cancel, leave, check in
│   ├── ics.py            # a booking as a calendar file
│   ├── admin.py          # librarian pages
│   ├── reports.py        # reports page
│   ├── templates/        # HTML templates
│   └── static/           # CSS, JavaScript, icons and pictures
└── tests/                # tests of the app, run with pytest
```
