-- =====================================================================
-- check_seed.sql - does the sample data follow the booking rules?
--
-- Triggers and procedures never see the sample data, so run this after
-- reset_db.sh. Every line should show 0 problems.
--   mysql -t <database> < database/check_seed.sql
-- =====================================================================

WITH
cfg AS (
    SELECT MAX(IF(setting_key = 'max_duration_minutes',  setting_value + 0, NULL)) AS max_minutes,
           MAX(IF(setting_key = 'max_advance_days',      setting_value + 0, NULL)) AS max_advance,
           MAX(IF(setting_key = 'min_group_size',        setting_value + 0, NULL)) AS min_group,
           MAX(IF(setting_key = 'max_bookings_per_day',  setting_value + 0, NULL)) AS per_day,
           MAX(IF(setting_key = 'max_bookings_per_week', setting_value + 0, NULL)) AS per_week,
           MAX(IF(setting_key = 'late_cancel_minutes',   setting_value + 0, NULL)) AS late_cancel,
           MAX(IF(setting_key = 'checkin_open_minutes',  setting_value + 0, NULL)) AS checkin_open,
           MAX(IF(setting_key = 'noshow_grace_minutes',  setting_value + 0, NULL)) AS grace,
           MAX(IF(setting_key = 'ban_threshold',         setting_value + 0, NULL)) AS threshold,
           MAX(IF(setting_key = 'ban_window_days',       setting_value + 0, NULL)) AS window_days,
           MAX(IF(setting_key = 'open_time',  CAST(setting_value AS TIME), NULL))  AS open_time,
           MAX(IF(setting_key = 'close_time', CAST(setting_value AS TIME), NULL))  AS close_time,
           MAX(IF(setting_key = 'weekend_open_time',  CAST(setting_value AS TIME), NULL)) AS weekend_open,
           MAX(IF(setting_key = 'weekend_close_time', CAST(setting_value AS TIME), NULL)) AS weekend_close
    FROM System_Setting
),
group_size AS (
    SELECT b.booking_id, b.room_id, 1 + COUNT(m.user_id) AS people
    FROM Booking b LEFT JOIN Booking_Member m ON m.booking_id = b.booking_id
    GROUP BY b.booking_id, b.room_id
),
user_penalty AS (
    SELECT b.user_id, p.created_at
    FROM Penalty p JOIN Booking b ON b.booking_id = p.booking_id
),
last_log AS (
    SELECT booking_id, new_status,
           ROW_NUMBER() OVER (PARTITION BY booking_id ORDER BY log_id DESC) AS rn
    FROM Booking_Log
)
SELECT 'Overlapping bookings in one room' AS rule_checked, COUNT(*) AS problems
FROM Booking a JOIN Booking b
  ON a.room_id = b.room_id AND a.booking_id < b.booking_id
 AND a.start_time < b.end_time AND b.start_time < a.end_time
WHERE a.status <> 'Cancelled' AND b.status <> 'Cancelled'
UNION ALL
SELECT 'Longer than the maximum duration', COUNT(*) FROM Booking, cfg
WHERE TIMESTAMPDIFF(MINUTE, start_time, end_time) > max_minutes
UNION ALL
SELECT 'Outside opening hours', COUNT(*) FROM Booking, cfg
WHERE TIME(start_time) < IF(WEEKDAY(start_time) < 5, open_time, weekend_open)
   OR TIME(end_time) > IF(WEEKDAY(start_time) < 5, close_time, weekend_close)
UNION ALL
SELECT 'Booked in the past or too far ahead', COUNT(*) FROM Booking, cfg
WHERE created_at > start_time OR start_time > created_at + INTERVAL max_advance DAY
UNION ALL
SELECT 'Over the daily limit', COUNT(*) FROM (
    SELECT user_id FROM Booking WHERE status <> 'Cancelled'
    GROUP BY user_id, DATE(start_time) HAVING COUNT(*) > (SELECT per_day FROM cfg)) x
UNION ALL
SELECT 'Over the weekly limit (Mon-Sun)', COUNT(*) FROM (
    SELECT user_id FROM Booking WHERE status <> 'Cancelled'
    GROUP BY user_id, YEARWEEK(start_time, 3) HAVING COUNT(*) > (SELECT per_week FROM cfg)) x
UNION ALL
SELECT 'Group too small or over capacity', COUNT(*)
FROM group_size g JOIN Room r ON r.room_id = g.room_id JOIN cfg
WHERE g.people < min_group OR g.people > r.capacity
UNION ALL
SELECT 'Creator also listed as a member', COUNT(*)
FROM Booking_Member m JOIN Booking b ON b.booking_id = m.booking_id AND b.user_id = m.user_id
UNION ALL
SELECT 'Created by an inactive user or during a ban', COUNT(*)
FROM Booking b JOIN `User` u ON u.user_id = b.user_id
WHERE u.status = 'Inactive'
   OR EXISTS (SELECT 1 FROM Ban WHERE Ban.user_id = b.user_id
              AND b.created_at >= Ban.start_date AND b.created_at < Ban.end_date)
UNION ALL
SELECT 'Check-in does not match the status', COUNT(*)
FROM Booking b LEFT JOIN CheckIn c ON c.booking_id = b.booking_id
WHERE (b.status IN ('CheckedIn', 'Completed')) <> (c.checkin_id IS NOT NULL)
UNION ALL
SELECT 'Check-in outside its time window', COUNT(*)
FROM CheckIn c JOIN Booking b ON b.booking_id = c.booking_id JOIN cfg
WHERE c.checkin_time < b.start_time - INTERVAL checkin_open MINUTE
   OR c.checkin_time > b.start_time + INTERVAL grace MINUTE
UNION ALL
SELECT 'Check-in by someone outside the group', COUNT(*)
FROM CheckIn c JOIN Booking b ON b.booking_id = c.booking_id
WHERE c.checked_in_by <> b.user_id
  AND NOT EXISTS (SELECT 1 FROM Booking_Member m
                  WHERE m.booking_id = c.booking_id AND m.user_id = c.checked_in_by)
UNION ALL
SELECT 'Missing or unearned penalty', COUNT(*)
FROM Booking b
LEFT JOIN Penalty p ON p.booking_id = b.booking_id
LEFT JOIN Booking_Log l ON l.booking_id = b.booking_id AND l.new_status = 'Cancelled'
JOIN cfg
WHERE NOT (p.reason <=> CASE
        WHEN b.status = 'NoShow' THEN 'NoShow'
        WHEN b.status = 'Cancelled'
         AND l.changed_at > b.start_time - INTERVAL late_cancel MINUTE THEN 'LateCancel' END)
UNION ALL
SELECT 'Ban without enough penalties since the last ban', COUNT(*)
FROM Ban n JOIN cfg
WHERE (SELECT COUNT(*) FROM user_penalty p
       WHERE p.user_id = n.user_id
         AND p.created_at > n.start_date - INTERVAL window_days DAY
         AND p.created_at <= n.start_date
         AND p.created_at >= COALESCE((SELECT MAX(o.end_date) FROM Ban o
                                       WHERE o.user_id = n.user_id AND o.start_date < n.start_date),
                                      p.created_at)) < threshold
UNION ALL
SELECT 'Enough penalties but no ban', COUNT(*)
FROM user_penalty n JOIN cfg
WHERE NOT EXISTS (SELECT 1 FROM Ban WHERE Ban.user_id = n.user_id
                  AND n.created_at >= Ban.start_date AND n.created_at < Ban.end_date)
  AND (SELECT COUNT(*) FROM user_penalty p
       WHERE p.user_id = n.user_id
         AND p.created_at > n.created_at - INTERVAL window_days DAY
         AND p.created_at <= n.created_at
         AND p.created_at >= COALESCE((SELECT MAX(o.end_date) FROM Ban o
                                       WHERE o.user_id = n.user_id AND o.start_date < n.created_at),
                                      p.created_at)) >= threshold
UNION ALL
SELECT 'Log does not end at the current status', COUNT(*)
FROM Booking b LEFT JOIN last_log l ON l.booking_id = b.booking_id AND l.rn = 1
WHERE NOT (l.new_status <=> b.status);
