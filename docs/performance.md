# Performance: what the indexes do

`database/views.sql` adds five indexes. This page compares the same large database without them ("before") and with them ("after"), on the queries that the project really runs.

All tables here are from 30 December 2026, except in one section: because of these results, we [changed the room search](#changed-on-31-december-the-room-search-uses-the-index) the day after.

**In short**
- Four of the five main queries are faster: the overlap check about 10 times, and room search, the no-show event and the daily report about 3 times. "My bookings" is not faster.
- `idx_booking_room_time` and `idx_booking_status_time` help most. `idx_booking_user_time` helps the check of the booking limits. We measured no benefit from `idx_ban_user_end` and `idx_log_booking_time`.
- The price: inserting bookings takes about 20% longer, and the indexes on `Booking`, without the primary key, take 50% more space.
- "Before" is not a database without indexes. MySQL creates an index for every foreign key by itself, so before, only the no-show event scans the whole `Booking` table. The daily report also reads every booking, but room by room through an index.
- Since 31 December, the room search has a hint and uses an index too. That makes it another [13 to 16 times faster](#changed-on-31-december-the-room-search-uses-the-index).

## How we measured

| | |
|---|---|
| Computer | Apple M1, 8 cores, 8 GB of memory, macOS 27.3 |
| MySQL | 26.7.0, on the same computer, with a buffer pool of 128 MB |
| Measured at | 2026-12-30 11:57 |

- **Data.** `generate_seed.py --days-past 700` writes one file, and both databases load it. `check_seed.sql` finds 0 problems in its 16 checks.
- **Before and after.** Both load `schema.sql`, the data, `procedures.sql` and `views.sql`. For "before", the script leaves out the five `CREATE INDEX` statements. We do not drop the indexes instead, because MySQL can refuse that with error 1553 when a foreign key needs the index.
- **Queries.** The script reads each `SELECT` from the project's code and only replaces the variables with values. We measure the `SELECT` and not the procedure, because `EXPLAIN ANALYZE` cannot look inside a `CALL`.
- **Same conditions.** Both databases get the same values. `NOW()` is fixed at 2026-12-30 12:25:00 (+07:00), and the scheduled event is off. The script stops if the two databases return different rows.
- **Times.** Each query runs 5 times to warm up, and then 20 times in each database, in turns. The time is what a Python client waits for all rows. The tables show the median, with the fastest and the slowest run in brackets.
- **Rows read** is the sum of MySQL's `Handler_read` counters: every row or index entry that MySQL asks the storage engine for, also in small tables and temporary tables.

Rows in each database:

| Table | Rows |
|---|---:|
| Booking_Log | 156,806 |
| Booking_Member | 133,807 |
| Booking | 55,253 |
| CheckIn | 46,838 |
| Penalty | 4,743 |
| Ban | 703 |
| User | 300 |
| Room_Amenity | 40 |
| Room | 19 |
| System_Setting | 13 |
| Amenity | 3 |

Values used:

| Value | Used for |
|---|---|
| Room 1 | The room with the most bookings |
| User 107 | The user who created the most bookings |
| 2026-12-31 14:00:00 to 15:00:00 | The time to book: the next day, a popular hour |
| 4 people, amenities `[1, 2]` | Room search: TV screen and whiteboard |
| 2026-11-30 to 2026-12-29 | The 30 days of the report |
| Booking 54707 | Booking history: the newest completed booking |

## Results: the five main queries

| Query | Rows read before | Rows read after | Before, ms | After, ms | Index used after |
|---|---:|---:|---:|---:|---|
| Overlap check | 3,389 | 3 | 2.80 (2.67–3.20) | 0.27 (0.23–0.49) | `idx_booking_room_time` |
| Room search | 43,034 | 55,432 | 29.31 (28.71–31.55) | 10.37 (10.10–11.02) | None: full scan of `Booking` ([changed since](#changed-on-31-december-the-room-search-uses-the-index)) |
| My bookings | 34,331 | 34,331 | 30.97 (29.27–32.96) | 30.69 (29.27–36.25) | `idx_booking_user_time`, no benefit |
| No-show event | 55,784 | 1,068 | 16.10 (15.82–16.74) | 4.69 (4.48–5.36) | `idx_booking_status_time` |
| Daily report | 59,475 | 6,617 | 40.71 (39.88–44.75) | 11.95 (11.53–38.90) | `idx_booking_room_time` |

The complete queries and plans are in [performance/plans.md](performance/plans.md), and every single time is in [performance/results.json](performance/results.json). The plans below are shortened.

### 1. Overlap check (`sp_check_booking_rules`)

```
before  Index range scan on Booking using fk_booking_room
        over (room_id = 1 ...)                                              rows=3386
after   Index range scan on Booking using idx_booking_room_time
        over (room_id = 1 AND '2026-12-31 00:00:00' <= start_time <= '2026-12-31 15:00:00' ...)   rows=1
```

Before, MySQL finds the room with the foreign key index, but must read every booking that the room ever had. After, the index also holds the time, so MySQL goes straight to that day. This is the best case for an index, and it matters most: the check runs while the room is locked.

### 2. Room search (`sp_search_rooms`)

```
before  Index lookup on b using fk_booking_room (room_id = r.room_id)       rows=2858 loops=15
after   Table scan on b                                                     rows=55253 loops=1
```

This is the surprise. The query is faster, but **not because it uses an index**. Before, MySQL reads all bookings of 15 rooms, one room after the other. After, it reads the whole table once and remembers which rooms are taken. That reads more rows, but one pass is cheaper than jumping from an index to the table for every booking.

An index can do much better. With a hint that asks MySQL for another way to join (see "Variants"), the search uses `idx_booking_status_time`, reads 199 rows and takes 0.97 ms. The optimizer trace, which we checked by hand, shows that MySQL expected to use that index in its own plan too, but the plan that runs scans the table. `fn_setting()` is not the cause: with a fixed number in its place, the plan stays the same (also checked by hand). The procedure got this hint [on 31 December](#changed-on-31-december-the-room-search-uses-the-index).

### 3. My bookings (`my_bookings()` in `app/bookings.py`)

```
before  Covering index lookup on Booking using fk_booking_user (user_id = 107)          rows=401
after   Covering index lookup on Booking using idx_booking_user_time (user_id = 107)    rows=401
```

No difference. The query wants all bookings of a user, whatever the time, so the foreign key index is already perfect. Finding the bookings is fast. Most of the time goes to the names of the members and the amenities, which MySQL looks up again for each of the 1,924 rows: in the plan, the joins are done after about 5 ms and the whole query after about 25 ms. This user is an extreme case: the one with the most bookings in 700 days.

### 4. No-show event (`sp_close_expired_bookings`)

```
before  Table scan on Booking                                                           rows=55253
after   Index range scan on Booking using idx_booking_status_time
        over (status = 'Confirmed') OR (status = 'CheckedIn')                           rows=538
```

Before, no index starts with `status`, so MySQL reads the whole table every minute. After, it reads only the open bookings. This gain grows with the table, because old bookings are never open.

The index is only half used: the range has the status, but not the time. The limit comes from `fn_setting('noshow_grace_minutes')`. MySQL does not treat a stored function like this one as a fixed value, so it calls it again for every confirmed booking. With the number 10 in its place (see "Variants"), the range includes `start_time`, and the time falls from 4.69 to 0.48 ms.

### 5. Daily report (`read_days()` in `app/reports.py`)

We chose this report because it is the main part of the reports page, and because the page runs it twice: for the chosen period and for the period before it.

```
before  Index lookup on b using fk_booking_room (room_id = r.room_id)                   rows=2908 loops=19
after   Index lookup on b using idx_booking_room_time (room_id = r.room_id),
        with index condition: (cast(b.start_time as date) between ...)                  rows=126 loops=19
```

The view uses `DATE(start_time)`, so MySQL cannot jump to the right days: it still goes through all index entries of every room. But `start_time` is in the index, so MySQL checks the date there and only fetches the matching bookings from the table. "Rows read" counts only those, not the entries that were checked inside the index.

## Other queries of the project

The main five do not show what every index is for, so we also measured these: the weekly limit (`fn_bookings_made`), the ban check (`sp_check_booking_rules`) and the history of a booking (`app/admin.py`).

| Query | Rows read before | Rows read after | Before, ms | After, ms |
|---|---:|---:|---:|---:|
| Weekly limit | 403 | 5 | 0.61 (0.55–1.11) | 0.29 (0.25–0.45) |
| Ban check | 3 | 1 | 0.19 (0.17–0.29) | 0.19 (0.17–0.28) |
| Booking history | 5 | 5 | 0.16 (0.15–0.19) | 0.16 (0.15–0.26) |

- **Weekly limit:** `idx_booking_user_time` helps. MySQL reads one week of the user instead of all their bookings.
- **Ban check:** no measurable difference. `uq_ban_user_start` already starts with `user_id`, and a user has only a few bans.
- **Booking history:** no difference. A booking has only a few log rows, and MySQL still sorts them.

## Variants

**On 30 December, none of these was a query of the project.** Each one changes one thing, to test an explanation from above. The first one is in the project [since 31 December](#changed-on-31-december-the-room-search-uses-the-index), so the script now measures the opposite: "Room search, without the hint".

| Query | Rows read before | Rows read after | Before, ms | After, ms |
|---|---:|---:|---:|---:|
| Room search, with a hint | 43,034 | 199 | 30.25 (28.85–41.62) | 0.97 (0.63–1.30) |
| No-show event, 10 instead of fn_setting() | 55,256 | 14 | 12.57 (12.31–13.00) | 0.48 (0.29–1.89) |
| Report view, condition on DATE(start_time) | 58,271 | 5,413 | 45.45 (41.53–48.73) | 14.63 (12.30–17.03) |
| Report view, condition on start_time | 60,625 | 60,625 | 18.96 (16.21–25.87) | 19.31 (16.91–29.29) |

- The first two confirm the explanations for the room search and the no-show event.
- The last two are the query inside `vw_daily_room_usage`, with the period written in two ways. The usual advice is to avoid `DATE()` in a condition. No index starts with `start_time`, so without `DATE()` MySQL scans the whole table once. Without our indexes that is faster (45.45 to 18.96 ms), but with them it is slower (14.63 to 19.31 ms). So we have no reason to change the view.

## Changed on 31 December: the room search uses the index

The hint made the search so much faster that we put it into `sp_search_rooms`: `SELECT /*+ SEMIJOIN(FIRSTMATCH) */ 1 FROM Booking b`. Here, "before" and "after" mean this change. Both versions ran in the database with the five indexes, with 55,174 bookings:

| Room search | Rows read | Time, ms | Index used |
|---|---:|---:|---|
| Before: without the hint | 55,326 | 16.10 (15.79–18.33) | None: full scan of `Booking` |
| After: with the hint | 179 | 1.12 (0.97–1.43) | `idx_booking_status_time` |

```
before  Table scan on b                                                     rows=55174 loops=1
after   Index range scan on b using idx_booking_status_time
        over (status = 'Confirmed' AND '2027-01-01 00:00:00' <= start_time < '2027-01-01 15:00:00')
        OR (status = 'CheckedIn' AND ...)                                   rows=48 loops=1
```

- **What it means.** MySQL reads only the open bookings of the chosen day that start before the chosen time ends: 48 instead of 55,174. So old bookings no longer make the search slower. In the normal sample data, with ten times fewer bookings, it reads about as many rows (182). There, the search was fast before, and the gain is small: 3.3 to 1.3 ms.
- **Why MySQL needs the hint.** Without it, MySQL first collects all taken rooms in a temporary table, and scans `Booking` for that. The hint allows only another way: stop at the first booking that takes a room. The hint does not name an index. MySQL then chooses it by itself.
- **Same rooms.** A hint changes how MySQL searches, not what it finds. We compared both versions of the procedure in 3,300 random searches (time, number of people, amenities): 2,000 in the sample data and 1,300 in the two large databases. All answers were the same, and MySQL gave no warning about the hint.
- **Also inside the procedure.** `CALL sp_search_rooms` reads 183 rows instead of 55,330. In the database without the five indexes, the hint changes nothing: MySQL reads the same 42,908 rows as before.

**How we measured this.** On another computer than the other tables, also an Apple M1 with 8 cores and 8 GB of memory (macOS 27.2.1, MySQL 26.7.0), on 31 December 2026 at 15:22. So compare the two rows with each other, not with the other tables. The two versions ran in turns, 5 times to warm up and then 20 times each. Other programs were busy on the computer, so we repeated this 20 times. The table shows the run with the lowest medians, because other programs can only make a query slower. The highest medians were 38.43 and 3.00 ms, but in each of the 20 runs the search with the hint was 13 to 16 times faster. In one earlier run, on an even busier computer, it was 9 times.

## What the indexes cost

**Inserts.** The script inserts the newest 500 bookings again in one statement, and then rolls back. This includes the trigger that writes `Booking_Log`.

| | Before | After |
|---|---:|---:|
| INSERT of 500 bookings, ms | 16.77 (15.20–26.24) | 20.23 (17.68–22.78) |

The median is about 20% higher, or less than 0.01 ms per booking. The app creates one booking at a time, so nobody will notice.

**Space.** `SHOW INDEX` shows that MySQL removed three of its own foreign key indexes, because a new index starts with the same column and can do their work. So five new indexes add only two:

| Table | Before | After |
|---|---|---|
| Booking | `fk_booking_room` (room_id), 1,552 KB | `idx_booking_room_time` (room_id, start_time, end_time), 1,552 KB |
| Booking | `fk_booking_user` (user_id), 1,552 KB | `idx_booking_user_time` (user_id, start_time), 1,552 KB |
| Booking | none | `idx_booking_status_time` (status, start_time), 1,552 KB |
| Booking_Log | `fk_log_booking` (booking_id), 6,672 KB | `idx_log_booking_time` (booking_id, changed_at), 4,624 KB |
| Booking_Log | `fk_log_user` (changed_by), 5,648 KB | `fk_log_user` (changed_by), 5,648 KB |
| Ban | `uq_ban_user_start` (user_id, start_date), 16 KB | `uq_ban_user_start` (user_id, start_date), 16 KB |
| Ban | none | `idx_ban_user_end` (user_id, end_date), 16 KB |

- On `Booking`, the indexes besides the primary key grow from 3,104 to 4,656 KB. The table itself (its primary key) takes 4,624 KB in both databases.
- `idx_log_booking_time` is smaller than the index it replaces, although it has one more column. The likely reason is that it was built in one go on finished data, while the old one grew with every insert. Expect it to grow in daily use.

## Is it repeatable?

We built both databases twice. The rows read were the same in every query, and the medians were close, so the conclusions do not change. The other run is in [performance/results-first-run.json](performance/results-first-run.json).

| Query | Before, first run | Before, this run | After, first run | After, this run |
|---|---:|---:|---:|---:|
| Overlap check | 2.79 | 2.80 | 0.27 | 0.27 |
| Room search | 29.70 | 29.31 | 10.30 | 10.37 |
| My bookings | 29.99 | 30.97 | 30.13 | 30.69 |
| No-show event | 16.09 | 16.10 | 4.55 | 4.69 |
| Daily report | 39.98 | 40.71 | 11.73 | 11.95 |
| INSERT of 500 bookings | 17.49 | 16.77 | 20.84 | 20.23 |

## Limits of this test

- One computer, one user at a time, and all data fits in memory. With a slow disk or many users, reading fewer rows would matter more.
- The data is generated: 19 rooms and 300 users over 700 days. In a smaller database, such as the normal sample data, the differences are smaller.
- Times below 1 ms are mostly the time to send the query and get the answer.
- We measured the `SELECT` statements on their own, with fixed values. Inside a procedure, MySQL could choose another plan. We checked by hand that `CALL sp_search_rooms` also scanned the table on 30 December, and that it uses the index since the change.
- The insert test does not commit, so it leaves out the time to write to disk.

## Run it again

You need the setup from [database/README.md](../database/README.md): `.env`, the Python packages and the `mysql` command in `PATH`. The script connects as `DB_USER`, creates only `library_bench_before` and `library_bench_after`, and refuses to delete any other database. It takes about a minute. Close other programs first.

```bash
# macOS
export PATH="/usr/local/mysql/bin:$PATH"
.venv/bin/python database/benchmark.py                  # build both databases and measure
.venv/bin/python database/benchmark.py --measure-only   # measure again
.venv/bin/python database/benchmark.py --drop           # delete both databases

# Windows, in Git Bash
export PATH="$PATH:/c/Program Files/MySQL/MySQL Server 26.7/bin"
.venv/Scripts/python database/benchmark.py
.venv/Scripts/python database/benchmark.py --measure-only
.venv/Scripts/python database/benchmark.py --drop
```

A new run replaces `results.json` and `plans.md`. To get the files of 30 December back, run `git checkout -- docs/performance`. The dates in the data are relative to the day of the run, so the numbers will differ a little.

To compare only the two versions of the room search, in turns, run this between the first command and `--drop`. It writes no file. On Windows, use `.venv/Scripts/python`.

```bash
.venv/bin/python - <<'EOF'
import sys
sys.path.insert(0, "database")
import benchmark as b

connection = b.connect(b.AFTER)             # the database with the indexes, for both versions
values = b.choose_parameters(connection)
b.rows_of(connection, "SET SESSION timestamp = UNIX_TIMESTAMP(%s)", (values["now"],))
queries = b.make_queries(values)
versions = {b.BEFORE: queries["variants"]["Room search, without the hint"],
            b.AFTER: queries["main"]["Room search"]}
times = b.time_both(versions, lambda sql: b.time_query(sql)(connection))
for name, text in ((b.BEFORE, "without the hint"), (b.AFTER, "with the hint")):
    print(text, b.rows_read(connection, versions[name]), "rows,", b.summary(times[name]))
EOF
```
