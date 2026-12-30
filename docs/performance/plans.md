# Execution plans

Written by `database/benchmark.py`. The times here are higher than in `results.json`, because `EXPLAIN ANALYZE` slows a query down.

## Overlap check

```sql
SELECT COUNT(*) FROM Booking
    WHERE room_id = 1 AND booking_id <> 0
      AND start_time >= DATE'2026-12-31' AND start_time < TIMESTAMP'2026-12-31 15:00:00' AND end_time > TIMESTAMP'2026-12-31 14:00:00'
      AND (status = 'CheckedIn'
           OR (status = 'Confirmed'
               AND start_time > NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE))
```

`library_bench_before`

```
-> Aggregate: count(0)  (cost=1531 rows=1) (actual time=2.85..2.85 rows=1 loops=1)
    -> Filter: ((booking.start_time >= DATE'2026-12-31') and (booking.start_time < TIMESTAMP'2026-12-31 15:00:00') and (booking.end_time > TIMESTAMP'2026-12-31 14:00:00') and ((booking.`status` = 'CheckedIn') or ((booking.`status` = 'Confirmed') and (booking.start_time > (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute)))))  (cost=1523 rows=31.8) (actual time=2.84..2.85 rows=1 loops=1)
        -> Index range scan on Booking using fk_booking_room over (room_id = 1 AND booking_id < 0) OR (room_id = 1 AND 0 < booking_id), with index condition: ((booking.room_id = 1) and (booking.booking_id <> 0))  (cost=1523 rows=3387) (actual time=0.0923..2.71 rows=3386 loops=1)
```

`library_bench_after`

```
-> Aggregate: count(0)  (cost=1.65 rows=1) (actual time=0.0285..0.0285 rows=1 loops=1)
    -> Filter: ((booking.`status` = 'CheckedIn') or ((booking.`status` = 'Confirmed') and (booking.start_time > (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute))))  (cost=1.61 rows=0.18) (actual time=0.0275..0.0277 rows=1 loops=1)
        -> Index range scan on Booking using idx_booking_room_time over (room_id = 1 AND '2026-12-31 00:00:00' <= start_time <= '2026-12-31 15:00:00' AND '2026-12-31 14:00:00' < end_time), with index condition: ((booking.room_id = 1) and (booking.booking_id <> 0) and (booking.start_time >= DATE'2026-12-31') and (booking.start_time < TIMESTAMP'2026-12-31 15:00:00') and (booking.end_time > TIMESTAMP'2026-12-31 14:00:00'))  (cost=1.61 rows=3) (actual time=0.00608..0.00625 rows=1 loops=1)
```

## Room search

```sql
SELECT r.room_id, r.room_name, r.floor, r.capacity,
           (SELECT GROUP_CONCAT(a.amenity_name ORDER BY a.amenity_name SEPARATOR ', ')
            FROM Room_Amenity ra JOIN Amenity a ON a.amenity_id = ra.amenity_id
            WHERE ra.room_id = r.room_id) AS amenities
    FROM Room r
    WHERE r.status = 'Active' AND r.capacity >= 4
      -- The same overlap rule as in sp_check_booking_rules
      AND NOT EXISTS (
          SELECT 1 FROM Booking b
          WHERE b.room_id = r.room_id
            AND b.start_time >= DATE(TIMESTAMP'2026-12-31 14:00:00') AND b.start_time < TIMESTAMP'2026-12-31 15:00:00' AND b.end_time > TIMESTAMP'2026-12-31 14:00:00'
            AND (b.status = 'CheckedIn'
                 OR (b.status = 'Confirmed'
                     AND b.start_time > NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE)))
      -- The room has as many of the amenities as were asked for
      AND (SELECT COUNT(*) FROM Room_Amenity ra
           WHERE ra.room_id = r.room_id AND ra.amenity_id IN
               (SELECT j.id FROM JSON_TABLE('[1, 2]', '$[*]' COLUMNS (id INT PATH '$')) AS j))
          = (SELECT COUNT(DISTINCT j.id)
             FROM JSON_TABLE('[1, 2]', '$[*]' COLUMNS (id INT PATH '$')) AS j)
    ORDER BY r.room_name
```

`library_bench_before`

```
-> Nested loop antijoin  (cost=6519 rows=58302) (actual time=6.68..30.4 rows=8 loops=1)
    -> Sort: r.room_name  (cost=2.15 rows=19) (actual time=0.0689..0.0715 rows=15 loops=1)
        -> Filter: ((r.`status` = 'Active') and (r.capacity >= 4) and ((select #4) = (select #6)))  (cost=2.15 rows=19) (actual time=0.0182..0.065 rows=15 loops=1)
            -> Table scan on r  (cost=2.15 rows=19) (actual time=0.00575..0.00771 rows=19 loops=1)
            -> Select #4 (subquery in condition; dependent)
                -> Aggregate: count(0)  (cost=2.9 rows=1) (actual time=0.0031..0.00312 rows=1 loops=15)
                    -> Nested loop semijoin (FirstMatch)  (cost=1.93 rows=4.21) (actual time=0.00175..0.00291 rows=2 loops=15)
                        -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=767e-6..0.00104 rows=2.13 loops=15)
                        -> Materialize table function  (cost=1.19 rows=2) (actual time=755e-6..755e-6 rows=0.938 loops=32)
            -> Select #6 (subquery in condition; run only once)
                -> Aggregate: count(distinct j.id)  (cost=3.19 rows=1) (actual time=0.002..0.00204 rows=1 loops=1)
                    -> Materialize table function  (cost=2.73 rows=2) (actual time=0.00113..0.00129 rows=2 loops=1)
    -> Filter: ((b.start_time >= <cache>(cast(TIMESTAMP'2026-12-31 14:00:00' as date))) and (b.start_time < TIMESTAMP'2026-12-31 15:00:00') and (b.end_time > TIMESTAMP'2026-12-31 14:00:00') and ((b.`status` = 'CheckedIn') or ((b.`status` = 'Confirmed') and (b.start_time > (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute)))))  (cost=962465 rows=3068) (actual time=2.02..2.02 rows=0.467 loops=15)
        -> Index lookup on b using fk_booking_room (room_id = r.room_id)  (cost=962465 rows=3068) (actual time=0.0863..1.92 rows=2858 loops=15)
-> Select #2 (subquery in projection; dependent)
    -> Aggregate: group_concat(a.amenity_name order by a.amenity_name ASC separator ', ')  (cost=1.68 rows=1) (actual time=0.0059..0.00593 rows=1 loops=8)
        -> Nested loop inner join  (cost=1.2 rows=2.11) (actual time=0.00344..0.00451 rows=2.25 loops=8)
            -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=0.00214..0.00241 rows=2.25 loops=8)
            -> Single-row index lookup on a using PRIMARY (amenity_id = ra.amenity_id)  (cost=0.297 rows=1) (actual time=775e-6..792e-6 rows=1 loops=18)
```

`library_bench_after`

```
-> Nested loop antijoin  (cost=104945 rows=1.05e+6) (actual time=10.5..10.5 rows=8 loops=1)
    -> Sort: r.room_name  (cost=2.15 rows=19) (actual time=0.0796..0.0803 rows=15 loops=1)
        -> Filter: ((r.`status` = 'Active') and (r.capacity >= 4) and ((select #4) = (select #6)))  (cost=2.15 rows=19) (actual time=0.0257..0.0734 rows=15 loops=1)
            -> Table scan on r  (cost=2.15 rows=19) (actual time=0.00812..0.01 rows=19 loops=1)
            -> Select #4 (subquery in condition; dependent)
                -> Aggregate: count(0)  (cost=2.9 rows=1) (actual time=0.00333..0.00335 rows=1 loops=15)
                    -> Nested loop semijoin (FirstMatch)  (cost=1.93 rows=4.21) (actual time=0.00193..0.00311 rows=2 loops=15)
                        -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=775e-6..0.00107 rows=2.13 loops=15)
                        -> Materialize table function  (cost=1.19 rows=2) (actual time=846e-6..846e-6 rows=0.938 loops=32)
            -> Select #6 (subquery in condition; run only once)
                -> Aggregate: count(distinct j.id)  (cost=3.19 rows=1) (actual time=0.0025..0.0025 rows=1 loops=1)
                    -> Materialize table function  (cost=2.73 rows=2) (actual time=0.00142..0.00162 rows=2 loops=1)
    -> Single-row index lookup on <subquery3> using <auto_distinct_key> (room_id = r.room_id)  (cost=7.13e+6..7.13e+6 rows=1) (actual time=0.696..0.696 rows=0.467 loops=15)
        -> Materialize with deduplication  (cost=7.13e+6..7.13e+6 rows=55233) (actual time=10.4..10.4 rows=10 loops=1)
            -> Filter: (b.room_id is not null)  (cost=7.11e+6 rows=55233) (actual time=10.2..10.4 rows=13 loops=1)
                -> Filter: ((b.start_time >= <cache>(cast(TIMESTAMP'2026-12-31 14:00:00' as date))) and (b.start_time < TIMESTAMP'2026-12-31 15:00:00') and (b.end_time > TIMESTAMP'2026-12-31 14:00:00') and ((b.`status` = 'CheckedIn') or ((b.`status` = 'Confirmed') and (b.start_time > (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute)))))  (cost=7.11e+6 rows=55233) (actual time=10.2..10.4 rows=13 loops=1)
                    -> Table scan on b  (cost=7.11e+6 rows=55233) (actual time=0.0153..8.45 rows=55253 loops=1)
-> Select #2 (subquery in projection; dependent)
    -> Aggregate: group_concat(a.amenity_name order by a.amenity_name ASC separator ', ')  (cost=1.68 rows=1) (actual time=0.00286..0.00287 rows=1 loops=8)
        -> Nested loop inner join  (cost=1.2 rows=2.11) (actual time=0.00145..0.00242 rows=2.25 loops=8)
            -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=750e-6..1e-3 rows=2.25 loops=8)
            -> Single-row index lookup on a using PRIMARY (amenity_id = ra.amenity_id)  (cost=0.297 rows=1) (actual time=491e-6..509e-6 rows=1 loops=18)
```

## My bookings

```sql
SELECT b.booking_id, r.room_name, r.floor, r.capacity, (SELECT GROUP_CONCAT(a.amenity_name ORDER BY a.amenity_name SEPARATOR ', ')
                FROM Room_Amenity ra JOIN Amenity a ON a.amenity_id = ra.amenity_id
                WHERE ra.room_id = r.room_id) AS amenities,
               b.start_time, b.end_time, b.purpose, b.status,
               c.full_name AS creator, b.user_id = 107 AS is_creator,
               (SELECT GROUP_CONCAT(u.full_name ORDER BY u.full_name SEPARATOR ', ')
                FROM Booking_Member m JOIN `User` u ON u.user_id = m.user_id
                WHERE m.booking_id = b.booking_id) AS members,
               b.status = 'Confirmed' AND b.start_time > NOW() AS can_change,
               DATE(b.start_time) = CURDATE() AS is_today,
               b.start_time - INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'checkin_open_minutes') MINUTE AS checkin_opens,
               b.start_time + INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'noshow_grace_minutes') MINUTE AS checkin_closes,
               b.start_time - INTERVAL
                   (SELECT setting_value FROM System_Setting
                    WHERE setting_key = 'late_cancel_minutes') MINUTE AS cancel_until,
               b.status IN ('Confirmed', 'CheckedIn') AND b.end_time > NOW() AS is_current,
               NOW() AS now
        FROM (SELECT booking_id FROM Booking WHERE user_id = 107
              UNION
              SELECT booking_id FROM Booking_Member WHERE user_id = 107) AS mine
        JOIN Booking b ON b.booking_id = mine.booking_id
        JOIN Room r ON r.room_id = b.room_id
        JOIN `User` c ON c.user_id = b.user_id
        ORDER BY b.start_time
```

`library_bench_before`

```
-> Sort: b.start_time  (actual time=24.4..24.8 rows=1924 loops=1)
    -> Stream results  (cost=2684 rows=1924) (actual time=0.364..22.9 rows=1924 loops=1)
        -> Nested loop inner join  (cost=2684 rows=1924) (actual time=0.34..5.43 rows=1924 loops=1)
            -> Nested loop inner join  (cost=2010 rows=1924) (actual time=0.337..4.21 rows=1924 loops=1)
                -> Nested loop inner join  (cost=1337 rows=1924) (actual time=0.335..3.03 rows=1924 loops=1)
                    -> Table scan on mine  (cost=637..663 rows=1924) (actual time=0.33..0.474 rows=1924 loops=1)
                        -> Union materialize with deduplication  (cost=637..637 rows=1924) (actual time=0.33..0.33 rows=1924 loops=1)
                            -> Covering index lookup on Booking using fk_booking_user (user_id = 107)  (cost=40.4 rows=401) (actual time=0.0253..0.0444 rows=401 loops=1)
                            -> Covering index lookup on Booking_Member using fk_bm_user (user_id = 107)  (cost=153 rows=1523) (actual time=0.0273..0.161 rows=1523 loops=1)
                    -> Filter: (b.user_id is not null)  (cost=0.25 rows=1) (actual time=0.00118..0.00124 rows=1 loops=1924)
                        -> Single-row index lookup on b using PRIMARY (booking_id = mine.booking_id)  (cost=0.25 rows=1) (actual time=0.00111..0.00112 rows=1 loops=1924)
                -> Single-row index lookup on r using PRIMARY (room_id = b.room_id)  (cost=0.25 rows=1) (actual time=502e-6..522e-6 rows=1 loops=1924)
            -> Single-row index lookup on c using PRIMARY (user_id = b.user_id)  (cost=0.25 rows=1) (actual time=525e-6..544e-6 rows=1 loops=1924)
```

`library_bench_after`

```
-> Sort: b.start_time  (actual time=23.6..24 rows=1924 loops=1)
    -> Stream results  (cost=2684 rows=1924) (actual time=0.351..22.1 rows=1924 loops=1)
        -> Nested loop inner join  (cost=2684 rows=1924) (actual time=0.331..5.28 rows=1924 loops=1)
            -> Nested loop inner join  (cost=2010 rows=1924) (actual time=0.328..4.12 rows=1924 loops=1)
                -> Nested loop inner join  (cost=1337 rows=1924) (actual time=0.326..2.98 rows=1924 loops=1)
                    -> Table scan on mine  (cost=637..663 rows=1924) (actual time=0.323..0.468 rows=1924 loops=1)
                        -> Union materialize with deduplication  (cost=637..637 rows=1924) (actual time=0.322..0.322 rows=1924 loops=1)
                            -> Covering index lookup on Booking using idx_booking_user_time (user_id = 107)  (cost=40.5 rows=401) (actual time=0.0258..0.045 rows=401 loops=1)
                            -> Covering index lookup on Booking_Member using fk_bm_user (user_id = 107)  (cost=153 rows=1523) (actual time=0.0269..0.155 rows=1523 loops=1)
                    -> Filter: (b.user_id is not null)  (cost=0.25 rows=1) (actual time=0.00116..0.00122 rows=1 loops=1924)
                        -> Single-row index lookup on b using PRIMARY (booking_id = mine.booking_id)  (cost=0.25 rows=1) (actual time=0.00109..0.00111 rows=1 loops=1924)
                -> Single-row index lookup on r using PRIMARY (room_id = b.room_id)  (cost=0.25 rows=1) (actual time=480e-6..499e-6 rows=1 loops=1924)
            -> Single-row index lookup on c using PRIMARY (user_id = b.user_id)  (cost=0.25 rows=1) (actual time=496e-6..515e-6 rows=1 loops=1924)
```

## No-show event

```sql
SELECT booking_id, user_id FROM Booking
        WHERE (status = 'Confirmed'
               AND start_time <= NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE)
           OR (status = 'CheckedIn' AND end_time <= NOW())
        ORDER BY start_time
```

`library_bench_before`

```
-> Sort: booking.start_time  (cost=4319 rows=55233) (actual time=16.7..16.7 rows=4 loops=1)
    -> Filter: (((booking.`status` = 'Confirmed') and (booking.start_time <= (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute))) or ((booking.`status` = 'CheckedIn') and (booking.end_time <= <cache>(now()))))  (cost=4319 rows=55233) (actual time=12.9..16.7 rows=4 loops=1)
        -> Table scan on Booking  (cost=4319 rows=55233) (actual time=0.0188..8.49 rows=55253 loops=1)
```

`library_bench_after`

```
-> Sort: booking.start_time  (cost=219 rows=538) (actual time=4.09..4.09 rows=4 loops=1)
    -> Filter: (((booking.`status` = 'Confirmed') and (booking.start_time <= (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute))) or ((booking.`status` = 'CheckedIn') and (booking.end_time <= <cache>(now()))))  (cost=219 rows=538) (actual time=0.0685..4.09 rows=4 loops=1)
        -> Index range scan on Booking using idx_booking_status_time over (status = 'Confirmed') OR (status = 'CheckedIn'), with index condition: ((booking.`status` = 'Confirmed') or (booking.`status` = 'CheckedIn'))  (cost=219 rows=538) (actual time=0.0488..0.463 rows=538 loops=1)
```

## Daily report

```sql
SELECT u.usage_date, SUM(u.total_bookings) AS bookings, SUM(u.used_bookings) AS used,
               SUM(u.cancellations) AS cancelled, SUM(u.no_shows) AS no_shows,
               SUM(IF(r.status = 'Active', u.used_minutes, 0)) AS used_minutes
        FROM vw_daily_room_usage u JOIN vw_room_open_minutes r ON r.room_id = u.room_id
        WHERE u.usage_date BETWEEN DATE'2026-11-30' AND DATE'2026-12-29'
        GROUP BY u.usage_date
```

`library_bench_before`

```
-> Table scan on <temporary>  (actual time=40.1..40.1 rows=30 loops=1)
    -> Aggregate using temporary table  (actual time=40.1..40.1 rows=30 loops=1)
        -> Nested loop inner join  (cost=2771 rows=0) (actual time=39.7..39.8 rows=566 loops=1)
            -> Table scan on room  (cost=2.15 rows=19) (actual time=0.00446..0.00654 rows=19 loops=1)
            -> Index lookup on u using <auto_key0> (room_id = room.room_id)  (cost=0.255..149 rows=583) (actual time=2.09..2.09 rows=29.8 loops=19)
                -> Materialize  (cost=0..0 rows=0) (actual time=39.7..39.7 rows=566 loops=1)
                    -> Table scan on <temporary>  (actual time=39.3..39.4 rows=566 loops=1)
                        -> Aggregate using temporary table  (actual time=39.3..39.3 rows=566 loops=1)
                            -> Nested loop inner join  (cost=9951 rows=58302) (actual time=2.37..36.7 rows=2395 loops=1)
                                -> Covering index scan on r using uq_room_name  (cost=2.15 rows=19) (actual time=0.00225..0.00396 rows=19 loops=1)
                                -> Filter: (cast(b.start_time as date) between DATE'2026-11-30' and DATE'2026-12-29')  (cost=233 rows=3068) (actual time=1.86..1.93 rows=126 loops=19)
                                    -> Index lookup on b using fk_booking_room (room_id = r.room_id)  (cost=233 rows=3068) (actual time=0.0741..1.84 rows=2908 loops=19)
                        -> Select #3 (subquery in projection; run only once)
                            -> Aggregate: max(if((system_setting.setting_key = 'close_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL)), max(if((system_setting.setting_key = 'open_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL))  (cost=4.55 rows=1) (actual time=0.00879..0.00883 rows=1 loops=1)
                                -> Table scan on system_setting  (cost=1.55 rows=13) (actual time=0.00313..0.00445 rows=13 loops=1)
```

`library_bench_after`

```
-> Table scan on <temporary>  (actual time=10.6..10.6 rows=30 loops=1)
    -> Aggregate using temporary table  (actual time=10.6..10.6 rows=30 loops=1)
        -> Nested loop inner join  (cost=2771 rows=0) (actual time=10.2..10.3 rows=566 loops=1)
            -> Table scan on room  (cost=2.15 rows=19) (actual time=0.00558..0.00721 rows=19 loops=1)
            -> Index lookup on u using <auto_key0> (room_id = room.room_id)  (cost=0.255..149 rows=583) (actual time=0.538..0.542 rows=29.8 loops=19)
                -> Materialize  (cost=0..0 rows=0) (actual time=10.2..10.2 rows=566 loops=1)
                    -> Table scan on <temporary>  (actual time=9.84..9.89 rows=566 loops=1)
                        -> Aggregate using temporary table  (actual time=9.84..9.84 rows=566 loops=1)
                            -> Nested loop inner join  (cost=9951 rows=58302) (actual time=0.422..7.21 rows=2395 loops=1)
                                -> Covering index scan on r using uq_room_name  (cost=2.15 rows=19) (actual time=0.00204..0.00358 rows=19 loops=1)
                                -> Index lookup on b using idx_booking_room_time (room_id = r.room_id), with index condition: (cast(b.start_time as date) between DATE'2026-11-30' and DATE'2026-12-29')  (cost=233 rows=3068) (actual time=0.36..0.375 rows=126 loops=19)
                        -> Select #3 (subquery in projection; run only once)
                            -> Aggregate: max(if((system_setting.setting_key = 'close_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL)), max(if((system_setting.setting_key = 'open_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL))  (cost=4.55 rows=1) (actual time=0.00825..0.00825 rows=1 loops=1)
                                -> Table scan on system_setting  (cost=1.55 rows=13) (actual time=0.00258..0.0038 rows=13 loops=1)
```

## Weekly limit

```sql
SELECT COUNT(*) FROM Booking
    WHERE user_id = 107 AND status <> 'Cancelled' AND booking_id <> 0
      AND start_time >= DATE'2026-12-28' AND start_time < DATE'2026-12-28' + INTERVAL 7 DAY
```

`library_bench_before`

```
-> Aggregate: count(0)  (cost=190 rows=1) (actual time=0.318..0.318 rows=1 loops=1)
    -> Filter: ((booking.`status` <> 'Cancelled') and (booking.start_time >= DATE'2026-12-28') and (booking.start_time < <cache>((DATE'2026-12-28' + interval 7 day))))  (cost=181 rows=35.7) (actual time=0.317..0.318 rows=4 loops=1)
        -> Index range scan on Booking using fk_booking_user over (user_id = 107 AND booking_id < 0) OR (user_id = 107 AND 0 < booking_id), with index condition: ((booking.user_id = 107) and (booking.booking_id <> 0))  (cost=181 rows=402) (actual time=0.0313..0.29 rows=401 loops=1)
```

`library_bench_after`

```
-> Aggregate: count(0)  (cost=2.43 rows=1) (actual time=0.00783..0.00787 rows=1 loops=1)
    -> Filter: (booking.`status` <> 'Cancelled')  (cost=2.06 rows=1.6) (actual time=0.00654..0.00733 rows=4 loops=1)
        -> Index range scan on Booking using idx_booking_user_time over (user_id = 107 AND '2026-12-28 00:00:00' <= start_time < '2027-01-04 00:00:00'), with index condition: ((booking.user_id = 107) and (booking.booking_id <> 0) and (booking.start_time >= DATE'2026-12-28') and (booking.start_time < <cache>((DATE'2026-12-28' + interval 7 day))))  (cost=2.06 rows=4) (actual time=0.00625..0.00683 rows=4 loops=1)
```

## Ban check

```sql
SELECT COUNT(*) FROM Ban
    WHERE user_id = 107 AND start_date <= NOW() AND end_date > NOW()
```

`library_bench_before`

```
-> Aggregate: count(0)  (cost=1.18 rows=1) (actual time=0.00525..0.00529 rows=1 loops=1)
    -> Filter: (ban.end_date > <cache>(now()))  (cost=1.03 rows=0.667) (actual time=0.00504..0.00504 rows=0 loops=1)
        -> Index range scan on Ban using uq_ban_user_start over (user_id = 107 AND start_date <= '2026-12-30 12:25:00'), with index condition: ((ban.user_id = 107) and (ban.start_date <= <cache>(now())))  (cost=1.03 rows=2) (actual time=0.00429..0.00471 rows=2 loops=1)
```

`library_bench_after`

```
-> Aggregate: count(0)  (cost=0.72 rows=1) (actual time=0.00246..0.0025 rows=1 loops=1)
    -> Filter: (ban.start_date <= <cache>(now()))  (cost=0.643 rows=0.333) (actual time=0.00233..0.00233 rows=0 loops=1)
        -> Index range scan on Ban using idx_ban_user_end over (user_id = 107 AND '2026-12-30 12:25:00' < end_date), with index condition: ((ban.user_id = 107) and (ban.end_date > <cache>(now())))  (cost=0.643 rows=1) (actual time=0.00225..0.00225 rows=0 loops=1)
```

## Booking history

```sql
SELECT l.new_status, l.changed_at, u.full_name FROM Booking_Log l LEFT JOIN `User` u ON u.user_id = l.changed_by WHERE l.booking_id = 54707 ORDER BY l.changed_at, l.log_id
```

`library_bench_before`

```
-> Nested loop left join  (cost=2.1 rows=3) (actual time=0.00783..0.00846 rows=3 loops=1)
    -> Sort: l.changed_at, l.log_id  (cost=1.05 rows=3) (actual time=0.00629..0.00637 rows=3 loops=1)
        -> Index lookup on l using fk_log_booking (booking_id = 54707)  (cost=1.05 rows=3) (actual time=0.00396..0.00442 rows=3 loops=1)
    -> Single-row index lookup on u using PRIMARY (user_id = l.changed_by)  (cost=0.283 rows=1) (actual time=528e-6..542e-6 rows=1 loops=3)
```

`library_bench_after`

```
-> Nested loop left join  (cost=2.1 rows=3) (actual time=0.00525..0.00604 rows=3 loops=1)
    -> Index lookup on l using idx_log_booking_time (booking_id = 54707)  (cost=1.05 rows=3) (actual time=0.00413..0.00454 rows=3 loops=1)
    -> Single-row index lookup on u using PRIMARY (user_id = l.changed_by)  (cost=0.283 rows=1) (actual time=403e-6..444e-6 rows=1 loops=3)
```

## Room search, with a hint

```sql
SELECT r.room_id, r.room_name, r.floor, r.capacity,
           (SELECT GROUP_CONCAT(a.amenity_name ORDER BY a.amenity_name SEPARATOR ', ')
            FROM Room_Amenity ra JOIN Amenity a ON a.amenity_id = ra.amenity_id
            WHERE ra.room_id = r.room_id) AS amenities
    FROM Room r
    WHERE r.status = 'Active' AND r.capacity >= 4
      -- The same overlap rule as in sp_check_booking_rules
      AND NOT EXISTS (
          SELECT /*+ SEMIJOIN(FIRSTMATCH) */ 1 FROM Booking b
          WHERE b.room_id = r.room_id
            AND b.start_time >= DATE(TIMESTAMP'2026-12-31 14:00:00') AND b.start_time < TIMESTAMP'2026-12-31 15:00:00' AND b.end_time > TIMESTAMP'2026-12-31 14:00:00'
            AND (b.status = 'CheckedIn'
                 OR (b.status = 'Confirmed'
                     AND b.start_time > NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE)))
      -- The room has as many of the amenities as were asked for
      AND (SELECT COUNT(*) FROM Room_Amenity ra
           WHERE ra.room_id = r.room_id AND ra.amenity_id IN
               (SELECT j.id FROM JSON_TABLE('[1, 2]', '$[*]' COLUMNS (id INT PATH '$')) AS j))
          = (SELECT COUNT(DISTINCT j.id)
             FROM JSON_TABLE('[1, 2]', '$[*]' COLUMNS (id INT PATH '$')) AS j)
    ORDER BY r.room_name
```

`library_bench_before`

```
-> Nested loop antijoin  (cost=6519 rows=58302) (actual time=6.66..29.8 rows=8 loops=1)
    -> Sort: r.room_name  (cost=2.15 rows=19) (actual time=0.0666..0.0688 rows=15 loops=1)
        -> Filter: ((r.`status` = 'Active') and (r.capacity >= 4) and ((select #4) = (select #6)))  (cost=2.15 rows=19) (actual time=0.0168..0.0629 rows=15 loops=1)
            -> Table scan on r  (cost=2.15 rows=19) (actual time=0.00504..0.00675 rows=19 loops=1)
            -> Select #4 (subquery in condition; dependent)
                -> Aggregate: count(0)  (cost=2.9 rows=1) (actual time=0.003..0.00303 rows=1 loops=15)
                    -> Nested loop semijoin (FirstMatch)  (cost=1.93 rows=4.21) (actual time=0.00168..0.00283 rows=2 loops=15)
                        -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=750e-6..0.00102 rows=2.13 loops=15)
                        -> Materialize table function  (cost=1.19 rows=2) (actual time=719e-6..719e-6 rows=0.938 loops=32)
            -> Select #6 (subquery in condition; run only once)
                -> Aggregate: count(distinct j.id)  (cost=3.19 rows=1) (actual time=0.002..0.002 rows=1 loops=1)
                    -> Materialize table function  (cost=2.73 rows=2) (actual time=0.00108..0.00125 rows=2 loops=1)
    -> Filter: ((b.start_time >= <cache>(cast(TIMESTAMP'2026-12-31 14:00:00' as date))) and (b.start_time < TIMESTAMP'2026-12-31 15:00:00') and (b.end_time > TIMESTAMP'2026-12-31 14:00:00') and ((b.`status` = 'CheckedIn') or ((b.`status` = 'Confirmed') and (b.start_time > (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute)))))  (cost=962465 rows=3068) (actual time=1.98..1.98 rows=0.467 loops=15)
        -> Index lookup on b using fk_booking_room (room_id = r.room_id)  (cost=962465 rows=3068) (actual time=0.0757..1.88 rows=2858 loops=15)
-> Select #2 (subquery in projection; dependent)
    -> Aggregate: group_concat(a.amenity_name order by a.amenity_name ASC separator ', ')  (cost=1.68 rows=1) (actual time=0.00349..0.0035 rows=1 loops=8)
        -> Nested loop inner join  (cost=1.2 rows=2.11) (actual time=0.00187..0.00284 rows=2.25 loops=8)
            -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=990e-6..0.00125 rows=2.25 loops=8)
            -> Single-row index lookup on a using PRIMARY (amenity_id = ra.amenity_id)  (cost=0.297 rows=1) (actual time=548e-6..567e-6 rows=1 loops=18)
```

`library_bench_after`

```
-> Sort: r.room_name  (actual time=0.264..0.265 rows=8 loops=1)
    -> Stream results  (cost=790 rows=136) (actual time=0.137..0.258 rows=8 loops=1)
        -> Hash antijoin (b.room_id = r.room_id), extra conditions: ((b.`status` = 'CheckedIn') or ((b.`status` = 'Confirmed') and (b.start_time > (<cache>(now()) - interval fn_setting('noshow_grace_minutes') minute))))  (cost=790 rows=136) (actual time=0.129..0.226 rows=8 loops=1)
            -> Filter: ((r.`status` = 'Active') and (r.capacity >= 4) and ((select #4) = (select #6)))  (cost=2.15 rows=3.17) (actual time=0.0267..0.0825 rows=15 loops=1)
                -> Table scan on r  (cost=2.15 rows=19) (actual time=0.00929..0.0122 rows=19 loops=1)
                -> Select #4 (subquery in condition; dependent)
                    -> Aggregate: count(0)  (cost=2.9 rows=1) (actual time=0.00376..0.00379 rows=1 loops=15)
                        -> Nested loop semijoin (FirstMatch)  (cost=1.93 rows=4.21) (actual time=0.00228..0.00352 rows=2 loops=15)
                            -> Covering index lookup on ra using PRIMARY (room_id = r.room_id)  (cost=0.461 rows=2.11) (actual time=945e-6..0.00127 rows=2.13 loops=15)
                            -> Materialize table function  (cost=1.19 rows=2) (actual time=932e-6..932e-6 rows=0.938 loops=32)
                -> Select #6 (subquery in condition; run only once)
                    -> Aggregate: count(distinct j.id)  (cost=3.19 rows=1) (actual time=0.00229..0.00233 rows=1 loops=1)
                        -> Materialize table function  (cost=2.73 rows=2) (actual time=0.00125..0.00142 rows=2 loops=1)
            -> Hash
                -> Filter: ((b.start_time >= <cache>(cast(TIMESTAMP'2026-12-31 14:00:00' as date))) and (b.start_time < TIMESTAMP'2026-12-31 15:00:00') and (b.end_time > TIMESTAMP'2026-12-31 14:00:00'))  (cost=727 rows=43) (actual time=0.0304..0.0432 rows=13 loops=1)
                    -> Index range scan on b using idx_booking_status_time over (status = 'Confirmed' AND '2026-12-31 00:00:00' <= start_time < '2026-12-31 15:00:00') OR (status = 'CheckedIn' AND '2026-12-31 00:00:00' <= start_time < '2026-12-31 15:00:00')  (cost=727 rows=43) (actual time=0.00983..0.0385 rows=42 loops=1)
```

## No-show event, 10 instead of fn_setting()

```sql
SELECT booking_id, user_id FROM Booking
        WHERE (status = 'Confirmed'
               AND start_time <= NOW() - INTERVAL 10 MINUTE)
           OR (status = 'CheckedIn' AND end_time <= NOW())
        ORDER BY start_time
```

`library_bench_before`

```
-> Sort: booking.start_time  (cost=4319 rows=55233) (actual time=13..13 rows=4 loops=1)
    -> Filter: (((booking.`status` = 'Confirmed') and (booking.start_time <= <cache>((now() - interval 10 minute)))) or ((booking.`status` = 'CheckedIn') and (booking.end_time <= <cache>(now()))))  (cost=4319 rows=55233) (actual time=12.8..13 rows=4 loops=1)
        -> Table scan on Booking  (cost=4319 rows=55233) (actual time=0.0181..8.37 rows=55253 loops=1)
```

`library_bench_after`

```
-> Sort: booking.start_time  (cost=5.91 rows=12) (actual time=0.019..0.0191 rows=4 loops=1)
    -> Filter: (((booking.`status` = 'Confirmed') and (booking.start_time <= <cache>((now() - interval 10 minute)))) or ((booking.`status` = 'CheckedIn') and (booking.end_time <= <cache>(now()))))  (cost=5.91 rows=12) (actual time=0.00608..0.0173 rows=4 loops=1)
        -> Index range scan on Booking using idx_booking_status_time over (status = 'Confirmed' AND start_time <= '2026-12-30 12:15:00') OR (status = 'CheckedIn'), with index condition: (((booking.`status` = 'Confirmed') and (booking.start_time <= <cache>((now() - interval 10 minute)))) or (booking.`status` = 'CheckedIn'))  (cost=5.91 rows=12) (actual time=0.00563..0.0148 rows=12 loops=1)
```

## Report view, condition on DATE(start_time)

```sql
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
             / (SELECT TIMESTAMPDIFF(MINUTE,
                         MAX(IF(setting_key = 'open_time',
                             CAST(CONCAT('2000-01-01 ', setting_value) AS DATETIME), NULL)),
                         MAX(IF(setting_key = 'close_time',
                             CAST(CONCAT('2000-01-01 ', setting_value) AS DATETIME), NULL)))
                FROM System_Setting), 1) AS occupancy_pct
FROM Booking b
JOIN Room r ON r.room_id = b.room_id
WHERE DATE(b.start_time) BETWEEN DATE'2026-11-30' AND DATE'2026-12-29'
GROUP BY DATE(b.start_time), r.room_id, r.room_name
```

`library_bench_before`

```
-> Table scan on <temporary>  (actual time=41.2..41.2 rows=566 loops=1)
    -> Aggregate using temporary table  (actual time=41.2..41.2 rows=566 loops=1)
        -> Nested loop inner join  (cost=9951 rows=58302) (actual time=2.56..38.5 rows=2395 loops=1)
            -> Covering index scan on r using uq_room_name  (cost=2.15 rows=19) (actual time=0.00783..0.0125 rows=19 loops=1)
            -> Filter: (cast(b.start_time as date) between DATE'2026-11-30' and DATE'2026-12-29')  (cost=233 rows=3068) (actual time=1.95..2.02 rows=126 loops=19)
                -> Index lookup on b using fk_booking_room (room_id = r.room_id)  (cost=233 rows=3068) (actual time=0.0786..1.93 rows=2908 loops=19)
    -> Select #2 (subquery in projection; run only once)
        -> Aggregate: max(if((system_setting.setting_key = 'close_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL)), max(if((system_setting.setting_key = 'open_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL))  (cost=4.55 rows=1) (actual time=0.0158..0.0159 rows=1 loops=1)
            -> Table scan on System_Setting  (cost=1.55 rows=13) (actual time=0.00596..0.0075 rows=13 loops=1)
```

`library_bench_after`

```
-> Table scan on <temporary>  (actual time=10..10.1 rows=566 loops=1)
    -> Aggregate using temporary table  (actual time=10..10 rows=566 loops=1)
        -> Nested loop inner join  (cost=9951 rows=58302) (actual time=0.437..7.39 rows=2395 loops=1)
            -> Covering index scan on r using uq_room_name  (cost=2.15 rows=19) (actual time=0.00933..0.0119 rows=19 loops=1)
            -> Index lookup on b using idx_booking_room_time (room_id = r.room_id), with index condition: (cast(b.start_time as date) between DATE'2026-11-30' and DATE'2026-12-29')  (cost=233 rows=3068) (actual time=0.368..0.384 rows=126 loops=19)
    -> Select #2 (subquery in projection; run only once)
        -> Aggregate: max(if((system_setting.setting_key = 'close_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL)), max(if((system_setting.setting_key = 'open_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL))  (cost=4.55 rows=1) (actual time=0.0108..0.0108 rows=1 loops=1)
            -> Table scan on System_Setting  (cost=1.55 rows=13) (actual time=0.004..0.00525 rows=13 loops=1)
```

## Report view, condition on start_time

```sql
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
             / (SELECT TIMESTAMPDIFF(MINUTE,
                         MAX(IF(setting_key = 'open_time',
                             CAST(CONCAT('2000-01-01 ', setting_value) AS DATETIME), NULL)),
                         MAX(IF(setting_key = 'close_time',
                             CAST(CONCAT('2000-01-01 ', setting_value) AS DATETIME), NULL)))
                FROM System_Setting), 1) AS occupancy_pct
FROM Booking b
JOIN Room r ON r.room_id = b.room_id
WHERE b.start_time >= DATE'2026-11-30' AND b.start_time < DATE'2026-12-29' + INTERVAL 1 DAY
GROUP BY DATE(b.start_time), r.room_id, r.room_name
```

`library_bench_before`

```
-> Table scan on <temporary>  (actual time=14.7..14.7 rows=566 loops=1)
    -> Aggregate using temporary table  (actual time=14.7..14.7 rows=566 loops=1)
        -> Nested loop inner join  (cost=7743 rows=6136) (actual time=10..12 rows=2395 loops=1)
            -> Filter: ((b.start_time >= DATE'2026-11-30') and (b.start_time < <cache>((DATE'2026-12-29' + interval 1 day))))  (cost=5596 rows=6136) (actual time=10..10.7 rows=2395 loops=1)
                -> Table scan on b  (cost=5596 rows=55233) (actual time=0.02..8.74 rows=55253 loops=1)
            -> Single-row index lookup on r using PRIMARY (room_id = b.room_id)  (cost=0.25 rows=1) (actual time=434e-6..453e-6 rows=1 loops=2395)
    -> Select #2 (subquery in projection; run only once)
        -> Aggregate: max(if((system_setting.setting_key = 'close_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL)), max(if((system_setting.setting_key = 'open_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL))  (cost=4.55 rows=1) (actual time=0.00996..0.01 rows=1 loops=1)
            -> Table scan on System_Setting  (cost=1.55 rows=13) (actual time=0.003..0.00438 rows=13 loops=1)
```

`library_bench_after`

```
-> Table scan on <temporary>  (actual time=14.7..14.8 rows=566 loops=1)
    -> Aggregate using temporary table  (actual time=14.7..14.7 rows=566 loops=1)
        -> Nested loop inner join  (cost=7743 rows=6136) (actual time=9.99..12 rows=2395 loops=1)
            -> Filter: ((b.start_time >= DATE'2026-11-30') and (b.start_time < <cache>((DATE'2026-12-29' + interval 1 day))))  (cost=5596 rows=6136) (actual time=9.99..10.7 rows=2395 loops=1)
                -> Table scan on b  (cost=5596 rows=55233) (actual time=0.0183..8.7 rows=55253 loops=1)
            -> Single-row index lookup on r using PRIMARY (room_id = b.room_id)  (cost=0.25 rows=1) (actual time=442e-6..461e-6 rows=1 loops=2395)
    -> Select #2 (subquery in projection; run only once)
        -> Aggregate: max(if((system_setting.setting_key = 'close_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL)), max(if((system_setting.setting_key = 'open_time'),cast(concat('2000-01-01 ',system_setting.setting_value) as datetime),NULL))  (cost=4.55 rows=1) (actual time=0.0102..0.0103 rows=1 loops=1)
            -> Table scan on System_Setting  (cost=1.55 rows=13) (actual time=0.00346..0.00467 rows=13 loops=1)
```
