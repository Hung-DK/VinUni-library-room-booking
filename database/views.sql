-- =====================================================================
-- views.sql - secondary indexes and reporting views
-- Primary keys, unique keys and foreign keys are in schema.sql.
-- =====================================================================

-- ---------- Indexes --------------------------------------------------

-- Overlap check: is this room taken in this time range?
CREATE INDEX idx_booking_room_time   ON Booking (room_id, start_time, end_time);
-- "My bookings" and the daily and weekly limits
CREATE INDEX idx_booking_user_time   ON Booking (user_id, start_time);
-- The no-show event: Confirmed bookings whose grace period has passed.
-- Room search: the open bookings of one day.
CREATE INDEX idx_booking_status_time ON Booking (status, start_time);
-- Is this user banned now?
CREATE INDEX idx_ban_user_end        ON Ban (user_id, end_date);
-- History of one booking, in order
CREATE INDEX idx_log_booking_time    ON Booking_Log (booking_id, changed_at);

-- ---------- Views ----------------------------------------------------

-- Every active room and whether it is free right now. A Confirmed booking
-- past its grace period no longer holds the room, even if the no-show
-- event has not run yet.
CREATE VIEW vw_room_status_now AS
SELECT r.room_id, r.room_name, r.floor, r.capacity,
       b.booking_id AS current_booking_id,
       b.end_time   AS busy_until,
       CASE WHEN b.booking_id IS NULL  THEN 'Available'
            WHEN b.status = 'CheckedIn' THEN 'In use'
            ELSE 'Reserved' END AS room_status
FROM Room r
LEFT JOIN Booking b
       ON b.room_id = r.room_id
      AND b.start_time <= NOW() AND b.end_time > NOW()
      AND (b.status = 'CheckedIn'
           OR (b.status = 'Confirmed'
               AND b.start_time > NOW() - INTERVAL
                   (SELECT CAST(setting_value AS UNSIGNED) FROM System_Setting
                    WHERE setting_key = 'noshow_grace_minutes') MINUTE))
WHERE r.status = 'Active';

-- Bookings, no-shows and occupancy for each room and day. All bookings of one group are
-- on the same day, so ANY_VALUE can take the weekday from any of them. The library opens
-- before it closes, so MAX - MIN is how long it is open. These two subqueries run only
-- once: calling fn_open_time and fn_close_time for every row would be slow.
CREATE VIEW vw_daily_room_usage AS
SELECT DATE(b.start_time) AS usage_date,
       r.room_id, r.room_name,
       COUNT(*)                    AS total_bookings,
       SUM(b.status IN ('CheckedIn', 'Completed')) AS used_bookings,
       SUM(b.status = 'NoShow')    AS no_shows,
       SUM(b.status = 'Cancelled') AS cancellations,
       SUM(IF(b.status IN ('CheckedIn', 'Completed'),
              TIMESTAMPDIFF(MINUTE, b.start_time, b.end_time), 0)) AS used_minutes,
       ROUND(100 * SUM(IF(b.status IN ('CheckedIn', 'Completed'),
              TIMESTAMPDIFF(MINUTE, b.start_time, b.end_time), 0))
             / IF(ANY_VALUE(WEEKDAY(b.start_time)) < 5,
                  (SELECT TIME_TO_SEC(TIMEDIFF(MAX(setting_value), MIN(setting_value))) DIV 60
                   FROM System_Setting WHERE setting_key IN ('open_time', 'close_time')),
                  (SELECT TIME_TO_SEC(TIMEDIFF(MAX(setting_value), MIN(setting_value))) DIV 60
                   FROM System_Setting WHERE setting_key IN ('weekend_open_time', 'weekend_close_time'))),
             1) AS occupancy_pct
FROM Booking b
JOIN Room r ON r.room_id = b.room_id
GROUP BY DATE(b.start_time), r.room_id, r.room_name;

-- Every room, and how many minutes it can be booked on one day from Monday to Friday,
-- and on a Saturday or Sunday: 0 if it is inactive. The reports page compares the used
-- minutes with this.
CREATE VIEW vw_room_open_minutes AS
SELECT room_id, room_name, status,
       IF(status = 'Active',
          (SELECT TIME_TO_SEC(TIMEDIFF(MAX(setting_value), MIN(setting_value))) DIV 60
           FROM System_Setting WHERE setting_key IN ('open_time', 'close_time')),
          0) AS open_minutes,
       IF(status = 'Active',
          (SELECT TIME_TO_SEC(TIMEDIFF(MAX(setting_value), MIN(setting_value))) DIV 60
           FROM System_Setting WHERE setting_key IN ('weekend_open_time', 'weekend_close_time')),
          0) AS weekend_open_minutes
FROM Room;

-- Minutes of use of the active rooms in each hour of the day, for the
-- busiest-hours table.
CREATE VIEW vw_hourly_usage AS
WITH RECURSIVE hours (h) AS (
    SELECT 0 UNION ALL SELECT h + 1 FROM hours WHERE h < 23
)
SELECT DATE(b.start_time) AS usage_date,
       hours.h            AS hour_of_day,
       COUNT(*)           AS bookings_in_hour,
       SUM(TIMESTAMPDIFF(MINUTE,
             GREATEST(b.start_time,
                      TIMESTAMP(DATE(b.start_time)) + INTERVAL hours.h HOUR),
             LEAST(b.end_time,
                   TIMESTAMP(DATE(b.start_time)) + INTERVAL hours.h + 1 HOUR))) AS used_minutes
FROM Booking b
JOIN Room r ON r.room_id = b.room_id AND r.status = 'Active'
JOIN hours ON b.start_time < TIMESTAMP(DATE(b.start_time)) + INTERVAL hours.h + 1 HOUR
          AND b.end_time   > TIMESTAMP(DATE(b.start_time)) + INTERVAL hours.h HOUR
WHERE b.status IN ('CheckedIn', 'Completed')
GROUP BY DATE(b.start_time), hours.h;

-- Monthly totals with month-on-month change and running yearly total.
CREATE VIEW vw_monthly_usage AS
SELECT m.usage_year, m.usage_month, m.total_bookings, m.no_shows,
       ROUND(100 * m.no_shows / m.total_bookings, 1) AS no_show_pct,
       m.total_bookings
         - LAG(m.total_bookings) OVER (ORDER BY m.usage_year, m.usage_month)
         AS change_from_previous_month,
       SUM(m.total_bookings) OVER (PARTITION BY m.usage_year ORDER BY m.usage_month)
         AS year_to_date_bookings
FROM (SELECT YEAR(start_time) AS usage_year, MONTH(start_time) AS usage_month,
             COUNT(*) AS total_bookings, SUM(status = 'NoShow') AS no_shows
      FROM Booking
      WHERE start_time < NOW()
      GROUP BY YEAR(start_time), MONTH(start_time)) AS m;

-- Totals per year.
CREATE VIEW vw_yearly_usage AS
SELECT YEAR(start_time)          AS usage_year,
       COUNT(*)                  AS total_bookings,
       SUM(status = 'NoShow')    AS no_shows,
       SUM(status = 'Cancelled') AS cancellations,
       ROUND(SUM(IF(status IN ('CheckedIn', 'Completed'),
              TIMESTAMPDIFF(MINUTE, start_time, end_time), 0)) / 60, 1) AS used_hours
FROM Booking
WHERE start_time < NOW()
GROUP BY YEAR(start_time);

-- Penalties per user, ranked, with current ban status. A ban clears the
-- slate: penalties dated before the end of the user's last ban do not
-- count toward the next one.
CREATE VIEW vw_user_penalties AS
SELECT u.user_id, u.full_name, u.email,
       COUNT(p.penalty_id)                             AS total_penalties,
       SUM(p.created_at >= NOW() - INTERVAL
             (SELECT CAST(setting_value AS UNSIGNED) FROM System_Setting
              WHERE setting_key = 'ban_window_days') DAY
           AND p.created_at >= COALESCE(lb.last_ban_end, p.created_at))
                                                       AS active_penalties,
       RANK() OVER (ORDER BY COUNT(p.penalty_id) DESC) AS penalty_rank,
       COALESCE(lb.last_ban_end > NOW(), FALSE)        AS is_banned
FROM `User` u
JOIN Booking b ON b.user_id = u.user_id
JOIN Penalty p ON p.booking_id = b.booking_id
LEFT JOIN (SELECT user_id, MAX(end_date) AS last_ban_end
           FROM Ban GROUP BY user_id) lb ON lb.user_id = u.user_id
GROUP BY u.user_id, u.full_name, u.email, lb.last_ban_end;
