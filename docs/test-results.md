# Test results

The tests check the 17 booking rules, what happens at the same time, the rights of each MySQL account, and the web pages.
The first part has the newest run. Older runs are in a short table below it.

## Result

**All 521 tests passed.**

| | |
|---|---|
| Date | 1 January 2027, 13:49 (Vietnam time) |
| Computer | ASUS Vivobook with Intel Core i7-13620H, 10 cores, 16 GB, Windows 11 |
| Versions | MySQL 26.7.0, Python 3.14.0, Flask 3.1.3, mysql-connector-python 26.10.0, pytest 9.2.0 |
| Code | Commit `0bf04b2` |
| Database | `library_test`, rebuilt with new sample data just before the run |

| Check | Result |
|---|---|
| All tests | 521 passed, 0 failed, 0 skipped, in 80 seconds |
| Sample data (`check_seed.sql`) | 16 checks, 0 problems |
| Rights of the MySQL accounts (`check_security.py`) | 46 of 46 passed |

| File | Tests | What it checks |
|---|---|---|
| `test_admin.py` | 78 | Librarian pages: bookings, status, rooms, amenities, users, settings |
| `test_auth.py` | 87 | Registration, login, passwords, who may open a page |
| `test_booking_cards.py` | 27 | Check-in times, calendar file, "Book again" |
| `test_bookings.py` | 70 | Search, book, edit, cancel, leave, check in, check out |
| `test_calendar.py` | 46 | Week calendar of one room |
| `test_day_calendar.py` | 47 | Calendar of all rooms |
| `test_limits.py` | 28 | Bookings per day and per week |
| `test_nearest_times.py` | 11 | Other times if a search finds nothing |
| `test_people.py` | 11 | People you booked with before |
| `test_reports.py` | 34 | Every number on the reports page |
| `test_rooms.py` | 17 | Rooms, home page, day bars |
| `test_rules.py` | 65 | The rules in the database itself |

### Earlier runs

The number of tests grew with the app. No test failed in any of these runs.

| Date | Computer | Commit | Passed | What was new |
|---|---|---|---|---|
| 30 December, 12:22 | Mac | `b710f17` | 434 of 434, twice on the same database | `test_rules.py` |
| 31 December | Windows | `81ce749` | 439 of 439 | The [online version](online.md) |
| 31 December, 15:43 | Mac | `f4455a4` | 502 of 502 | [Our strict review](report-notes.md#our-own-strict-review-31-dec-2026) |
| 31 December | Mac | | 503 of 503, and again with the clock set to each of the next six days | A test for a gap that we found with [deliberate bugs](#do-the-tests-notice-mistakes) |
| 31 December, 23:07 | Windows | | 503 of 504, and 1 skipped | A test for two `UNIQUE` keys |
| 1 January, 0:32 | Windows | `16ae2cb` | 504 of 504 | Nothing. The test that was skipped cannot run after 23:00 |

"Mac" is a MacBook Air with Apple M1, 8 cores and 8 GB. "Windows" is the computer above.

**The two `UNIQUE` keys.** `test_only_one_check_in_and_one_penalty_per_booking` inserts a second check-in and a second penalty for the same booking directly, without the procedures. MySQL refuses both with error 1062. We also removed each key from `library_test`, one at a time: without its key, the test failed both times.

## Run the tests

You need the app and its `.env` first: see "Run the App" in the [main README](../README.md). Run this in Git Bash from the repository root. `reset_db.sh` **deletes** and rebuilds `library_test`.

```bash
sed 's/^DB_NAME=.*/DB_NAME=library_test/' .env > test.env
.venv/Scripts/python database/generate_seed.py
ENV_FILE=test.env ./database/reset_db.sh
git restore database/seed.sql
.venv/Scripts/python -m pytest
ENV_FILE=test.env .venv/Scripts/python database/check_security.py
```

On macOS, write `.venv/bin/python` instead of `.venv/Scripts/python`.

- The second line makes new sample data, because old data contains bookings that are over. The fourth line restores our file.
- If `mysql` is not found, add its folder to `PATH` as in step 1 of the README.
- To run only the rules, add `tests/test_rules.py` after `pytest`.
- The tests refuse to run on the database in `.env`.

## The 17 rules

Tests without a file name are in `test_rules.py`.

| # | Rule | Allowed | Refused, or the other result |
|---|---|---|---|
| 1 | Up to 7 days ahead | `test_limits_of_the_time`: exactly 7 days | The same test: 7 days and 1 second |
| 2 | At most 2 hours | `test_limits_of_the_time`: 120 minutes | The same test: 135 minutes |
| 3 | 2 a day, 4 a week | `test_full_is_exactly_what_the_rule_refuses`, `test_the_week_runs_from_monday_to_sunday` (`test_limits.py`) | The same tests |
| 4 | No overlap in a room | `test_bookings_can_follow_each_other` | The same test: 15 minutes of overlap. `test_double_booking_is_refused` (`test_bookings.py`) |
| 5 | No-show after 10 minutes | `test_when_a_booking_is_closed`: still open after 9:59 minutes | The same test: closed after 10:00 minutes. `test_no_show_gives_the_creator_one_penalty` |
| 6 | 15-minute marks | `test_edit` (`test_bookings.py`): 10:15 | `test_constraints_on_a_booking`: 10:05, 10:50, and 30 seconds after 10:00 |
| 7 | VinUni address, used once | `test_register_then_log_in` (`test_auth.py`) | `test_constraints_on_an_email` |
| 8 | At least 2 people | `test_search_to_booking_in_three_steps` (`test_bookings.py`): 2 people | `test_booking_refused_with_a_clear_message` (`test_bookings.py`): 1 person. `test_a_member_can_leave` (`test_bookings.py`): the last member cannot leave |
| 9 | End after start, same day | `test_edit` (`test_bookings.py`) | `test_constraints_on_a_booking` |
| 10 | Not in the past | `test_limits_of_the_time`: starts this second | The same test: started 1 second ago |
| 11 | Not more people than the room holds | `test_a_group_can_fill_the_room`: 4 of 4 | The same test: 5 of 4 |
| 12 | Only the creator uses quota and gets penalties | `test_joining_a_booking_uses_no_quota` | The same test: the third own booking. No penalty for members: `test_no_show_gives_the_creator_one_penalty`, `test_cancelling_30_minutes_before` |
| 13 | Check-in from 10 minutes before the start | `test_check_in_times_are_the_ones_mysql_accepts` (`test_booking_cards.py`), `test_member_checks_in_and_out` (`test_bookings.py`) | The first test: 1 second too early, and in the second in which check-in closes. `test_check_in_refused` (`test_bookings.py`) |
| 14 | Penalty for cancelling late | `test_cancelling_30_minutes_before`: exactly 30 minutes, no penalty. `test_moving_later_30_minutes_before`: until then, the creator can also move the booking to a later time | The same tests: 1 second later, one penalty, and only a librarian can move it. `test_moving_a_booking_does_not_avoid_the_penalty` |
| 15 | 3 penalties in 30 days: banned for 7 days | `test_third_penalty_bans_for_seven_days`: 2 penalties. `test_only_penalties_of_the_last_30_days_count`: 3 in exactly 30 days | The same tests: the third penalty, and 1 second less than 30 days |
| 16 | Who can book, and which rooms | `test_students_and_staff_can_book`. Inactive people as members: `test_book_again_with_someone_whose_account_is_inactive` (`test_booking_cards.py`) | `test_who_and_what_cannot_be_booked`: inactive user, librarian, inactive room |
| 17 | From 8:00 to 21:00, on weekends from 9:00 to 17:00 | `test_limits_of_the_time`: from 8:00, and until 21:00. `test_weekend_hours`: from 9:00, and until 17:00 | The same tests: from 7:45, and until 21:15. On a weekend from 8:45, and until 17:15 |

| Bans | Test |
|---|---|
| A banned user cannot book, but can be a member | `test_banned_user_sees_why_and_cannot_book` (`test_bookings.py`) |
| No second ban during a ban | `test_penalties_from_before_the_end_of_a_ban_do_not_count` |
| The ban ends on the right second | `test_a_ban_ends_on_time` |
| Old penalties do not count again after a ban, or after a librarian lifted it | `test_penalties_from_before_the_end_of_a_ban_do_not_count` |
| Only a librarian can lift a ban, and the user can then book | `test_lift_a_ban`, `test_database_refuses_a_ban_lifted_by_a_student` (`test_admin.py`) |

## A librarian corrects the status

If a status is wrong, for example because a group forgot to check in, a librarian can correct it with `sp_set_booking_status`.

| What we check | Test |
|---|---|
| Only the statuses that make sense at that moment are possible, for example No-show only from 10 minutes after the start | `test_possible_statuses`: 9 situations |
| No-show gives the creator a penalty, and every other status takes it back. The check-in changes too, and the log has the name of the librarian | `test_librarian_corrects_a_no_show` |
| A status that is not possible, or a user who is not a librarian, changes nothing | `test_status_that_is_not_possible_changes_nothing` |
| A cancelled booking comes back only if nobody else has the room | `test_cancelled_booking_comes_back_only_if_the_room_is_free` |
| A booking that comes back must follow the daily limit again | `test_restored_booking_follows_the_limits` |
| The page offers only the possible statuses, and a student gets a 403 | `test_librarian_changes_the_status` (`test_admin.py`) |

## At the same time

| Situation | Result | Test |
|---|---|---|
| 10 new bookings for one room and time | 1 accepted, 9 refused | `test_ten_requests_for_one_room_at_once` (book) |
| 10 different bookings moved to one room and time | 1 accepted, 9 refused | `test_ten_requests_for_one_room_at_once` (move) |
| 10 requests of one person who may make 2 more bookings | 2 accepted, 8 refused | `test_one_person_sends_ten_requests_at_once` (`test_limits.py`) |
| All 3 members leave one booking | 2 accepted, 1 refused, so 2 people are left | `test_members_who_leave_together_leave_enough_people` (`test_bookings.py`) |

## Security

- `test_mysql_accounts_have_only_their_rights` runs `check_security.py`: 46 of 46 checks passed. The newest one: the account for students cannot change the status of a booking.
- After 5 wrong passwords a user has to wait, and nobody sees who is registered: `test_after_five_wrong_passwords_a_user_has_to_wait`, `test_waiting_does_not_show_who_is_registered` (`test_auth.py`).
- A login ends after 12 hours, also with a copied cookie: `test_a_login_ends_after_twelve_hours` (`test_auth.py`).
- Only a librarian can give somebody else a new password: `test_new_passwords_only_by_librarians_and_not_for_themselves` (`test_admin.py`).
- SQL text in forms does no harm: `test_failed_logins_look_the_same` (`test_auth.py`), `test_odd_search_values_do_no_harm` (`test_bookings.py`), `test_odd_filters_are_harmless` (`test_admin.py`).
- The wrong role gets a 403: `test_others_get_403_on_every_page` (`test_admin.py`), `test_librarians_cannot_use_booking_pages` (`test_bookings.py`).
- A form without a CSRF token is refused: `test_post_without_csrf_token_is_refused` (`test_auth.py`), `test_booking_forms_need_a_csrf_token` (`test_bookings.py`), `test_every_form_needs_a_csrf_token` (`test_admin.py`).

## The whole path in the web app

`test_from_registration_to_the_reports` registers a new student, logs in, searches, books, checks in and checks out. Then a librarian logs in, adds a room and finds it on the reports page.

## Do the tests notice mistakes?

A test that can never fail proves nothing. So we put 22 bugs into `library_test`, one at a time, and ran `test_rules.py`. The files in the repository were not changed, and the database was rebuilt afterwards. **All 22 were caught.**

| Bug | Caught by |
|---|---|
| Ban: no limit of 30 days | `test_only_penalties_of_the_last_30_days_count` |
| Ban: penalties from before the last ban count | `test_penalties_from_before_the_end_of_a_ban_do_not_count` |
| Ban: only after 4 penalties | `test_third_penalty_bans_for_seven_days` and 2 more |
| Ban: one day too long | `test_third_penalty_bans_for_seven_days` and 1 more |
| Ban: still banned in the second in which it ends | `test_a_ban_ends_on_time` |
| Overlap: `<` changed to `<=` | `test_bookings_can_follow_each_other` and 2 more |
| No-show: no penalty | `test_no_show_gives_the_creator_one_penalty` and 1 more |
| No-show: `<=` changed to `<` | `test_when_a_booking_is_closed` |
| Event switched off | `test_the_event_is_switched_on` |
| Late cancel: `<` changed to `<=` | `test_cancelling_30_minutes_before` |
| 7 days ahead: `>` changed to `>=` | `test_limits_of_the_time` |
| Bookings in the past allowed | `test_limits_of_the_time` |
| 120 minutes: `>` changed to `>=` | `test_limits_of_the_time` |
| Opening time: `<` changed to `<=` | `test_limits_of_the_time` |
| Capacity: `>` changed to `>=` | `test_a_group_can_fill_the_room` |
| Librarians can book | `test_who_and_what_cannot_be_booked` |
| Inactive rooms can be booked | `test_who_and_what_cannot_be_booked` |
| Joined bookings use quota | `test_joining_a_booking_uses_no_quota` |
| No lock on the room | `test_ten_requests_for_one_room_at_once` |
| `chk_booking_same_day` removed | `test_constraints_on_a_booking` |
| Any email address accepted | `test_constraints_on_an_email` |
| `lib_member` can read check-in codes | `test_mysql_accounts_have_only_their_rights` |

**What this showed about the lock on the room.** `test_ten_people_book_one_room_at_once` (`test_bookings.py`) passed in 5 of 5 runs without this lock. All ten people there add the same friend, and the procedure locks the friend first, so the requests wait for each other anyway. Our first new test sent ten web requests and failed in only 3 of 5 runs. The final test gives everybody another friend and starts all ten calls together: without the lock it failed in 10 of 10 runs, and with the lock it passed in 10 of 10.

**Again on 31 December.** We put 19 bugs into the new parts, one at a time, for example "the pause comes only after 6 wrong passwords" or "a Saturday has the hours of a weekday". The first time, 16 were caught. One of the other three was no real bug: a second lock gave the same result. The other two were gaps: nobody tested leaving a booking that has begun while nobody has checked in, and a login cookie without a time. Now all 19 are caught.

The correction of a status is newer than these experiments. It has its own tests, but we have not put bugs into it.

## Do the tests depend on the time or the order?

These checks were made with `test_rules.py` only:
- It passed in the reverse order, and each test passed alone.
- It passed at 0:01, 7:40, 10:00, 20:30, 23:20 and 23:50. For this, the test database and its connections used another time zone.
- It passed 8 times while another connection closed expired bookings without a pause (2,451 calls). So the real event cannot disturb it.

On 31 December, all 503 tests passed for every day of the week. For this, a copy of the app and of the tests set the clock of each MySQL connection 1 to 6 days ahead.

A few older tests skip themselves shortly before midnight, because a booking must end on the day on which it starts. One test in `test_day_calendar.py` skips itself if a quarter of an hour begins, or the 10 minutes for a check-in end, within 20 seconds. In the runs above, this happened once: `test_home_offers_the_next_free_times` cannot run after 23:00.

On 31 December at 15:40, one calendar test failed. A booking from 15:30 without a check-in had just expired. The room search offers such a room at once, but the calendar only after the event has run, up to a minute later. The test now closes expired bookings first, like the event.

## Not tested

- **JavaScript in the browser.** The tests read the pages that the server sends, but do not run the scripts. The steps to click through are in [report-notes.md](report-notes.md#click-through-this-before-the-demo).
- **Real phones and real QR codes.** The tests only open the address in the code.
- **The event starting by itself.** The tests check that it is switched on and call the procedure that it runs. They do not wait a minute for it.
- **More than 10 requests at once**, and a long time under load.
- **Whether an email address really belongs to the person.** The app does not verify it.
