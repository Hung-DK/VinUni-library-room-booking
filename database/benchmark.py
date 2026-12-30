"""Measure what the five indexes in views.sql do on a large database.

Builds two databases with the same data and compares them:
    library_bench_before   without the indexes in views.sql
    library_bench_after    with them
It never touches another database. The results go to docs/performance/, and
docs/performance.md explains them.

Run from the repository root:
    .venv/bin/python database/benchmark.py                  # build, then measure
    .venv/bin/python database/benchmark.py --measure-only   # measure again
    .venv/bin/python database/benchmark.py --drop           # delete both databases

It connects as DB_USER, because it creates databases. The app never does that.
"""

import argparse
import json
import platform
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter

import mysql.connector
from dotenv import dotenv_values

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))           # to import from app/
from app.rooms import AMENITIES         # noqa: E402  (a part of the "my bookings" query)

ENV = dotenv_values(ROOT / ".env")
RESULTS = ROOT / "docs" / "performance"

BEFORE, AFTER = "library_bench_before", "library_bench_after"
DAYS_PAST = 700         # gives about 55,000 bookings
WARM_UP = 5             # runs that are not counted
RUNS = 20               # runs that are counted, for each database
INSERT_ROWS = 500       # bookings in one INSERT


# ---------- Build the two databases ----------

def connect(database=None):
    return mysql.connector.connect(
        host=ENV["DB_HOST"], user=ENV["DB_USER"], password=ENV["DB_PASSWORD"],
        database=database, time_zone="+07:00", autocommit=True)


def rows_of(connection, sql, values=()):
    cursor = connection.cursor()
    cursor.execute(sql, values)
    rows = cursor.fetchall() if cursor.with_rows else []
    cursor.close()
    return rows


def drop(database):
    """The only place that deletes a database, so the check is here."""
    if database not in (BEFORE, AFTER) or database == ENV["DB_NAME"]:
        sys.exit(f"error: this script may not delete {database}")
    connection = connect()
    rows_of(connection, f"DROP DATABASE IF EXISTS {database}")
    connection.close()


def run_mysql(database, sql):
    """Run a script with the mysql program, because only that knows DELIMITER.
    The password goes through a private temporary file, as in reset_db.sh."""
    password = ENV["DB_PASSWORD"].replace("\\", "\\\\").replace('"', '\\"')
    with tempfile.TemporaryDirectory() as folder:
        options = Path(folder) / "options.cnf"
        options.write_text(f'[client]\nhost={ENV["DB_HOST"]}\nuser={ENV["DB_USER"]}\n'
                           f'password="{password}"\n', encoding="utf-8")
        result = subprocess.run(
            ["mysql", f"--defaults-extra-file={options}", "--default-character-set=utf8mb4",
             "--init-command=SET time_zone='+07:00'", "--batch", "--skip-column-names", database],
            input=sql.encode("utf-8"), capture_output=True)
    if result.returncode != 0:
        sys.exit(f"error in {database}: {result.stderr.decode()}")
    return result.stdout.decode()


def read(file):
    return (ROOT / file).read_text(encoding="utf-8")


def without_indexes(views):
    """views.sql without its CREATE INDEX statements."""
    views, removed = re.subn(r"^CREATE INDEX [^;]*;", "", views, flags=re.MULTILINE)
    if removed != 5:
        sys.exit(f"error: expected 5 CREATE INDEX statements in views.sql, found {removed}")
    return views


def load(database, seed):
    """The same files in the same order as reset_db.sh, without security.sql."""
    # The event is created switched off, so the data never changes. Switching it off
    # afterwards is too late: a new event runs immediately.
    schedule = "ON SCHEDULE EVERY 1 MINUTE"
    procedures = read("database/procedures.sql")
    if procedures.count(schedule) != 1:
        sys.exit("error: the event in procedures.sql has changed")
    procedures = procedures.replace(schedule, schedule + " DISABLE")
    views = read("database/views.sql")
    if database == BEFORE:
        views = without_indexes(views)
    key = f"SET @password_key = X'{ENV['PASSWORD_KEY'].encode('utf-8').hex()}';\n"
    run_mysql(database, key + "\n".join([read("database/schema.sql"), seed, procedures, views]))


def build_both():
    with tempfile.TemporaryDirectory() as folder:       # the large file never enters the repository
        file = Path(folder) / "seed.sql"
        subprocess.run([sys.executable, ROOT / "database" / "generate_seed.py",
                        "--days-past", str(DAYS_PAST), "--output", file], check=True)
        seed = file.read_text(encoding="utf-8")
    for database in (BEFORE, AFTER):
        drop(database)
        connection = connect()
        rows_of(connection, f"CREATE DATABASE {database} "
                            "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        connection.close()
    with ThreadPoolExecutor() as pool:                  # both at the same time
        list(pool.map(load, (BEFORE, AFTER), (seed, seed)))

    problems = run_mysql(AFTER, read("database/check_seed.sql"))
    counts = [int(line.split("\t")[1]) for line in problems.splitlines()]
    if len(counts) != 16 or any(counts):
        sys.exit(f"error: check_seed.sql found problems:\n{problems}")
    print("check_seed.sql: 16 checks, 0 problems")


# ---------- The queries ----------

def cut(file, start, end):
    """The text of a project file from start up to end. The queries are read from
    the code, so they are always the ones the project runs."""
    text = read(file)
    if text.count(start) != 1:
        sys.exit(f"error: {file} has changed, cannot find: {start}")
    first = text.index(start)
    return text[first:text.index(end, first)].replace(" INTO v_count", "")


def literal(value):
    """A value as SQL text, with the same type as the variable it replaces."""
    if isinstance(value, datetime):
        return f"TIMESTAMP'{value}'"
    if isinstance(value, date):
        return f"DATE'{value}'"
    return f"'{value}'" if isinstance(value, str) else str(value)


def fill(sql, *values, **variables):
    """Put values in the place of %s, and of the variables of a procedure."""
    for value in values:
        sql = sql.replace("%s", literal(value), 1)
    for name, value in variables.items():
        sql = re.sub(rf"\b{name}\b", literal(value), sql)
    return sql.strip()


def choose_parameters(connection):
    """Realistic values, taken from the data, so both databases get the same ones."""
    def first(sql):
        return rows_of(connection, sql)[0][0]

    # The moment the event has work to do: the first upcoming booking gets no check-in
    now = first("SELECT MIN(start_time) + INTERVAL 10 MINUTE FROM Booking WHERE status = 'Confirmed'")
    start = datetime(now.year, now.month, now.day, 14) + timedelta(days=1)
    return {"now": now,
            "start": start,                                 # tomorrow, 14:00 to 15:00
            "end": start + timedelta(hours=1),
            "room": first("SELECT room_id FROM Booking GROUP BY room_id ORDER BY COUNT(*) DESC, room_id LIMIT 1"),
            "user": first("SELECT user_id FROM Booking GROUP BY user_id ORDER BY COUNT(*) DESC, user_id LIMIT 1"),
            "people": 4,
            "amenities": "[1, 2]",                          # TV screen and whiteboard
            "first_day": now.date() - timedelta(days=30),   # the 30 days the reports page shows
            "last_day": now.date() - timedelta(days=1),
            "booking": first("SELECT MAX(booking_id) FROM Booking WHERE status = 'Completed'")}


def make_queries(p):
    """Three groups of queries: {group: {name: SQL}}."""
    procedures = "database/procedures.sql"
    main = {
        "Overlap check": fill(
            cut(procedures, "SELECT COUNT(*) INTO v_count FROM Booking\n    WHERE room_id", ";"),
            p_room_id=p["room"], p_booking_id=0, v_day=p["start"].date(),
            p_start=p["start"], p_end=p["end"]),
        "Room search": fill(
            cut(procedures, "SELECT r.room_id, r.room_name, r.floor, r.capacity,", ";"),
            p_start=p["start"], p_end=p["end"], p_min_capacity=p["people"],
            p_amenity_ids=p["amenities"]),
        "My bookings": fill(
            cut("app/bookings.py", "SELECT b.booking_id, r.room_name, r.floor, r.capacity, {AMENITIES},\n"
                "               b.start_time", '"""').replace("{AMENITIES}", AMENITIES),
            p["user"], p["user"], p["user"]),
        "No-show event": fill(
            cut(procedures, "SELECT booking_id, user_id FROM Booking", ";")),
        "Daily report": fill(
            cut("app/reports.py", "SELECT u.usage_date, SUM(u.total_bookings)", '"""'),
            p["first_day"], p["last_day"]),
    }

    # Queries of the project for the indexes that the main five do not need
    history = cut("app/admin.py", "SELECT l.new_status, l.changed_at", '",')
    other = {
        "Weekly limit": fill(
            cut(procedures, "SELECT COUNT(*) INTO v_count FROM Booking\n    WHERE user_id", ";"),
            p_user_id=p["user"], p_booking_id=0, p_days=7,
            p_first_day=p["start"].date() - timedelta(days=p["start"].weekday())),
        "Ban check": fill(
            cut(procedures, "SELECT COUNT(*) INTO v_count FROM Ban", ";"), p_creator_id=p["user"]),
        "Booking history": fill(re.sub(r'"\s*"', "", history), p["booking"]),  # joins the Python strings
    }

    # NOT queries of the project. Each one changes one thing, to show its effect.
    daily_usage = cut("database/views.sql",
                      "SELECT DATE(b.start_time) AS usage_date,\n       r.room_id", ";")
    first, last = literal(p["first_day"]), literal(p["last_day"])
    variants = {
        "Room search, with a hint": main["Room search"].replace(
            "SELECT 1 FROM Booking b", "SELECT /*+ SEMIJOIN(FIRSTMATCH) */ 1 FROM Booking b"),
        "No-show event, 10 instead of fn_setting()": main["No-show event"].replace(
            "fn_setting('noshow_grace_minutes')", "10"),
        "Report view, condition on DATE(start_time)": daily_usage.replace(
            "GROUP BY", f"WHERE DATE(b.start_time) BETWEEN {first} AND {last}\nGROUP BY"),
        "Report view, condition on start_time": daily_usage.replace(
            "GROUP BY", f"WHERE b.start_time >= {first} AND b.start_time < {last} + INTERVAL 1 DAY\n"
                        "GROUP BY"),
    }
    return {"main": main, "other": other, "variants": variants}


# ---------- Measure ----------

def rows_read(connection, sql):
    """How many rows MySQL reads from tables and indexes for this query."""
    rows_of(connection, "FLUSH STATUS")
    rows_of(connection, sql)
    return sum(int(value) for _, value in rows_of(connection, "SHOW SESSION STATUS LIKE 'Handler_read%'"))


def summary(times):
    return {"median_ms": round(median(times), 3), "min_ms": round(min(times), 3),
            "max_ms": round(max(times), 3), "all_ms": " ".join(f"{time:.3f}" for time in times)}


def time_both(connections, action):
    """Time action(connection) on both databases, in turns, and in a different
    order every time. Returns the counted times in milliseconds."""
    times = {BEFORE: [], AFTER: []}
    for number in range(WARM_UP + RUNS):
        for database in (BEFORE, AFTER) if number % 2 else (AFTER, BEFORE):
            taken = action(connections[database])
            if number >= WARM_UP:
                times[database].append(taken)
    return times


def time_query(sql):
    def action(connection):
        start = perf_counter()
        rows_of(connection, sql)
        return 1000 * (perf_counter() - start)
    return action


def insert_bookings(bookings):
    """Insert the same bookings again in one transaction, then undo it."""
    def action(connection):
        cursor = connection.cursor()
        connection.start_transaction()
        start = perf_counter()
        cursor.executemany("INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose) "
                           "VALUES (%s, %s, %s, %s, %s)", bookings)     # sent as one statement
        taken = 1000 * (perf_counter() - start)
        connection.rollback()
        cursor.close()
        return taken
    return action


def describe(connection, database):
    """The number of rows, the indexes and their sizes."""
    tables = [name for name, in rows_of(connection, "SELECT table_name FROM information_schema.tables "
              "WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name", (database,))]
    for table in tables:
        rows_of(connection, f"ANALYZE TABLE `{table}`")
    # In lower case, because macOS and Windows store the table names that way
    sizes = dict(rows_of(connection, "SELECT LOWER(CONCAT(table_name, '.', index_name)), "
                 "stat_value * @@innodb_page_size DIV 1024 FROM mysql.innodb_index_stats "
                 "WHERE database_name = %s AND stat_name = 'size'", (database,)))
    indexes = {}
    for table in ("Booking", "Booking_Log", "Ban"):     # the tables that get new indexes
        for row in rows_of(connection, f"SHOW INDEX FROM {table}"):
            name, column = f"{table}.{row[2]}", row[4]      # one row for each column of an index
            index = indexes.setdefault(name, {"size_kb": int(sizes[name.lower()]), "columns": []})
            index["columns"].append(column)
    return {"rows": {table: rows_of(connection, f"SELECT COUNT(*) FROM `{table}`")[0][0] for table in tables},
            "indexes": indexes}


def measure():
    connections = {database: connect(database) for database in (BEFORE, AFTER)}
    parameters = choose_parameters(connections[BEFORE])
    for connection in connections.values():         # NOW() is the same moment in every run
        rows_of(connection, "SET SESSION timestamp = UNIX_TIMESTAMP(%s)", (parameters["now"],))

    version, buffer_pool = rows_of(connections[BEFORE],
                                   "SELECT VERSION(), @@innodb_buffer_pool_size DIV 1048576")[0]
    databases = {database: describe(connection, database)
                 for database, connection in connections.items()}
    if databases[BEFORE]["rows"] != databases[AFTER]["rows"]:
        sys.exit("error: the two databases do not have the same number of rows")
    results = {"measured_at": f"{datetime.now():%Y-%m-%d %H:%M}", "mysql": version,
               "buffer_pool_mb": int(buffer_pool), "system": platform.platform(),
               "python": platform.python_version(), "warm_up": WARM_UP, "runs": RUNS,
               "parameters": {name: str(value) for name, value in parameters.items()},
               "databases": databases, "queries": {}}

    plans = ["# Execution plans", "", "Written by `database/benchmark.py`. "
             "The times here are higher than in `results.json`, because `EXPLAIN ANALYZE` slows a query down."]
    for group, queries in make_queries(parameters).items():
        for name, sql in queries.items():
            answers = [sorted(map(repr, rows_of(connection, sql))) for connection in connections.values()]
            if answers[0] != answers[1]:
                sys.exit(f"error: {name} gives different rows in the two databases")
            times = time_both(connections, time_query(sql))
            results["queries"][name] = {"group": group, "rows_returned": len(answers[0]), **{
                database: {"rows_read": rows_read(connection, sql), **summary(times[database])}
                for database, connection in connections.items()}}
            plans += ["", f"## {name}", "", f"```sql\n{sql}\n```"]
            for database, connection in connections.items():
                plan = rows_of(connection, "EXPLAIN ANALYZE " + sql)[0][0].strip()
                plans += ["", f"`{database}`", "", f"```\n{plan}\n```"]

    bookings = rows_of(connections[BEFORE], "SELECT user_id, room_id, start_time, end_time, purpose "
                       f"FROM Booking ORDER BY booking_id DESC LIMIT {INSERT_ROWS}")
    times = time_both(connections, insert_bookings(bookings))
    results["insert"] = {"rows": len(bookings), **{name: summary(times[name]) for name in times}}
    for connection in connections.values():
        connection.close()

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    (RESULTS / "plans.md").write_text("\n".join(plans) + "\n", encoding="utf-8")
    print_tables(results)


def print_tables(results):
    """The results as Markdown tables, ready for docs/performance.md."""
    def cell(values):
        return f"{values['median_ms']:.2f} ({values['min_ms']:.2f}–{values['max_ms']:.2f})"

    group = None
    for name, query in results["queries"].items():
        if query["group"] != group:
            group = query["group"]
            print(f"\n{group}\n| Query | Rows read before | Rows read after "
                  "| Before, ms | After, ms |\n|---|---:|---:|---:|---:|")
        before, after = query[BEFORE], query[AFTER]
        print(f"| {name} | {before['rows_read']:,} | {after['rows_read']:,} | {cell(before)} | {cell(after)} |")
    insert = results["insert"]
    print(f"\nINSERT of {insert['rows']} bookings, ms: {cell(insert[BEFORE])} | {cell(insert[AFTER])}")
    for database in (BEFORE, AFTER):
        print(f"\n{database}")
        for name, index in results["databases"][database]["indexes"].items():
            print(f"  {name} ({', '.join(index['columns'])}): {index['size_kb']:,} KB")
    print(f"\nWrote {RESULTS}")


def main():
    parser = argparse.ArgumentParser(description="Measure what the indexes in views.sql do.")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--measure-only", action="store_true", help="use the databases that exist")
    choice.add_argument("--drop", action="store_true", help="delete both benchmark databases")
    args = parser.parse_args()

    if args.drop:
        drop(BEFORE)
        drop(AFTER)
        print(f"Deleted {BEFORE} and {AFTER}")
        return
    if not args.measure_only:
        build_both()
    measure()


if __name__ == "__main__":
    main()
