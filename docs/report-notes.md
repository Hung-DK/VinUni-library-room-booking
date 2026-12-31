# Notes for the report

Facts, decisions and results from building the web app, for whoever writes the report and slides.
Results are only listed if they were measured. Please repeat them on the final version before quoting them.

## Phase 2: app skeleton and login

### How it works
- A page calls `query()` in `app/db.py`, the only file that connects to MySQL. It sends a prepared statement and returns the rows.
- The app picks the MySQL account from the user's role: `lib_librarian` for librarians, `lib_member` for everyone else. It never reads the password of the setup account (`DB_USER`).
- At first, every statement got its own connection, which takes about 3 ms. The driver has two modes, and in one of them the statement after `sp_create_booking` fails if the connection is reused. That was found by testing. Since the online version, only procedures get their own connection: see [Speed](#speed-one-connection-per-page).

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
| Hidden links are not access control | `check_role()` in `app/auth.py` runs before every page that needs a login. The wrong role gets a 403. A test finds all addresses of the app by itself and opens each one without a login |
| Link that leaves the site after login | Only addresses inside the site are accepted |
| Shared library computers | Pages are not stored, so Back shows nothing after logout |
| Injected scripts, or our page inside another site | A Content-Security-Policy header: the browser loads scripts and styles only from our own site, and refuses to show our pages in a frame (added in phase 3) |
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
- After 5 wrong passwords a user has to wait a minute (since 31 Dec 2026). The app counts in its memory, so after a restart it starts again at 0.
- On our own computers, the app runs on Flask's development server over HTTP. The [online version](online.md) has HTTPS and a production server.

### Possible exam questions
- *Why encrypt a hash?* A stolen copy of the database is useless without the key, even for guessing passwords.
- *Why two accounts?* If a student page had a bug, MySQL itself would still refuse to change rooms or read check-in codes.
- *Who decides about a booking, Python or MySQL?* Only the stored procedure. Two places could disagree, and only the database can lock rows against simultaneous bookings. Python reads the same settings to hide buttons and to warn early, but it never accepts or refuses a booking.
- *What if a student types the address of a librarian page?* `check_role()` answers with 403. Even without this check, MySQL would refuse: the account for students has no right to change rooms, users or settings.
- *Why does the app connect to MySQL once at its start?* The driver prepares itself during its first connection. If two visitors need that first connection at the same moment, Python can crash. See "Four independent reviews".

## Phase 3: search, booking and check-in

### How it works
- Students and staff can search, book, edit, cancel, check in and check out. Librarians get a 403 on these pages. They have their own addresses to edit and cancel (phase 4).
- The stored procedures decide about every booking. The app sends the form to a procedure and shows its message if it refuses. The form then still holds everything the user typed. Python only works out what a page offers or warns about.
- The dates and times in the forms come from the settings table and MySQL's clock, so they change when a librarian changes a setting.
- Members are typed as email addresses. One query turns the whole list into user ids with `JSON_TABLE`, so nothing is added to the SQL text.
- "My bookings" uses a `UNION` of the bookings a user made and the ones they were added to.
- The QR code in a room opens the check-in page with the code filled in. Opening the link changes nothing: the user still has to press the button.
- Only the person who made a booking can open its edit and cancel pages. Anyone else gets a 404, which does not reveal that the booking exists.
- Before a late cancellation, the page warns that it gives a penalty.
- There was a way around this penalty: move the booking to another day, then cancel it there. Now the creator cannot move a booking to a later start in its last 30 minutes, and the form says so. `sp_modify_booking` and `sp_cancel_booking` compare the time in the same way. A librarian can still move the booking.

### Room search and booking share the same time rules
The time rules (past, too far ahead, too long, opening hours) moved from `sp_check_booking_rules` into `sp_check_booking_time`. The new `sp_search_rooms` calls it too. A rule exists once, so the search cannot offer a time that booking refuses.

Since 31 Dec 2026 the search has an optimizer hint, because the [performance test](performance.md#changed-on-31-december-the-room-search-uses-the-index) showed that MySQL read the whole table `Booking`. With 55,174 bookings it now reads 179 rows instead of 55,326, and takes 1.1 instead of 16.1 ms. 3,300 random searches found the same rooms with and without the hint.

### Test results
Measured on 29 Dec 2026, on MySQL 26.7.0 on Hieu's Mac.

| Check | Result |
|---|---|
| All app tests (`tests/`) | 116 of 116 passed, in both driver modes |
| Ten users book the same room at the same time through the web app | 1 booked, 9 refused |
| Room search compared with the booking rule | 1,200 room and time pairs, 0 differences, median 0.8 ms |
| Account limits (`check_security.py`) | 29 of 29 passed |
| Ten bugs added on purpose | The tests caught nine. The sorting test was too weak. It was rewritten and now catches the tenth |
| In a browser: search, wrong email, book, too early to check in, check in, check out, edit, cancel, phone size, all three roles | Worked |

### Found and fixed while testing
- The edit form read its email list with `GROUP_CONCAT`, which stops after 1,024 characters without an error. With about 50 people, some would have disappeared from the form. It now reads one row per person, and a test uses a group of 80.
- Edit and Cancel were 31 pixels tall on a phone. Everything you tap is now at least 44.

### Accessibility
Every field has a label, status is shown in words and not only by colour, and keyboard users can skip the menu. On "My bookings", all text has a contrast of at least 4.5:1.

### Limitations to mention
- "My bookings" shows the latest 20 past bookings.
- The search shows every free room. If the user has no booking left on that day, it says so and leaves out the "Book" buttons. It does not say that the user has another booking at the same time: the booking form does.

## Design

### Why the project matters
The library's own [room booking page](https://library.vinuni.edu.vn/room-booking/) (read on 30 Dec 2026) asks students to book rooms through Outlook. Its rules match ours: groups of 2 or more, at most 2 hours, 2 bookings a day and 4 a week, 1 week ahead, and the room is released after 10 minutes. All differences are in the section "Compared with the library's website".

### How it looks and why
- Colours, logo and photo come from vinuni.edu.vn, so the app feels familiar. The footer says it is a student project, not an official service, and links to the library's real booking page.
- The home page works like a booking website: one search bar, then a card for each room with a drawing, the size, the equipment and its next three free hours. The room that can be booked soonest comes first. A tap on an hour opens the booking form with everything filled in.
- The **day bar** shows one room from opening to closing time. Green is free, grey is booked, light blue with the word "You" is your own booking, amber is the time you choose and a red line is now. You see at once when a room is free, instead of trying one time after another.
- The booking form has two numbered steps. On a computer, the chosen room and time, the button and the rules (check-in, cancelling, penalties) are in a column next to it that stays in view. On a phone they come after the steps. The limits in the rules come from the settings table.
- After booking, a page says what is booked and what happens next: tell your group, check in, or cancel in time. A button copies the details for a chat.
- On phones and tablets the menu is a bar at the bottom of the screen.

### What we took from booking websites
On 30 Dec 2026 we looked at the public pages of eight booking websites. We took ideas only: no code, pictures or texts.

| Idea | Seen on | In our app |
|---|---|---|
| One search bar for date, time and people | Airbnb, Booking.com, [LibCal of William & Mary](https://libcal.swem.wm.edu/reserve/individual) | Home page, search page, and the filters of every librarian list |
| A card for each room, with start times as buttons | [Affluences, a library in Grenoble](https://affluences.com/en/sites/bu-joseph-fourier/reservation), OpenTable | Home page |
| Picture, facts and button in one row | Booking.com | Search results |
| "Showing 25 matches", with filters next to it | [LibCal of UC Santa Barbara](https://libcal.library.ucsb.edu/reserve/groupstudy) | Search page. The filters work at once, without a new page |
| Numbered steps, and a summary that stays in view | Airbnb, [Calendly](https://calendly.com/embed-demo-education/professor-meeting) | Booking form |
| The rules next to the room | [Robin](https://support.robinpowered.com/hc/en-us/articles/12702448454925-Book-a-room-in-the-web-dashboard) (help article) | "Good to know" in the booking form |
| A list from one day to another, with the number found and a heading for each day | [Skedda, a community centre](https://bonningtoncentre.skedda.com/booking) | The librarian's list of bookings |

Left out on purpose: pressure such as "only 1 left", crossed-out prices, pop-ups, red for free times, and showing everybody who booked what.

The pages behind a login could not be seen: confirmation, "my bookings", and the side of the staff. Ours are our own design.

### What we took from VinUni
- From the [campus guide](https://vinuni.edu.vn/wp-content/uploads/2020/07/VinUnis-Facility.pdf) (PDF): white line drawings on navy, a red corner, a red "/" after titles, "01/" for steps, facts between thin red lines, and floor plans.
- From the [library's website](https://library.vinuni.edu.vn): the red corner in the header, the name in two lines, and the navy footer.
- The drawing of the campus is our own (`app/static/img/campus-lines.svg`), not a copy of the guide's pictures.
- The drawing of a room comes from the database: one chair for each person, a blue board, a red screen (`room_plan` in `app/templates/_ui.html`). It is **not a real floor plan**. We do not know where the door is.

### How the day bars work
`app/rooms.py` reads one day's `Confirmed` and `CheckedIn` bookings in one query and turns each time into a percentage of the opening hours. The page draws them as SVG, without JavaScript. The bars only show the bookings: the stored procedure still decides whether a booking is allowed.

### Checks of the new design on 30 Dec 2026

| Check | Result |
|---|---|
| All app tests, on the final version | 393 of 393 passed, in both driver modes, and also with a clock that says 1 am, when the library is closed |
| Account limits (`check_security.py`) | 37 of 37 passed |
| 45 bugs added on purpose to the new pages | The tests first caught 37. We added checks for the other 8, and now they catch all |
| 43 more bugs, in the code that changed after the reviews below | The tests first caught 37. We added checks for the other 6, and now they catch all |
| 39 pages, for members, librarians and logged-out users, at 320, 375, 768, 1,024 and 1,280 pixels | Nothing wider than the screen, no weak contrast. Everything you tap is about 44 pixels tall or more, except links inside a sentence |
| The main pages in the browser engine of Safari (WebKit), on a Mac | Nothing wider than the screen, nothing broken. Not tried on a real iPhone |
| QR posters printed to a PDF file | One page for each of the 19 rooms |
| Time for a page, before and after the new design, on a busy computer | Home page 64 to 99 ms before, 108 to 112 ms now. The other pages take the same time, 43 to 110 ms |

Found and fixed while testing:
- The test for the first and the last day of a period had never run. It made a booking until midnight, which the database refuses, and then skipped itself with the message "too close to midnight". It now runs at every hour, and passes.
- On the check-in page, the card of the next booking had no space for the new drawing.

### Four independent reviews, 30 Dec 2026
Four AI agents read the finished app without knowing each other's results. One looked for bugs, one checked the pages of students, one the pages of librarians, and one looked for code that is hard to explain. These are the most important things they found. All are fixed, and those that a test can see have a test.

| Problem | What we changed |
|---|---|
| If several people opened the app in the moment after its start, Python could crash. In a test that forces this, it crashed in 18 of 90 starts | The app connects to MySQL once before it accepts visitors. The same test: 0 of 90 |
| While a librarian typed a "To" date, the "From" date changed, because a half-typed date is another date for a moment | "To" moves along with "From", and only when the cursor leaves the field |
| After a filter, the button "Search" did nothing. Our protection against double clicks had switched it off | The protection is only for forms that change something |
| After two quick clicks on filters, the answer to the first one could stay on the page | Only the answer to the last click counts |
| The home page left out a free hour, for example from 14:45, if the room was also free for a few minutes at 14:00 | It looks for the first time in every hour that is long enough |
| The calendar counted a room as free at 14:00 even if somebody had booked it from 14:15 | It counts only rooms that are free for the whole hour. The others are in a group "Free for a shorter time" |
| The tabs of the librarian's list forgot what was typed into the form but not sent yet | The tabs are buttons of the same form |
| A user without a booking left could press "Book" and learned it only from the refusal | No "Book" buttons on such a day, and a link to the next day that is possible |
| The page for cancelling did not say until when it is free. Librarians could think that the person gets a message | It names the time. After a change, it asks the librarian to tell the person, with name and address |
| The search sorted by name, so a group of 2 saw rooms for 8 people first | The smallest rooms that fit come first |
| The check of the user's role was a function inside a function inside a function | One plain function, `check_role()` |

### Checks of the first design on 29 Dec 2026

| Check | Result |
|---|---|
| All app tests | 125 of 125 passed, in both driver modes. 9 are new: day bars, closed hours, next booking, what librarians see |
| Text contrast on plain backgrounds, 9 pages | At least 4.5:1 |
| Buttons, links in menus and form fields | At least 44 pixels tall |
| Member pages at 320 pixels wide, and some pages at 768, 1000 and 1200 | No sideways scrolling |
| Screen readers | Every field has a label, and each day bar has its booked times as text. Not tried with a real screen reader |

Found and fixed while checking: menu words broke in the middle on a tablet, and the text on the photo, which was then on the home page, was hard to read on a phone.

### Limitations to mention
- **Ask before submitting: may we show the VinUni logo?** VinUni's [Code of Conduct](https://policy.vinuni.edu.vn/all-policies/student-affairs-regulations-code-of-conduct/), item F1, forbids "using the VinUni name, logo or affiliation" without written approval. It does not say whether a course project counts, and our repository is public. Ask the instructor or Student Affairs. Without the logo, one line in `app/templates/base.html` becomes plain text.
- The photo on the login page belongs to VinUniversity too.
- Only the home page (the next booking and the list of rooms) and the calendar of all rooms update by themselves, once a minute. Every other page shows what was true when it was opened.

## Phase 4: librarian pages

### What librarians can do
| Page | Features | Requirement |
|---|---|---|
| Bookings | Today first. Choose the first and the last day, or a button such as "Next 7 days". Filter by room and person. One tab for each status with its number, a heading for each day, 25 bookings per page. See members, check-in, penalty and the full history of a booking. Edit or cancel it | FR11 |
| Rooms and amenities | Search, sort, add, edit, make inactive, delete. See the bookings that are still to come. Print a QR code poster for one room or for all | FR6, FR9 |
| Users | Search, change role and status, see penalties, lift a ban | FR8 (librarians can override) |
| Settings | All 15 settings of the booking rules | FR10 |

### How it works
- One check at the top of each file protects all pages in it: `check_role("Librarian")` in `app/admin.py` and `app/reports.py`. A test finds all addresses by itself, so a page added later is tested too.
- Librarians edit and cancel with the same pages and the same procedures as students. The booking rules also apply to them. The history shows who made the change.
- **Triggers write down who changed what** (since 31 Dec 2026). `Booking_Log` also has each change of the room or time, for example "A102, 31 Dec 14:00 to 15:00, moved to A104, 2 Jan 20:45 to 21:00". The new table `Admin_Log` has each change of a user's role, status or password and of a setting, with the old and the new value. For a password it only says that it changed. A `CHECK` constraint makes sure that each row is about one user or one setting.
- A trigger does not know who is logged in, because all librarians share one MySQL account. So the app and the procedures put the user's id in a variable of the connection, and the triggers read it. If somebody changes the database without the app, the row has no name.
- Librarians see the logs on the pages of a booking, a user and the settings. Their MySQL account can read them, but not change or delete a row.
- `sp_lift_ban` ends a ban by setting its end date to now, so the ban stays in the history. The librarian account cannot change the `Ban` table directly. Penalties from before that moment do not count toward the next ban.
- If a librarian cancels less than 30 minutes before the start, the person who booked gets the penalty. The page warns about this by name. After every change it asks the librarian to tell the person, because the app sends no messages.
- A room and its amenities are saved in one **transaction**, and so are the 15 settings: everything is saved, or nothing is.
- A room with bookings cannot be deleted: the **foreign key** refuses it, because the reports need the old bookings. The page offers to make the room inactive instead.
- Lists use `COUNT(*) OVER ()`, a **window function**, to get one page of rows and the total number in one query.
- The settings table stores text, so MySQL cannot refuse a typing mistake such as "2 hours". It would count as 0 or 2 and could block every booking. The page therefore checks each value before saving.
- Filters never become part of the SQL. The conditions are fixed texts in the code, and what the user types is sent separately as a value. Sorting uses a fixed list of columns.

### Test results
Measured on 29 Dec 2026, on MySQL 26.7.0 on Hieu's Mac.

| Check | Result |
|---|---|
| All app tests | 181 of 181 passed, in both driver modes. 55 are for the librarian pages |
| Students and staff on every librarian address | Always refused (403) |
| Account limits (`check_security.py`) | 31 of 31 passed |
| Ten bugs added on purpose | The tests caught nine. No test proved that a half-finished save is undone. One was added and catches the tenth |
| QR code read back by a program | Gives the right check-in address and code |
| Phone, 320 pixels wide, 5 of the pages | No sideways scrolling |

### Found and fixed while testing
A whole number with 30 digits in an address, for example `/bookings/999...9/edit`, crashed the MySQL driver and gave a "Something went wrong" page. It is now treated like any other number that does not exist or is too large. This also affected the student pages.

### Limitations to mention
- The person who booked does not get a message when a librarian changes or cancels the booking. The librarian has to write to them.
- Not in the logs: a new purpose or other people in a booking (only if somebody leaves it), changes of rooms and amenities, and who lifted a ban.
- The QR codes contain the address the app was opened at. Open the app at its final address before printing.
- The printed layout was checked on screen, not on paper.

## Phase 5: reports

### What the page shows
| Part | What it answers | Database part |
|---|---|---|
| Four main numbers, compared with the same number of days before | Are the rooms used more or less than before? | `vw_daily_room_usage`, `vw_room_open_minutes` |
| Two charts and a table per day | How many bookings were used, cancelled or missed each day? | `vw_daily_room_usage` |
| Busiest hours, as a table like a week calendar | When do we need more rooms? | `vw_hourly_usage` |
| Rooms, the most used first | Which rooms are popular, which are not? | `vw_room_open_minutes` with `RANK()`, a window function |
| Months and years | How does the use change? | `vw_monthly_usage` (`LAG()` and a running `SUM()`), `vw_yearly_usage` |
| People with the most penalties | Who causes the no-shows? | `vw_user_penalties` (`RANK()`) |

### How it works
- The page reads the views with its own MySQL account, `lib_report`. This account can read the six views and nothing else: not the tables, not the password hashes.
- **Room time used** is the booked time of used bookings divided by the opening hours. Each day counts with its own hours: 13 from Monday to Friday, 8 on a Saturday or Sunday. Both numbers are only about active rooms, and it uses the rooms and opening hours of today.
- **No-show rate** is the number of no-shows divided by all bookings, including cancelled ones.
- The default period is the last 30 full days. Today is not included, because its low numbers would look like a drop.
- A day without bookings is not in the view. The page adds it with zeros, otherwise the chart would hide it.
- The charts read their numbers from the table on the same page, so a chart and its table can never disagree.
- The first and the current month are marked, because they are not full months. "Change" compares only two full months that follow each other.

### Decisions
- There are two charts instead of one with two scales. Two scales in one chart can make unrelated lines look connected.
- We did not make a view for the room ranking. A view cannot take the dates that the librarian chooses, so the page ranks the rooms in its own query on top of two views.
- Blue means used, grey means cancelled and red means no-show. A program checked that color-blind people can tell the blue and the red apart, and every number is also written as text.

### Test results
Measured on 29 Dec 2026, on MySQL 26.7.0 on Hieu's Mac.

| Check | Result |
|---|---|
| Every number on the page calculated a second time in Python (`tests/test_reports.py`) | 30 of 30 tests passed, also with 5 closed rooms, other opening hours and bookings from more than a year ago |
| Ten different periods calculated again by a separate program | 0 differences |
| 1,089 odd pairs of dates in the address, for example the end before the start | No error page |
| What the account `lib_report` can read | Exactly the six views |
| Bugs added on purpose | The first tests missed 20 of 35. They were extended, and then caught 24 of 24 |
| Time for the longest period | About 0.15 seconds |

### Found and fixed while testing
- After a room was closed, "Room time used" was too high: its old bookings still counted, but its opening hours did not. With 5 closed rooms, the page showed 52.5% instead of 36.2%.
- "Change" compared the current month, which is not over yet, with a full month.
- The list of people with the most penalties ended at place 10 without saying that more people have the same number.

### Limitations to mention
- If the opening hours or the number of active rooms change, the room time of older days is calculated with the new values. Exact history would need a table with the old values.
- The sample data covers 60 days. At the demo in January, December is the only full month in it, so the "Change" column (`LAG()`) shows no number. With `DAYS_PAST = 100` in `generate_seed.py` it does: tried in a temporary database, 7,956 bookings, all 16 data checks passed.

## Calendar and time savers

### The calendar of all rooms
- The page "Calendar" answers two questions. **All day:** when is each room free on this day? **One time**, for example 14:00: which rooms are free then, and until when?
- There is one button for each day that can be booked, one for "All day" and one for each full hour. So every question takes one or two taps, and nothing has to be typed.
- All day shows one row for each room, like the day bars, with a line for each hour. Press on a free time and **drag** to choose from when to when, in steps of 15 minutes. The block stops at the next booking and at the longest booking that is allowed. Its two ends can be pulled, its middle moves it, and one tap takes one hour. The button below it opens the booking form with the room, the day and the time filled in.
- On a phone, 15 minutes are only 4 pixels wide. So there a tap on the row opens the booking form.
- One time shows the free rooms first, then the booked ones, each with "until 16:30". A tap on a booked room suggests the first free time after it.
- Past hours, and times that are still too far ahead, have stripes and cannot be chosen.
- The bars and the buttons for the time go from the opening to the closing time of the chosen day, so on a Saturday from 9:00 to 17:00.
- Librarians reach the calendar from their "Today" page. There, a tap shows the bookings of that room.
- `calendar()` in `app/home.py` needs one query for the rooms and one for all bookings of the day. The page is plain HTML and SVG, and each booked time in it also has its start and end as numbers. From these, `drag.js` works out the free time around the mouse, and `all-rooms.js` draws the block and its button. Without JavaScript, the name of the room still opens the booking form.
- The script only helps to choose. MySQL checks the time again when the user books.

### Changed after the first try of the online version (31 Dec 2026)
- **Drag instead of fixed hours.** Before, a tap in the calendar of all rooms could only choose one hour. Every other time had to be changed in the form. The week calendar on the booking page works the same way now, with the same script.
- **The time you choose is amber.** It was navy, and next to the grey-blue of the booked times it looked like one more booking. We measured five other colours against everything else in the bars, for normal sight and for three kinds of colour blindness. Amber kept the largest distance: 19 to the colour closest to it. For gold it was 17, orange 14, violet 10 and blue 6 (OKLab distance times 100).

### The week calendar on the booking page
- It shows one room: a column for every day that can be booked, with the booked times, the user's own bookings in all rooms, the current time and the chosen time.
- All columns have the same scale. On a Saturday and a Sunday, the hours before 9:00 and after 17:00 have stripes: the library is closed then.
- Dragging over a free time fills in the date, From and To. So does a tap, with the length the user chose before. If the free time there is shorter than that, the page says how many minutes are free.
- On a phone, a finger that moves over the calendar scrolls the page. So there a tap chooses the time, and From and To change its length.
- If the chosen time cannot be booked, the calendar turns it red and a sentence says why: booked, over, outside the opening hours, too long, a closed room, or no booking left. If the user has a booking in another room at the same time, the sentence only mentions it.
- `app/rooms.py` reads the booked times in one query and the user's limits in a second one. The page draws them as SVG with percentages, like the day bars. `calendar.js` draws the chosen time, and `drag.js` reads the mouse.
- If the user chooses another room, the script loads only the calendar of that room, not the whole page.
- Names and purposes of other people's bookings are never sent to the browser.
- Librarians see all bookings of a day as a map: one row for each room, and the colour is the status. The mouse shows the time, number and name, and a click opens the booking. A period of more than 7 days is a list.
- Librarians can correct the status of a booking, for example if a group was there but forgot to check in. `sp_set_booking_status` checks the rules and gives or takes back the penalty, and `Booking_Log` shows who did it.
- For librarians, the page of one booking shows the room from Monday to Sunday of that week, with this booking in yellow. It is only to look at.
- A day is crossed out if the user has no booking left on it. The page and the booking rule count with the same database function, `fn_bookings_made`, so they always agree.
- The calendar only shows information. The stored procedure still decides, because somebody else can book in the meantime.
- Keyboard and screen reader users use the normal date and time fields. Each day has its booked times as text.

### Other time savers
| Feature | How it works |
|---|---|
| Other times if a search finds nothing | Asks `sp_search_rooms` again for times up to 3 hours earlier and later and for the next 7 days, and shows up to five that have a free room. No booking rule is repeated in Python: a time that the procedure refuses is left out |
| Free rooms after a refusal | If the chosen room is taken, closed or too small, the page shows up to 6 rooms that are free at this time and large enough, the smallest first. One tap chooses a room, and everything typed stays. The rooms come from `sp_search_rooms` too |
| Suggested hour | The booking page starts with the first hour in which the chosen room is free, the user has no other booking, and the limits allow one more |
| "To" follows "From" | Changing the start keeps the length of the booking. "To" offers only times up to the longest booking that is allowed |
| Bookings left | The booking page says how many bookings the user has made in each week, for example "1 of 4" |
| Warning before the form | The home page, the calendar, the search and the booking page say if the user is banned or has used all bookings for the chosen day. They link to the next day that is possible, and show no "Book" buttons until then |
| Size of the group | While the user types, the page counts the people and says if they are too many for the room |
| Other free rooms | A link next to the room in the booking form. It shows the same search again: time, number of people, equipment and order |
| Smallest rooms first | The search sorts by size, so a group of 3 does not take a room for 8 people. Sorting by name or floor is possible too |
| Copy the details | After booking, one button copies the room, the day and the time for a chat |
| Check-in page | Shows the next booking and, on its day, from when to when to check in |
| People you booked with before | Buttons add or remove the email addresses of up to 8 people, the most frequent first. They are only people whom the user added before, so the page never shows an address that the user did not know |
| Home page and calendar stay up to date | Every minute, `home.js` loads the page again in the background and replaces only the next booking and the list of rooms. It does nothing while the tab is hidden |
| My bookings | Shows from when to when to check in, and the button only during this time. "Add to calendar" makes a file (.ics) for a calendar app, with a reminder when check-in opens. "Book again" fills in the form with the same room, people and time on the next same weekday |

These features need no new table. The scripts are plain JavaScript without a library, and every page also works without them.

### Test results
| Check | Result |
|---|---|
| Calendar of one room compared with the search procedure, for every quarter of an hour of a whole week | 392 of 392 times agree |
| Calendar of all rooms compared with the search procedure: 19 rooms, 8 days, every quarter of an hour | The same free times for every room on every day |
| Dragging, in the browser: the free times of the script compared with the search procedure, for 19 rooms, 8 days and every quarter of an hour | 7,904 of 7,904 agree |
| 912 random taps and drags in the calendar of all rooms, also at the ends of the block and beyond the bar | All 403 times that the script allowed are free in MySQL, and 15 to 120 minutes long |
| 600 random taps and drags in the week calendar of 10 rooms | The same for all 293 times that it allowed |
| First and last possible start, at 8 different clock times, for example one second after opening | Correct |
| Search with nothing to suggest (the slowest case, 32 calls) | 0.17 to 0.34 seconds, on a busy computer |
| Bookings counted by the function and by Python, for more than 100 people and 3 weeks | 0 differences |
| Ten requests at the same time from a user who may make 2 more bookings | Exactly 2 accepted |
| Check-in times on the card compared with `sp_check_in`, one second around both ends | The same answers |
| Calendar file | Read correctly by the calendar software of macOS |
| Time for a page, before the new design | Home 31 ms, My bookings 23 ms, calendar file 16 ms. The calendar of all rooms takes about as long as the home page |
| Bugs added on purpose in the home page, search, cards and people buttons | The tests caught all 62 |
| Bugs added on purpose in the calendar of all rooms | The tests caught 42 of 46. We added tests for the other 4, and now they catch all |
| Bugs added on purpose in the changes after the check with published guides | The tests caught 34 of 35. We added a test for the other one |
| All app tests, before the new design | 368 of 368 passed, in both driver modes, in the evening and after midnight. In the last minutes before midnight, a few of them skip themselves. The newest numbers are in "Checks of the new design" |
| Account limits (`check_security.py`), 31 Dec 2026 | 45 of 45 passed. 8 are new, for `Admin_Log` and new passwords |
| Automatic check of the changed pages, 320 to 1,024 pixels wide | Nothing wider than the screen, no weak contrast, no button smaller than 44 pixels, no field without a label |

### Found and fixed while testing
- During the first minute after a quarter of an hour, the page still offered the time that had just passed.
- The suggested hour could be at the same time as the user's own booking in another room.
- Some Windows computers send `.js` files with the wrong type. With our security headers, the browser would then refuse all scripts. The app now sets the types itself.
- After the Back button, the calendar could belong to another room than the one in the list, so the page could call a booked time free.
- On the last day that can be booked, the page suggested an hour that the procedure refused.
- On the same day, the ends of a dragged time could not be pulled if it ended after the last possible start.

### Usability check, for the usability section
Common tasks of a member and a librarian were tried in a browser at phone and desktop size. This was done with an AI tool, not with real users, so please do not write that students tested the app. Letting two or three classmates book a room before the deadline would be a better test.

| Problem | What we changed |
|---|---|
| On a phone, the reason for a refused search was above the visible part of the page | It is next to the results |
| The sentence about the chosen time was below the calendar | It is above it, and stays in view while scrolling |
| "The room is already booked" was a dead end | The page shows rooms that are free at this time |
| Banned users, and users without a booking left, learned it only after filling in the form | Four pages say it before |
| "Members must be different registered users, without the creator" was hard to understand | "Add each person only once, without the person who books" |
| A wrong room code and a wrong time gave the same answer at check-in | The message names both, and the page shows the next booking |

### Usability check with published guides, 30 Dec 2026
Every page was checked as a member and as a librarian, at phone and desktop size. The guides were Nielsen's 10 usability heuristics, the accessibility standard WCAG 2.1 (level AA), and checklists for mental effort and visual design. They come from the public collection [awesome-ux-skills](https://github.com/tommyjepsen/awesome-ux-skills). This was also done with an AI tool, not with real users.

| Guideline | Problem | What we changed |
|---|---|---|
| WCAG 2.4.7, visible focus | A pale glow was the only sign of which field or button the keyboard is on | A blue line of 3 pixels around it |
| WCAG 1.4.1, not only colour | "Free" and "Cannot be booked" were two light colours that look the same in grey | "Cannot be booked" has stripes |
| WCAG 1.4.11, contrast in pictures | "Booked" on "Free" had a contrast of 2.99 to 1. The standard asks for 3 to 1 | 3.29 to 1 |
| WCAG 1.4.12, wider letters | With wider letters, the phone menu cut off "Check in", and the week calendar showed "0:00" for "10:00" | Both have enough space |
| WCAG 2.4.4, clear links | Four links were called "Edit", and every room had a link "10:00" | A screen reader also hears the room, the day and the time |
| Heuristic 1, show where the user is | On the booking pages, no item in the menu was marked | The item that the page belongs to is marked |
| Heuristic 5, prevent errors | "Check in" was there all day, but it only works around the start | The button is there only while check-in is open. On the home page it appears by itself |
| Heuristic 5, prevent errors | The search accepted one person, but a booking needs at least two | The search starts with the smallest group from the settings |
| Heuristic 6, do not make the user remember | On a phone, the chosen room and time are far above "Confirm booking" | They are repeated next to the button |
| Heuristic 8, only what matters | Two notes stood above the bookings, and the pages used 15 text sizes | One note is below the bookings, and there are 8 text sizes |
| Heuristic 9, explain errors | The title of an error page was "Error 404" | It says what went wrong and what to do |
| Heuristic 9, explain errors | After a wrong password, nobody could see the typing mistake | "Show password". The cursor is already in the password field |
| Pictures fit the numbers | When only about 8% of the room time is used, the line on the reports page was flat, and the table of the busiest hours had only two colours | The scale follows the largest number |

Left out on purpose: "Forgot password" would need emails. Since 31 Dec 2026, a librarian can give out a new password. Wrong fields are not marked in red, because the message already names the problem.

### Click through this before the demo
The tests check what the server sends, but they do not run the scripts in the browser. These steps take about ten minutes:
1. On the home page, search for tomorrow, 14:00 to 15:30, 4 people. Tap "TV screen": the list of rooms changes, but the page does not load again. The smallest rooms come first.
2. Open "Book" for a room and drag over a free time in the calendar. Date, From and To change, and the sentence says "This time is free." The same sentence with the name of the room is next to "Confirm booking".
3. Tap a short gap between two bookings. The sentence says how many minutes are free.
4. Choose another room: its drawing and calendar appear. Open "My bookings" and press Back. The list and the calendar show the same room.
5. Change From. To moves along.
6. Tap a person you booked with before. The address appears in the box, and the number changes.
7. Send the form for a time that is taken. Free rooms appear. Tap one: the room changes, and the purpose is still there.
8. Confirm the booking. The next page says "Your room is booked" and until when you can cancel without a penalty. Press "Copy details" and paste them into a chat.
9. Leave the home page open and book a room for now with another account. Within a minute, the list changes by itself.
10. Open "Calendar", choose tomorrow and 14:00. The free rooms come first. Choose "All day", press on a free time and drag to the right: an amber block grows in steps of 15 minutes, and stops at the next booking or after 120 minutes. Pull one of its ends, then press the button below it: the booking form has the room, the day and the time.
11. Log out, type a password and choose "Show password". The password can be read, and the login works.
12. As a librarian, open "Bookings". Choose a From date after the To date and leave the field: the To date moves along. Tap the tab "No-show": only these bookings stay, and the dates are kept.
13. Open the reports and point at a bar. The number appears.
14. Open the page of a user and give out a new password. It is shown once. Log in with it, and choose your own password under your name.
15. As a member of a booking that somebody else made, open "My bookings" and press "Leave". The librarian's page of this booking says so under "What happened".
16. Move a booking to another time. The same page has the old and the new time.
17. Open "Calendar" and choose a Saturday. The day goes from 9:00 to 17:00 only. In the booking form, the other hours of the Saturday have stripes.
18. Type a wrong password five times. The sixth time, the page asks you to wait.

### Limitations to mention
- The calendar file is a copy. If the booking changes, the event in the calendar app does not.
- One person can book two rooms for the same time. No rule in the README forbids it. The calendar only warns about it.
- Two people who fill in the form at the same time both see the room as free. The procedure accepts only the first one.
- If nobody checks in, the room search offers the room again 10 minutes after the start. The calendar shows it as booked for up to a minute longer, because it waits for the event.

## The real rooms

The sample data has the library's 19 real group discussion rooms. `generate_seed.py` reads them from `database/discussion-rooms.csv`. Only the rooms are real: users, bookings, check-in codes, and which rooms are popular are invented.

### Compared with the library's website
Read on 30 Dec 2026: the [room booking page](https://library.vinuni.edu.vn/room-booking/), the [opening hours](https://library.vinuni.edu.vn/about-us/hours-and-access/) and the [Library Access & Services Policy](https://policy.vinuni.edu.vn/all-policies/library-policies-for-users/).

**The same:** the 19 rooms with their names and floors, at most 2 hours, 2 bookings a day and 4 a week, 7 days ahead, at least 2 people, released after 10 minutes, only for studying, students and staff can book.

| Different | Library | Our app |
|---|---|---|
| Opening hours | Monday to Friday 8:30 to 21:00, Saturday and Sunday 9:00 to 17:00. The policy, which our README quotes, still says 8:00: the library [changed it on 7 Dec 2026](https://library.vinuni.edu.vn/newss/library-announcement-library-new-opening-hours/) | Weekends the same. Monday to Friday 8:00 to 21:00, as the policy says. A librarian can change these hours on the Settings page, but not for single days |
| Holidays | Closed on national holidays, other hours in summer | No such days. A librarian can only make rooms inactive |
| Who the limits count for | The group | The person who books |
| One person alone in the room for more than 10 minutes | [Another group may take the room](https://library.vinuni.edu.vn/services/borrow-and-request/undergraduate-and-staff/) | The booking form and the QR posters say it, but the app cannot check it |
| Size of 11 rooms | See the next table | The list `discussion-rooms.csv` |

**Only in our app:** penalties for late cancelling and no-shows, the ban after 3 penalties, check-in from 10 minutes before the start, and times in steps of 15 minutes. These are our own design, not rules of the library.

The QR posters also show rules from the library's policy: quiet, no food, closed drinks.

| Room | People in our list | Seats on the website |
|---|---|---|
| A104, A105, A110, A112 | 5 | 4 |
| A111 | 8 | 4 |
| A212, A213, A214, A215 | 3 | 4 |
| A216, A217 | 4 | 6 |

The website also names a flipchart in most rooms on floor 1 and a whiteboard in the rooms on floor 2. Our list only counts boards, and the app calls them all "Whiteboard".

### Decision: a second board is an amenity of its own
A107 and A113 have two boards. `Room_Amenity` only says that a room has something, not how many. We added the amenity "Second whiteboard", so the tables stay as they are, and a group that needs two boards can search for it. The other way is a column `quantity` in `Room_Amenity`. It is the better choice if the library wants to count its equipment.

### Test results, 29 Dec 2026
| Check | Result |
|---|---|
| All app tests | 332 of 332 passed, in both driver modes |
| `check_seed.sql` on the new data | 16 rules, 0 problems |
| `check_security.py` | 37 of 37 passed |

One new test compares every room in the database with the list. It fails if somebody changes the list and forgets to run the generator.

Ten tests book a room for a few minutes from now. Late in the evening such a booking would end on the next day, and the constraint `chk_booking_same_day` refuses it. These tests are now skipped at that time and say why. The 332 were run with a clock that is 7 hours behind.

## Backup and restore

`database/backup.sh` writes the whole database into one private SQL file, and `backup.sh restore <file>` brings it back (see [database/README.md](../database/README.md#back-up-and-restore)).

- **Checked on 31 Dec 2026, on macOS:** after a restore into the same database and into a second one, all tables had the same checksums, and all views, procedures, functions, triggers and the event were there. Every check of `check_security.py` passed, booking worked, and the event ran. A backup made while another program wrote rows was still consistent. A wrong name, a missing, empty or incomplete file: nothing was deleted.
- **Limits:** the passwords in a backup only work with the same `PASSWORD_KEY`, which is not in the file. The online database is not backed up: it has no address on the internet, so the script cannot reach it. Nobody makes a backup automatically.

## The online version

How it works and how to use it is in [online.md](online.md). These are the reasons and results.

### Decisions
- **Railway as the host.** It runs the official image of MySQL 26.7.0, so the online database is built by the same scripts as ours. It has a location in Singapore, and a trial of 30 days without a credit card in which the app never sleeps. On 30 Dec 2026, the free plan of Render slept after 15 minutes and lost its files, so MySQL would have needed a paid plan. Aiven had stopped its free MySQL nine days before.
- **MySQL has no address on the internet.** Only the app reaches it, through the private network of the host.
- **waitress instead of Flask's own server.** Flask's documentation says that its own server is only for development.
- **The database builds itself.** After an upload of new SQL files, MySQL runs our `reset_db.sh`. Nobody has to open a connection to the online database, and no setup password leaves the host.
- **Only made-up people are online**, with a private password for the demo accounts. The login page asks people not to use their VinUni password.

### Speed: one connection per page
The app used to open a new connection for every query. On one computer nobody notices that. Online, the app and MySQL run on two computers, and every message between them takes time:

| | On Hieu's Mac | Online |
|---|---|---|
| One query on an open connection | 0.3 ms | 9 ms |
| A new connection | 5 ms | 57 to 97 ms |

The home page had 8 queries and the report page 13. Now all queries of a page share one connection for each MySQL account. Only the procedures still get their own, because in one of the driver's two modes, the statement after `sp_create_booking` fails. The time of the pages, measured inside the online server, one run each:

| Page | Before | After |
|---|---|---|
| Home | 1,366 ms | 530 ms |
| Search for free rooms | 1,120 ms | 487 ms |
| Calendar of one day | 684 ms | 229 ms |
| My bookings | 685 ms | 192 ms |
| Reports | 2,401 ms | 1,119 ms |
| All 27 pages and forms of the check | 16.2 s | 8.9 s |

On the Mac, 15 pages together went from 792 ms to 380 ms.

### Test results, 30 Dec 2026
| Check | Result |
|---|---|
| All tests on a second MySQL 26.7.0 with the settings of the online version: case-sensitive table names like on Linux, accounts that may connect from anywhere, 64 MB cache | 439 of 439 passed |
| All tests with the driver's other mode (pure Python) | 438 of 438 passed, before the last test was added |
| Inside the online server: log in with the three demo accounts, open the pages, register, book and cancel | No errors. The staff account gets "403" on a librarian page |
| QR codes online | They open the https address of the online version |
| The event that closes expired bookings | It runs: no expired booking was still open |
| New data and a new app, uploaded directly after each other | The app waited for MySQL. Both were ready after 90 seconds |
| Restart of MySQL | Ready after about 10 seconds, and it kept the database |
| Memory and disk | MySQL 208 MB, app 82 MB, disk 178 of 500 MB |

### Found and fixed while going online
- The app gave up when MySQL was not ready yet. Now it waits.
- We wanted to save memory by switching off MySQL's binary log. Then 28 to 38 tests failed: this version sometimes stored 0 instead of NULL as the user in `Booking_Log`, and the foreign key refused it. With the binary log on, they all pass, so it stays on.
- Two tests failed only at certain moments: one between 15:30 and 16:00, one when the clock moved on to the next second between two requests. Both were mistakes in the tests, not in the app.

### Limitations to mention
- Anybody who knows the address can register with a made-up address that ends in `@vinuni.edu.vn`. A real version would send an email to check it, or use the university's own login.
- There is no backup of the online database, and there is only one server for each part.

## Our own strict review (31 Dec 2026)

We went through the whole website as a strict professor, a security manager, a marketing manager, a web designer and a customer. We also attacked a private copy of it, with its own database. This is what we found and changed:

| What we found | What we changed |
|---|---|
| Your own bookings had almost the same colour as a free time (OKLab distance 5, for some colour-blind people 3) | A stronger blue, with a distance of at least 17 to every other colour in the bars, and the word "You" |
| On a laptop screen (1,280 by 820 pixels), the calendar showed 5 of 19 rooms | Lower rows, and the floor is in the row of the hours: 9 rooms |
| Somebody who had chosen a room and a time still had to scroll past the calendar to the two empty fields. "Purpose" was 1,191 pixels down, on a phone 1.6 screens | Step 1 is one line with "Change". It opens by itself if something is wrong with the time. "Purpose" is 447 pixels down, on a phone 0.5 screens |
| The first room on the home page could be one without a free hour left | The room that can be booked soonest comes first |
| After registering, everything had to be typed again | Registering also logs in |
| "Not registered, please check the spelling" did not help if a friend had no account | The message also has the link to register |
| Visitors saw nothing before they had an account | The login page says how many rooms are free now. A shared link shows a text and a picture |
| 100 wrong passwords in 11 seconds, and nothing happened | After 5 wrong passwords, a user has to wait a minute. It counts for the user, not for the typed address, because MySQL also finds the address with other capital letters or accents |
| A copied login cookie worked for up to 31 days, also after logging out | A login ends after 12 hours. Online, browsers only use https |
| Online, all demo accounts had the same easy password | The librarians have their own strong one |
| A forgotten password meant a lost account, and nobody could change a password | Everybody can change the password under their name. A librarian can give out a new one, which is shown once |
| Whoever was added to a booking could not get out | Members can leave, as long as enough people stay (rule 8) |
| A penalty for late cancelling could be avoided: move the booking to another day, then cancel it | In the last 30 minutes, only a librarian can still move a booking to a later time (rule 14) |
| Nobody could see who moved a booking, made somebody a librarian or changed a rule | Triggers write it down, and librarians can read it: see "What librarians can do" |
| The library closes at 17:00 on weekends, our app at 21:00 | Weekends have their own opening hours |
| The room search read all 55,000 bookings of the large test database, although we knew a faster way | It uses an index now, and is 13 to 16 times faster there: see [performance.md](performance.md#changed-on-31-december-the-room-search-uses-the-index) |
| There was no backup | A script writes and restores one: see "Backup and restore" |

**Not changed:** email addresses are not checked. We could register as anybody with an address that ends in `@vinuni.edu.vn`. A real version would send an email, or use the login of the university.

**Limits of these changes:**
- A new password does not log out other devices at once. They are logged out 12 hours after their login.
- Somebody who types five wrong passwords for another person every minute keeps this person from logging in. Without the pause, a program could try thousands of passwords, which is worse.
- Nobody is asked before being added to a booking. They can only leave it afterwards.

**What was already fine:** no known security problems in the packages of the app (looked up in the OSV database), the time of a login does not show who is registered (109 ms for both), the ER diagram has every column, and no page crashed.

Code to know:
- `must_wait()` in `app/auth.py`: the last wrong passwords are in memory (a `deque`). After a restart of the app the list is empty. With several servers, it would have to be in the database.
- `load_user()`: the time of the login is in the signed session. We first used a setting of Flask, but a test showed that Flask makes the cookie new again whenever a page saves something in it.
- `sp_set_password`: the user, or a librarian for somebody else. Every new password gets a new random IV.
- `sp_leave_booking`: refuses if the group would be too small. So the database never holds a booking that breaks rule 8.
- `fn_open_time(day)` and `fn_close_time(day)`: the opening hours of that day. `sp_check_booking_time` uses them for new and changed bookings. A booking that exists already stays, also if the library changes its hours afterwards.
