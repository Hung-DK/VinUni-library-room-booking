# The online version

The app also runs online, on [Railway](https://railway.com). It has its own database with made-up people and never sees the data on your computer. Hieu has the address and `online.env`, the file with the passwords of the online version. That file is never committed.

## How it works

One Railway project with two services, both in Singapore:

| Service | What runs there | Files |
|---|---|---|
| `app` | The web app, with waitress instead of Flask's own server, which is only for development | `Dockerfile`, `online.py` |
| `mysql` | MySQL 26.7.0 with a disk of 500 MB | `database/Dockerfile`, `database/start_online.sh` |

The app reaches MySQL through Railway's private network. MySQL has no address on the internet.

It is the same code as on your computer, with these differences:

- There is no `.env` file. Railway passes the settings as environment variables.
- The app runs on another computer than MySQL, so the four MySQL accounts may connect from anywhere in the private network (`DB_ACCOUNT_HOST=%`). On your computer they may only connect from `localhost`.
- The demo accounts have private passwords in `online.env`: `DEMO_PASSWORD` for students and staff, and a strong `LIBRARIAN_PASSWORD` for the librarians, because they can change everything. The one in this repository is public.
- The login cookie is only sent over https, and search engines are told not to list the site.
- MySQL builds the database with `reset_db.sh` when its disk is empty, or when the SQL files are not the ones it was built with. A normal restart keeps the database.

## Put a new version online

You need the [Railway command line tool](https://docs.railway.com/cli). Once: `railway login`, and `railway link` in the repository folder. Then `deploy.sh` uploads the last commit of `main`. Other branches, and changes that are not committed, stay on your computer.

```bash
./deploy.sh app         # the web app. The data stays as it is
```

```bash
./deploy.sh database    # MySQL with new sample data. DELETES everything that was entered online
```

A new version of the app replaces the old one only when its login page answers. After `./deploy.sh database`, the pages show an error for about a minute, until MySQL has built the database.

**On the morning of the demo, run `./deploy.sh database`.** The sample data is made around the current time, and bookings reach only 7 days ahead.

If something does not work, look at the log:

```bash
railway logs --service app
```

## Costs, and how to take it offline

The trial of Railway gives 5 dollars for 30 days, until about 29 January 2027, without a credit card. Both services together need about 0.3 GB of memory, which is 3 to 4 dollars a month. After the trial, the free plan puts services to sleep when nobody uses them for some minutes. We have not tried how well the app wakes up.

To take the app offline, run `railway down --service app`. `./deploy.sh app` puts it back. To remove everything, delete the project on the Railway website.

## What is not protected

- Anybody who knows the address can register with a made-up address that ends in `@vinuni.edu.vn`. The app sends no email to check it.
- After 5 wrong passwords, a user has to wait a minute. That slows down guessing, but an easy password is still a risk.

So **never put real people online**, for example a class list, and do not use your real password there. The login page says so too.

## Set it up from the beginning

1. On the Railway website, create a project with two empty services, `mysql` and `app`. In the settings of both, choose Singapore as the only region: the trial allows one, and Railway refuses an upload with two.
2. Add a volume to `mysql` with the path `/var/lib/mysql`. Check that it is in Singapore too.
3. In the settings of `app`, enter `/login` as the healthcheck path.
4. Enter these variables. Make a new random value for every password and key, and save them in `online.env`:

   | Service | Variables |
   |---|---|
   | `mysql` | `DB_HOST=localhost`, `DB_USER=root`, `DB_NAME=library_room_booking`, `DB_ACCOUNT_HOST=%`, `MYSQL_ROOT_HOST=localhost`, `MYSQL_ROOT_PASSWORD` and the same value as `DB_PASSWORD`, `PASSWORD_KEY`, `DB_ADMIN_PASSWORD`, `DB_MEMBER_PASSWORD`, `DB_LIBRARIAN_PASSWORD`, `DB_REPORT_PASSWORD` |
   | `app` | `DB_HOST=mysql.railway.internal`, `DB_NAME=library_room_booking`, `SECRET_KEY`, and the same `PASSWORD_KEY`, `DB_MEMBER_PASSWORD`, `DB_LIBRARIAN_PASSWORD` and `DB_REPORT_PASSWORD` as above |

5. Run `./deploy.sh database`, then `./deploy.sh app`. The app waits until MySQL is ready.
6. Create an address: `railway domain --service app`.
