# 📚 VinUni Library Study Room Booking System

> COMP3030 – Databases and Database Systems · Final Group Project
> Team: _[Team name TBD]_

---

## 📄 Brief Description

Students at VinUniversity often struggle to find an available study room in the library, especially during exam periods. Rooms may appear "reserved" while sitting empty because the person who booked them never showed up, and there is no easy way to see which rooms are free right now. Library staff also have little data on how rooms are actually used.

The **VinUni Library Study Room Booking System** is a web application backed by a relational database that lets students and staff:

- **search** for study rooms that are free during any time window they choose,
- **book** a room with a flexible start and end time (no fixed slots),
- **check in** when they arrive, so unused bookings are automatically released,
- and lets librarians **manage rooms, enforce booking rules, and analyse usage**.

The system addresses three problems:

1. **No visibility:** users cannot see room availability in real time.
2. **No-shows waste space:** bookings are not tied to actual use.
3. **No usage data:** the library cannot make data-driven decisions about its rooms.

> **Scope:** This project covers **study rooms only**. Individual seat booking is out of scope.

---

## 🎯 Requirements

### User Roles

| Role | Description |
|---|---|
| **Student** | Searches, books, checks in to and cancels study room bookings |
| **Staff / Lecturer** | Same as Student, possibly with extended booking limits |
| **Librarian (Admin)** | Manages rooms and rules, overrides bookings, handles penalties, views reports |

### Functional Requirements

| ID | Requirement |
|---|---|
| FR1 | Users can register, log in and log out; each user has exactly one role. |
| FR2 | Users can search for rooms available within a chosen date and time range, filtered by capacity and amenities. |
| FR3 | Users can create a booking with a **free-form start and end time**, subject to the booking rules. |
| FR4 | Users can add other registered users as members of a group booking. |
| FR5 | Users can view, modify and cancel their upcoming bookings. |
| FR6 | Users can check in to (and check out of) a booking using a room check-in code. |
| FR7 | The system automatically marks a booking as **No-show** if there is no check-in within 10 minutes of the start time (per library policy), and releases the room. |
| FR8 | The system records a penalty for each no-show and automatically bans a user after repeated no-shows. |
| FR9 | Librarians can add, edit and deactivate rooms and amenities. |
| FR10 | Librarians can configure booking rules per room type (e.g. maximum duration, advance booking window) and global settings (e.g. no-show grace period, bookings per day). |
| FR11 | Librarians can view, cancel or override any booking. |
| FR12 | Librarians can view reports: room occupancy by hour/day, most-used rooms, no-show rates and users with the most penalties. |

### Business Rules

Rules are based on the official [VinUni Library Policies for Users](https://policy.vinuni.edu.vn/all-policies/library-policies-for-users/) (Section 3.2, *Using Library Functional Rooms*, and Section 1.2, *Access*). Each rule is labelled with its source:

- 📘 **Official**: stated in the VinUni library policy.
- 🛠️ **Our design**: not in the policy; a decision made by our team to make the system work.

| # | Rule | Source |
|---|---|---|
| 1 | Rooms can be booked **same day or up to 1 week ahead**. | 📘 Official |
| 2 | Maximum **2 hours** per booking. | 📘 Official |
| 3 | Maximum **2 bookings (sessions) per user per day**, counted across all functional rooms combined. | 📘 Official |
| 4 | Rooms are **first come, first served**. | 📘 Official |
| 5 | A booking is **cancelled automatically if the user has not arrived after 10 minutes**. | 📘 Official |
| 6 | Rooms are for **academic use only**; the user states the purpose when booking. | 📘 Official (we record a `purpose` field) |
| 7 | Only users with a **valid VinUni ID** (students, faculty, staff) may use the system. | 📘 Official |
| 8 | A room **cannot have two overlapping active bookings**; `end_time > start_time`; a booking cannot start in the past. | 🛠️ Our design (follows from "first come, first served") |
| 9 | Check-in opens **10 minutes before** the start time (a room code or QR code is used to check in). | 🛠️ Our design |
| 10 | The number of booking members must not exceed the room's capacity. | 🛠️ Our design |
| 11 | Group rooms require a minimum number of members (default to be decided). | 🛠️ Our design |
| 12 | Cancelling less than **30 minutes** before the start time counts as a no-show. | 🛠️ Our design |
| 13 | Each no-show creates a penalty; **3 no-shows within 30 days** result in a **7-day booking ban**. | 🛠️ Our design (the policy only says violations follow the Student Code of Conduct, so librarians can override) |
| 14 | Banned or inactive users cannot create bookings. | 🛠️ Our design |
| 15 | Bookings are only allowed within library opening hours (to be confirmed for the rooms; the main entrance is open 8:00–21:00 on weekdays, and the 24/7 learning space is always open). | 📘 Partly official, 🛠️ our assumption for rooms |

> **Note:** The policy applies the 2-session limit across *all* functional rooms (group rooms, studios, AR/VR room). Our system covers study rooms only, so it can only count bookings made inside our system.

### Non-functional Requirements

| Category | Requirement |
|---|---|
| **Data integrity** | Business rules are enforced at the database level (PK/FK, `CHECK`, `UNIQUE`, triggers, stored procedures), not only in the application. |
| **Consistency & concurrency** | Simultaneous booking requests for the same room and time must never both succeed; booking creation runs inside a transaction with row locking. |
| **Performance** | Availability searches return in under 1 second for a realistic dataset (thousands of bookings), supported by appropriate indexes. |
| **Security** | Passwords are stored hashed; access is role-based; all queries are parameterised to prevent SQL injection. |
| **Auditability** | Every booking status change is logged with a timestamp. |
| **Usability** | A user can complete a booking in 3 steps or fewer through a simple web interface. |
| **Maintainability** | The schema is normalised (at least 3NF), and booking rules live in a table rather than being hard-coded. |

---

## 🧱 Planned Core Entities

| Entity | Key Attributes | Description |
|---|---|---|
| **User** | `user_id` (PK), `full_name`, `email` (UNIQUE), `password_hash`, `role`, `status` | Students, staff and librarians |
| **Room** | `room_id` (PK), `room_name`, `floor`, `capacity`, `room_type`, `checkin_code`, `status` | Bookable study rooms |
| **Amenity** | `amenity_id` (PK), `amenity_name` | e.g. whiteboard, TV screen, power outlets |
| **Room_Amenity** | `room_id` (PK, FK), `amenity_id` (PK, FK) | Junction table: rooms ↔ amenities (M:N) |
| **Booking** | `booking_id` (PK), `user_id` (FK), `room_id` (FK), `start_time`, `end_time`, `purpose`, `status`, `created_at` | Central table; status ∈ {Confirmed, CheckedIn, Completed, Cancelled, NoShow} |
| **Booking_Member** | `booking_id` (PK, FK), `user_id` (PK, FK) | Junction table: group booking members (M:N) |
| **CheckIn** | `checkin_id` (PK), `booking_id` (FK, UNIQUE), `checkin_time`, `checkout_time` | Actual usage of a booking (1:1 with Booking) |
| **Penalty** | `penalty_id` (PK), `user_id` (FK), `booking_id` (FK), `reason`, `created_at` | One record per no-show or late cancellation |
| **Ban** | `ban_id` (PK), `user_id` (FK), `start_date`, `end_date`, `reason` | Created automatically when the penalty limit is reached |
| **Booking_Rule** | `rule_id` (PK), `room_type`, `max_duration_minutes`, `max_advance_days`, `min_members` | Configurable rules per room type |
| **System_Setting** | `setting_key` (PK), `setting_value`, `description` | Global rules that apply to every room, e.g. `max_bookings_per_day` = 2, `noshow_grace_minutes` = 10, `ban_threshold` = 3, `ban_days` = 7 |
| **Booking_Log** | `log_id` (PK), `booking_id` (FK), `old_status`, `new_status`, `changed_at`, `changed_by` | Audit trail of status changes |

### Preliminary ER Overview

```mermaid
erDiagram
    USER ||--o{ BOOKING : makes
    ROOM ||--o{ BOOKING : "is booked in"
    BOOKING ||--o{ BOOKING_MEMBER : includes
    USER ||--o{ BOOKING_MEMBER : "joins as"
    ROOM ||--o{ ROOM_AMENITY : has
    AMENITY ||--o{ ROOM_AMENITY : "provided in"
    BOOKING ||--o| CHECKIN : "is used via"
    BOOKING ||--o{ PENALTY : "may cause"
    USER ||--o{ PENALTY : receives
    USER ||--o{ BAN : "may receive"
    BOOKING ||--o{ BOOKING_LOG : "is tracked by"
```

> This model is preliminary and will be refined and normalised in the design phase.

### Planned Database Features

- **Overlap prevention:** because times are free-form, double bookings are prevented by an overlap check (`new_start < existing_end AND new_end > existing_start`) inside a transaction using `SELECT … FOR UPDATE`, wrapped in a stored procedure `sp_create_booking`.
- **Stored procedures:** `sp_create_booking`, `sp_cancel_booking`, `sp_check_in`.
- **Triggers:** log every booking status change; create a `Ban` when a user reaches the penalty limit.
- **Scheduled event:** a MySQL `EVENT` runs every few minutes to mark no-shows and release rooms.
- **Views:** current room availability, daily occupancy and no-show statistics for reports.
- **Indexes:** a composite index on `Booking(room_id, start_time, end_time)` for availability searches, plus indexes on `Booking(user_id, start_time)` and `Penalty(user_id, created_at)`.

---

## 🔧 Tech Stack

| Layer | Technology |
|---|---|
| Database | **MySQL 8.0** |
| Backend | **Python 3 + Flask** (MySQL connector / PyMySQL) |
| Frontend | **HTML, CSS, Jinja2 templates** (optionally Bootstrap) |
| Tools | MySQL Workbench, Git & GitHub, draw.io / dbdiagram.io (ERD) |

---

## 👥 Team Members and Roles

| Member | Role | Main Responsibilities |
|---|---|---|
| **Dinh Khai Hung** | Project Lead & Database Designer | Coordinates the timeline; requirements analysis; ERD, relational schema and normalisation; DDL scripts and constraints |
| **Le Huy Dung** | Database Developer | Stored procedures, triggers, scheduled events, views and indexes; sample data generation; query performance testing |
| **Nguyen Duy Hieu** | Application Developer | Flask backend (routes, authentication, database connection); HTML frontend; reports page |

All members share responsibility for testing, documentation and the final presentation.

---

## 📅 Project Timeline

> Tentative plan, to be aligned with the official course milestones.

| Phase | Period | Activities | Deliverables |
|---|---|---|---|
| **1. Planning** | Week 1 | Team formation, topic selection, requirements, GitHub setup | This README, public repository |
| **2. Database Design** | Week 2 | ERD, relational schema, normalisation to 3NF, business rule mapping | ERD, schema document |
| **3. Implementation (DB)** | Weeks 3–4 | DDL scripts, constraints, sample data, stored procedures, triggers, events, views, indexes | `schema.sql`, `seed.sql`, `procedures.sql` |
| **4. Implementation (App)** | Weeks 4–5 | Flask backend, HTML pages, connecting the application to the database | Working web application |
| **5. Testing & Optimisation** | Week 6 | Functional tests, concurrency test for double booking, `EXPLAIN` analysis and index tuning | Test report |
| **6. Final Delivery** | Week 7 | Final report, demo and presentation slides | Final report, demo, presentation |

---

## 📁 Planned Repository Structure

```
├── README.md
├── docs/              # ERD, schema design, reports
├── database/
│   ├── schema.sql     # tables and constraints
│   ├── seed.sql       # sample data
│   ├── procedures.sql # stored procedures, triggers, events
│   └── views.sql      # views and indexes
├── app/               # Flask application
│   ├── templates/     # HTML templates
│   ├── static/        # CSS
│   └── app.py
└── requirements.txt
```
