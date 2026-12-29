# Notes for the report

Facts, decisions and results from building the web app, for whoever writes the report and slides.
Results are only listed if they were measured. Please repeat them on the final version before quoting them.

## Phase 2: app skeleton and login

### How it works
- A page calls `query()` in `app/db.py`, the only file that connects to MySQL. It sends a prepared statement and returns the rows.
- The app picks the MySQL account from the user's role: `lib_librarian` for librarians, `lib_member` for everyone else. It never reads the password of the setup account (`DB_USER`).
- Every statement gets its own connection, which takes about 3 ms. The driver has two modes, and in one of them the statement after `sp_create_booking` fails if the connection is reused. That was found by testing.

### Security, for the security section
| Risk | What the app does |
|---|---|
| SQL injection | Prepared statements with `%s` placeholders everywhere |
| Stolen database | scrypt hash, then AES-256 in MySQL. The key is in `.env`, not in the database |
| Finding out who has an account from the login page | The same message for every failed login. An unknown email is checked against a dummy hash, so the time is the same too (about 61 ms per hash check on Hieu's Mac) |
| Forged requests (CSRF) | Every POST needs a token from our own form |
| Script in a name (XSS) | Jinja2 escapes every value |
| Stolen session cookie | `HttpOnly` and `SameSite=Lax`. A new session starts at login |
| Changed or deactivated user | The role and status are read again on every request |
| Hidden links are not access control | One check covers every librarian page and returns 403 |
| Link that leaves the site after login | Only addresses inside the site are accepted |
| Shared library computers | Pages are not stored, so Back shows nothing after logout |
| Weak setup | The app refuses to start if a key is empty or still the example value |

### Test results
Measured on 29 Dec 2026, on MySQL 26.7.0 on Hieu's Mac. The bugs added on purpose were tried in a temporary database only.

| Check | Result |
|---|---|
| Login and access tests (`tests/test_auth.py`) | 58 of 58 passed, in both driver modes |
| Seven bugs added on purpose, for example no CSRF check | The tests caught all seven |
| Sample data (`check_seed.sql`) | 16 checks, 0 problems |
| Account limits (`check_security.py`) | 27 of 27 passed |
| In a browser: three demo logins, wrong password, 403 page, logout then Back, phone size | Worked |

`check_security.py` first scored 9 of 27 on this Mac. The accounts were refused correctly, but the driver's default mode reported another error number. It now always uses the mode that reports the right one.

### Earlier database tests
Also on a temporary MySQL 26.7.0 database, on 29 Dec 2026, before the app existed.

| Check | Result |
|---|---|
| 10 users book the same room at the same time | 1 booked, 9 refused |
| Planned room search compared with the booking rule | 720 room and time pairs, 0 differences, median 1.6 ms |

### Limitations to mention
- Email addresses are not verified, so anyone can register with any free `@vinuni.edu.vn` address.
- The registration page does say when an email is already registered.
- There is no limit on the number of login attempts.
- The app runs on Flask's development server over HTTP. Real use needs HTTPS and a production server.

### Possible exam questions
- *Why encrypt a hash?* A stolen copy of the database is useless without the key, even for guessing passwords.
- *Why two accounts?* If a student page had a bug, MySQL itself would still refuse to change rooms or read check-in codes.
- *Why is there no booking rule in Python?* Two places can disagree, and only the database can lock rows against simultaneous bookings.
