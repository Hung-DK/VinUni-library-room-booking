-- =====================================================================
-- procedures.sql - stored procedures, triggers and the scheduled event
--
-- Load after seed.sql: the triggers must not run on the sample data.
--
-- The application changes bookings only through these procedures:
--   sp_create_booking, sp_modify_booking, sp_cancel_booking,
--   sp_leave_booking, sp_check_in, sp_check_out, sp_set_booking_status
-- and finds free rooms with sp_search_rooms. Librarians end a ban early
-- with sp_lift_ban. fn_bookings_made shows a user how much of the limits is used.
-- Each one runs in its own transaction, so do not call it inside another.
-- A broken rule raises SQLSTATE 45000 with a message for the user.
--
-- It registers and logs in users through sp_register_user and sp_get_login, and
-- changes passwords through sp_set_password.
--
-- Locks are always taken in the same order, to avoid deadlocks:
-- users (lowest id first), then the room, then an existing booking.
-- Two habits keep it that way:
--   * Lock a booking only by its primary key. Locking it through another
--     index can deadlock with an UPDATE, which locks the row before the index.
--   * Read into a variable with SELECT ... INTO. A subquery inside IF or
--     RETURN makes MySQL lock every row it reads.
-- =====================================================================

DELIMITER $$

-- ---------- Helpers --------------------------------------------------

CREATE FUNCTION fn_setting(p_key VARCHAR(50)) RETURNS VARCHAR(50)
READS SQL DATA
BEGIN
    DECLARE v_value VARCHAR(50);
    SELECT setting_value INTO v_value FROM System_Setting WHERE setting_key = p_key;
    RETURN v_value;
END$$

-- When the library opens and closes on this day. WEEKDAY() is 5 on Saturday and 6 on Sunday.
CREATE FUNCTION fn_open_time(p_day DATE) RETURNS TIME
READS SQL DATA
    RETURN CAST(fn_setting(IF(WEEKDAY(p_day) < 5, 'open_time', 'weekend_open_time')) AS TIME)$$

CREATE FUNCTION fn_close_time(p_day DATE) RETURNS TIME
READS SQL DATA
    RETURN CAST(fn_setting(IF(WEEKDAY(p_day) < 5, 'close_time', 'weekend_close_time')) AS TIME)$$

-- Start a transaction and lock every user it involves. Members are locked
-- too, because the foreign keys to User would lock them later in any order.
-- READ COMMITTED: checks made after waiting for a lock must see what the
-- other transaction just committed, not an older snapshot.
CREATE PROCEDURE sp_begin_and_lock_users(IN p_user_ids JSON)
BEGIN
    DECLARE v_user_id, v_found INT;
    DECLARE v_done BOOLEAN DEFAULT FALSE;
    DECLARE cur CURSOR FOR
        SELECT DISTINCT j.id
        FROM JSON_TABLE(p_user_ids, '$[*]' COLUMNS (id INT PATH '$')) AS j
        ORDER BY j.id;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = TRUE;

    COMMIT;
    SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
    START TRANSACTION;

    OPEN cur;
    lock_loop: LOOP
        FETCH cur INTO v_user_id;
        IF v_done THEN LEAVE lock_loop; END IF;
        SELECT COUNT(*) INTO v_found FROM `User` WHERE user_id = v_user_id FOR UPDATE;
    END LOOP;
    CLOSE cur;
END$$

-- The rules about the time. Used for booking and for the room search, so that
-- the search never offers a time that cannot be booked.
CREATE PROCEDURE sp_check_booking_time(IN p_start DATETIME, IN p_end DATETIME)
READS SQL DATA
BEGIN
    IF p_start < NOW() THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A booking cannot start in the past';
    END IF;
    IF p_start > NOW() + INTERVAL fn_setting('max_advance_days') DAY THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This date is too far ahead';
    END IF;
    IF TIMESTAMPDIFF(MINUTE, p_start, p_end) > fn_setting('max_duration_minutes') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The booking is longer than allowed';
    END IF;
    IF TIME(p_start) < fn_open_time(DATE(p_start))
       OR TIME(p_end) > fn_close_time(DATE(p_start)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The booking is outside opening hours';
    END IF;
END$$

-- How many bookings of a user count for the limits, in p_days days from
-- p_first_day. p_booking_id does not count: the booking being modified, or 0.
-- The rules below and the booking page both use this, so they always agree.
CREATE FUNCTION fn_bookings_made(
    p_user_id INT, p_first_day DATE, p_days INT, p_booking_id INT) RETURNS INT
READS SQL DATA
BEGIN
    DECLARE v_count INT;
    SELECT COUNT(*) INTO v_count FROM Booking
    WHERE user_id = p_user_id AND status <> 'Cancelled' AND booking_id <> p_booking_id
      AND start_time >= p_first_day AND start_time < p_first_day + INTERVAL p_days DAY;
    RETURN v_count;
END$$

-- Lock the room, then check every rule for a new or modified booking.
-- p_booking_id is the booking being modified, or 0 for a new one.
-- The 15-minute marks, same day and end after start are CHECK constraints.
CREATE PROCEDURE sp_check_booking_rules(
    IN p_creator_id INT, IN p_room_id INT, IN p_start DATETIME, IN p_end DATETIME,
    IN p_member_ids JSON, IN p_booking_id INT)
BEGIN
    DECLARE v_role, v_user_status, v_room_status VARCHAR(20);
    DECLARE v_capacity, v_members, v_count INT;
    DECLARE v_day, v_monday DATE;

    SELECT capacity, status INTO v_capacity, v_room_status
    FROM Room WHERE room_id = p_room_id FOR UPDATE;
    IF NOT (v_room_status <=> 'Active') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This room is not available for booking';
    END IF;

    -- The creator
    SELECT role, status INTO v_role, v_user_status FROM `User` WHERE user_id = p_creator_id;
    IF NOT (v_user_status <=> 'Active') OR v_role = 'Librarian' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only active students and staff can book rooms';
    END IF;
    SELECT COUNT(*) INTO v_count FROM Ban
    WHERE user_id = p_creator_id AND start_date <= NOW() AND end_date > NOW();
    IF v_count > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This user is banned from booking';
    END IF;

    -- The group
    SELECT COUNT(DISTINCT u.user_id) INTO v_members
    FROM JSON_TABLE(p_member_ids, '$[*]' COLUMNS (id INT PATH '$')) AS j
    JOIN `User` u ON u.user_id = j.id
    WHERE u.user_id <> p_creator_id;
    IF NOT (JSON_LENGTH(p_member_ids) <=> v_members) THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Add each person only once, without the person who books';
    END IF;
    IF 1 + v_members < fn_setting('min_group_size') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The group is too small. Please add more people.';
    END IF;
    IF 1 + v_members > v_capacity THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The group is larger than the room capacity';
    END IF;

    CALL sp_check_booking_time(p_start, p_end);

    -- The creator's daily and weekly limits
    SET v_day = DATE(p_start), v_monday = DATE(p_start) - INTERVAL WEEKDAY(p_start) DAY;
    IF fn_bookings_made(p_creator_id, v_day, 1, p_booking_id)
       >= fn_setting('max_bookings_per_day') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The daily booking limit is reached';
    END IF;
    IF fn_bookings_made(p_creator_id, v_monday, 7, p_booking_id)
       >= fn_setting('max_bookings_per_week') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The weekly booking limit is reached';
    END IF;

    -- Overlap. A Confirmed booking past its grace period no longer holds
    -- the room, even if the event has not run yet (as in vw_room_status_now).
    SELECT COUNT(*) INTO v_count FROM Booking
    WHERE room_id = p_room_id AND booking_id <> p_booking_id
      AND start_time >= v_day AND start_time < p_end AND end_time > p_start
      AND (status = 'CheckedIn'
           OR (status = 'Confirmed'
               AND start_time > NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE));
    IF v_count > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The room is already booked at this time';
    END IF;
END$$

-- ---------- Room search ----------------------------------------------

-- Active rooms that are free for the whole time, hold enough people and have
-- every amenity asked for. p_amenity_ids is a JSON array, e.g. '[1, 3]'.
CREATE PROCEDURE sp_search_rooms(
    IN p_start DATETIME, IN p_end DATETIME, IN p_min_capacity INT, IN p_amenity_ids JSON)
READS SQL DATA
BEGIN
    -- For a booking, CHECK constraints do this. A search inserts nothing.
    IF NOT (p_end > p_start) OR DATE(p_start) <> DATE(p_end) THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'The end time must be after the start time, on the same day';
    END IF;
    CALL sp_check_booking_time(p_start, p_end);

    SELECT r.room_id, r.room_name, r.floor, r.capacity,
           (SELECT GROUP_CONCAT(a.amenity_name ORDER BY a.amenity_name SEPARATOR ', ')
            FROM Room_Amenity ra JOIN Amenity a ON a.amenity_id = ra.amenity_id
            WHERE ra.room_id = r.room_id) AS amenities
    FROM Room r
    WHERE r.status = 'Active' AND r.capacity >= p_min_capacity
      -- The same overlap rule as in sp_check_booking_rules. Without the hint, MySQL
      -- reads the whole table Booking instead of an index (docs/performance.md).
      AND NOT EXISTS (
          SELECT /*+ SEMIJOIN(FIRSTMATCH) */ 1 FROM Booking b
          WHERE b.room_id = r.room_id
            AND b.start_time >= DATE(p_start) AND b.start_time < p_end AND b.end_time > p_start
            AND (b.status = 'CheckedIn'
                 OR (b.status = 'Confirmed'
                     AND b.start_time > NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE)))
      -- The room has as many of the amenities as were asked for
      AND (SELECT COUNT(*) FROM Room_Amenity ra
           WHERE ra.room_id = r.room_id AND ra.amenity_id IN
               (SELECT j.id FROM JSON_TABLE(p_amenity_ids, '$[*]' COLUMNS (id INT PATH '$')) AS j))
          = (SELECT COUNT(DISTINCT j.id)
             FROM JSON_TABLE(p_amenity_ids, '$[*]' COLUMNS (id INT PATH '$')) AS j)
    ORDER BY r.room_name;
END$$

-- ---------- Triggers -------------------------------------------------

-- A room and a time as text, for example "A102, 31 Dec 14:00 to 15:00"
CREATE FUNCTION fn_room_and_time(p_room_id INT, p_start DATETIME, p_end DATETIME) RETURNS VARCHAR(100)
READS SQL DATA
BEGIN
    DECLARE v_text VARCHAR(100);
    SELECT CONCAT(room_name, DATE_FORMAT(p_start, ', %e %b %H:%i'), DATE_FORMAT(p_end, ' to %H:%i'))
    INTO v_text FROM Room WHERE room_id = p_room_id;
    RETURN v_text;
END$$

-- Audit log. The procedures put the acting user in @booking_actor; it is
-- NULL when the scheduled event makes the change.
CREATE TRIGGER trg_booking_insert_log AFTER INSERT ON Booking
FOR EACH ROW
    INSERT INTO Booking_Log (booking_id, old_status, new_status, changed_by)
    VALUES (NEW.booking_id, NULL, NEW.status, @booking_actor)$$

CREATE TRIGGER trg_booking_update_log AFTER UPDATE ON Booking
FOR EACH ROW
BEGIN
    IF OLD.status <> NEW.status THEN
        INSERT INTO Booking_Log (booking_id, old_status, new_status, changed_by)
        VALUES (NEW.booking_id, OLD.status, NEW.status, @booking_actor);
    END IF;
    -- The status stays the same here, so details says what changed.
    IF OLD.room_id <> NEW.room_id OR OLD.start_time <> NEW.start_time OR OLD.end_time <> NEW.end_time THEN
        INSERT INTO Booking_Log (booking_id, old_status, new_status, changed_by, details)
        VALUES (NEW.booking_id, NEW.status, NEW.status, @booking_actor,
                CONCAT(fn_room_and_time(OLD.room_id, OLD.start_time, OLD.end_time), ', moved to ',
                       fn_room_and_time(NEW.room_id, NEW.start_time, NEW.end_time)));
    END IF;
END$$

-- Who changed a user or a setting. The app puts the acting user in @actor (see
-- transaction() in app/db.py); it is NULL when the change is made without the app.
CREATE TRIGGER trg_user_update_log AFTER UPDATE ON `User`
FOR EACH ROW
BEGIN
    IF OLD.role <> NEW.role THEN
        INSERT INTO Admin_Log (changed_by, user_id, old_value, new_value)
        VALUES (@actor, NEW.user_id, OLD.role, NEW.role);
    END IF;
    IF OLD.status <> NEW.status THEN
        INSERT INTO Admin_Log (changed_by, user_id, old_value, new_value)
        VALUES (@actor, NEW.user_id, OLD.status, NEW.status);
    END IF;
    -- Only words: librarians can read this table, and must never see a hash.
    IF OLD.password_hash <> NEW.password_hash THEN
        INSERT INTO Admin_Log (changed_by, user_id, old_value, new_value)
        VALUES (@actor, NEW.user_id, 'Old password', 'New password');
    END IF;
END$$

-- The settings page saves all settings at once, also the ones that stay the same.
CREATE TRIGGER trg_setting_update_log AFTER UPDATE ON System_Setting
FOR EACH ROW
BEGIN
    IF OLD.setting_value <> NEW.setting_value THEN
        INSERT INTO Admin_Log (changed_by, setting_key, old_value, new_value)
        VALUES (@actor, NEW.setting_key, OLD.setting_value, NEW.setting_value);
    END IF;
END$$

-- Ban the creator when a penalty reaches the threshold. Only penalties
-- since the last ban ended count, so a banned user is not banned again.
CREATE TRIGGER trg_penalty_ban AFTER INSERT ON Penalty
FOR EACH ROW
BEGIN
    DECLARE v_user_id, v_penalties INT;
    DECLARE v_last_ban_end DATETIME;

    SELECT user_id INTO v_user_id FROM Booking WHERE booking_id = NEW.booking_id;
    SELECT MAX(end_date) INTO v_last_ban_end FROM Ban WHERE user_id = v_user_id;

    SELECT COUNT(*) INTO v_penalties
    FROM Penalty p JOIN Booking b ON b.booking_id = p.booking_id
    WHERE b.user_id = v_user_id
      AND p.created_at > NEW.created_at - INTERVAL fn_setting('ban_window_days') DAY
      AND p.created_at >= COALESCE(v_last_ban_end, p.created_at);

    IF v_penalties >= fn_setting('ban_threshold') THEN
        INSERT INTO Ban (user_id, start_date, end_date, reason)
        VALUES (v_user_id, NEW.created_at,
                NEW.created_at + INTERVAL fn_setting('ban_days') DAY,
                CONCAT(fn_setting('ban_threshold'), ' penalties within ',
                       fn_setting('ban_window_days'), ' days'));
    END IF;
END$$

-- ---------- Booking procedures ---------------------------------------

-- p_member_ids: the other people as a JSON array of user ids, e.g. '[12, 57]'.
-- Returns one row with the new booking_id.
CREATE PROCEDURE sp_create_booking(
    IN p_user_id INT, IN p_room_id INT, IN p_start DATETIME, IN p_end DATETIME,
    IN p_purpose VARCHAR(255), IN p_member_ids JSON)
BEGIN
    DECLARE v_booking_id INT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        SET @booking_actor = NULL;
        RESIGNAL;
    END;

    CALL sp_begin_and_lock_users(JSON_MERGE_PRESERVE(p_member_ids, JSON_ARRAY(p_user_id)));
    CALL sp_check_booking_rules(p_user_id, p_room_id, p_start, p_end, p_member_ids, 0);

    SET @booking_actor = p_user_id;
    INSERT INTO Booking (user_id, room_id, start_time, end_time, purpose)
    VALUES (p_user_id, p_room_id, p_start, p_end, p_purpose);
    SET v_booking_id = LAST_INSERT_ID();
    INSERT INTO Booking_Member (booking_id, user_id)
    SELECT v_booking_id, j.id
    FROM JSON_TABLE(p_member_ids, '$[*]' COLUMNS (id INT PATH '$')) AS j;
    SET @booking_actor = NULL;
    COMMIT;

    SELECT v_booking_id AS booking_id;
END$$

-- Replace the room, time, purpose and members of an upcoming booking.
-- p_actor_id is the creator or a librarian. The same rules apply to both, but
-- shortly before the start only a librarian can move the booking to a later time.
CREATE PROCEDURE sp_modify_booking(
    IN p_actor_id INT, IN p_booking_id INT, IN p_room_id INT, IN p_start DATETIME,
    IN p_end DATETIME, IN p_purpose VARCHAR(255), IN p_member_ids JSON)
BEGIN
    DECLARE v_creator_id, v_room_id INT;
    DECLARE v_old_start DATETIME;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        SET @booking_actor = NULL;
        RESIGNAL;
    END;

    SELECT user_id INTO v_creator_id FROM Booking WHERE booking_id = p_booking_id;
    CALL sp_begin_and_lock_users(
        JSON_MERGE_PRESERVE(p_member_ids, JSON_ARRAY(v_creator_id, p_actor_id)));
    SELECT room_id INTO v_room_id FROM Room WHERE room_id = p_room_id FOR UPDATE;
    CALL sp_lock_upcoming_booking(p_actor_id, p_booking_id);
    -- Cancelling now gives a penalty (see sp_cancel_booking). Without this rule, the
    -- creator could move the booking to another day first, and then cancel it for free.
    SELECT start_time INTO v_old_start FROM Booking WHERE booking_id = p_booking_id;
    IF p_actor_id = v_creator_id AND p_start > v_old_start
       AND v_old_start < NOW() + INTERVAL fn_setting('late_cancel_minutes') MINUTE THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'This booking starts soon, so it cannot be moved to a later time any more';
    END IF;
    CALL sp_check_booking_rules(v_creator_id, p_room_id, p_start, p_end, p_member_ids, p_booking_id);

    SET @booking_actor = p_actor_id;
    UPDATE Booking
    SET room_id = p_room_id, start_time = p_start, end_time = p_end, purpose = p_purpose
    WHERE booking_id = p_booking_id;
    DELETE FROM Booking_Member WHERE booking_id = p_booking_id;
    INSERT INTO Booking_Member (booking_id, user_id)
    SELECT p_booking_id, j.id
    FROM JSON_TABLE(p_member_ids, '$[*]' COLUMNS (id INT PATH '$')) AS j;
    SET @booking_actor = NULL;
    COMMIT;
END$$

-- p_actor_id is the creator or a librarian. A late cancellation gives the
-- creator a penalty.
CREATE PROCEDURE sp_cancel_booking(IN p_actor_id INT, IN p_booking_id INT)
BEGIN
    DECLARE v_creator_id INT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        SET @booking_actor = NULL;
        RESIGNAL;
    END;

    SELECT user_id INTO v_creator_id FROM Booking WHERE booking_id = p_booking_id;
    CALL sp_begin_and_lock_users(JSON_ARRAY(v_creator_id, p_actor_id));
    CALL sp_lock_upcoming_booking(p_actor_id, p_booking_id);

    SET @booking_actor = p_actor_id;
    UPDATE Booking SET status = 'Cancelled' WHERE booking_id = p_booking_id;
    INSERT INTO Penalty (booking_id, reason)
    SELECT booking_id, 'LateCancel' FROM Booking
    WHERE booking_id = p_booking_id
      AND start_time < NOW() + INTERVAL fn_setting('late_cancel_minutes') MINUTE;
    SET @booking_actor = NULL;
    COMMIT;
END$$

-- A member leaves the group of an upcoming booking. The creator can only cancel it. A booking
-- never breaks its own rules, so enough people must stay.
CREATE PROCEDURE sp_leave_booking(IN p_user_id INT, IN p_booking_id INT)
BEGIN
    DECLARE v_creator_id, v_found, v_members INT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SELECT user_id INTO v_creator_id FROM Booking WHERE booking_id = p_booking_id;
    CALL sp_begin_and_lock_users(JSON_ARRAY(v_creator_id, p_user_id));
    SELECT COUNT(*) INTO v_found FROM Booking
    WHERE booking_id = p_booking_id AND status = 'Confirmed' AND start_time > NOW() FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only upcoming bookings can be changed';
    END IF;
    SELECT COUNT(*) INTO v_found FROM Booking_Member
    WHERE booking_id = p_booking_id AND user_id = p_user_id;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'You are not a member of this booking';
    END IF;
    -- The members without this one, plus the creator: as many as there are members now
    SELECT COUNT(*) INTO v_members FROM Booking_Member WHERE booking_id = p_booking_id;
    IF v_members < fn_setting('min_group_size') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT =
            'Without you, the group is too small. Please ask the person who booked to add somebody or to cancel.';
    END IF;

    DELETE FROM Booking_Member WHERE booking_id = p_booking_id AND user_id = p_user_id;
    INSERT INTO Booking_Log (booking_id, old_status, new_status, changed_by, details)
    VALUES (p_booking_id, 'Confirmed', 'Confirmed', p_user_id, 'Left the group');
    COMMIT;
END$$

-- Used by modify and cancel: lock the booking, and check that this user may
-- change it and that it has not started.
CREATE PROCEDURE sp_lock_upcoming_booking(IN p_actor_id INT, IN p_booking_id INT)
BEGIN
    DECLARE v_creator_id, v_is_librarian INT;
    DECLARE v_status VARCHAR(20);
    DECLARE v_start DATETIME;

    SELECT user_id, status, start_time INTO v_creator_id, v_status, v_start
    FROM Booking WHERE booking_id = p_booking_id FOR UPDATE;
    IF v_creator_id IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This booking does not exist';
    END IF;
    SELECT COUNT(*) INTO v_is_librarian FROM `User`
    WHERE user_id = p_actor_id AND role = 'Librarian' AND status = 'Active';
    IF NOT (p_actor_id <=> v_creator_id) AND v_is_librarian = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Only the creator or a librarian can change this booking';
    END IF;
    IF v_status <> 'Confirmed' OR v_start <= NOW() THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only upcoming bookings can be changed';
    END IF;
END$$

-- ---------- Check-in and check-out -----------------------------------

-- p_checkin_code comes from the room's QR code. The booking is found from
-- the room, the time and the user, who is the creator or a member.
-- Returns one row with the booking_id.
CREATE PROCEDURE sp_check_in(IN p_user_id INT, IN p_checkin_code VARCHAR(10))
BEGIN
    DECLARE v_booking_id, v_room_id INT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        SET @booking_actor = NULL;
        RESIGNAL;
    END;

    CALL sp_begin_and_lock_users(JSON_ARRAY(p_user_id));
    -- Lock the room, so nobody can book it as unclaimed at the same moment.
    SELECT room_id INTO v_room_id FROM Room WHERE checkin_code = p_checkin_code FOR UPDATE;
    SELECT b.booking_id INTO v_booking_id
    FROM Booking b
    WHERE b.room_id = v_room_id
      AND b.status = 'Confirmed'
      AND b.start_time <= NOW() + INTERVAL fn_setting('checkin_open_minutes') MINUTE
      AND b.start_time >  NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE
      AND (b.user_id = p_user_id
           OR EXISTS (SELECT 1 FROM Booking_Member m
                      WHERE m.booking_id = b.booking_id AND m.user_id = p_user_id))
    ORDER BY b.start_time LIMIT 1;

    -- Check again while locking: the booking may just have changed.
    SET @booking_actor = p_user_id;
    UPDATE Booking SET status = 'CheckedIn'
    WHERE booking_id = v_booking_id AND room_id = v_room_id AND status = 'Confirmed'
      AND start_time <= NOW() + INTERVAL fn_setting('checkin_open_minutes') MINUTE
      AND start_time >  NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE;
    IF ROW_COUNT() = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'You have no booking to check in to now. Please check the room code and the time.';
    END IF;
    INSERT INTO CheckIn (booking_id, checked_in_by) VALUES (v_booking_id, p_user_id);
    SET @booking_actor = NULL;
    COMMIT;

    SELECT v_booking_id AS booking_id;
END$$

CREATE PROCEDURE sp_check_out(IN p_user_id INT, IN p_checkin_code VARCHAR(10))
BEGIN
    DECLARE v_booking_id INT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        SET @booking_actor = NULL;
        RESIGNAL;
    END;

    CALL sp_begin_and_lock_users(JSON_ARRAY(p_user_id));
    SELECT b.booking_id INTO v_booking_id
    FROM Booking b JOIN Room r ON r.room_id = b.room_id
    WHERE r.checkin_code = p_checkin_code
      AND b.status = 'CheckedIn'
      AND (b.user_id = p_user_id
           OR EXISTS (SELECT 1 FROM Booking_Member m
                      WHERE m.booking_id = b.booking_id AND m.user_id = p_user_id))
    ORDER BY b.start_time LIMIT 1;

    SET @booking_actor = p_user_id;
    UPDATE Booking SET status = 'Completed'
    WHERE booking_id = v_booking_id AND status = 'CheckedIn';
    IF ROW_COUNT() = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'You have no booking to check out of. Please check the room code.';
    END IF;
    UPDATE CheckIn SET checkout_time = NOW() WHERE booking_id = v_booking_id;
    SET @booking_actor = NULL;
    COMMIT;

    SELECT v_booking_id AS booking_id;
END$$

-- ---------- A librarian corrects the status ---------------------------

-- The statuses that a librarian can give this booking now, for example
-- 'Completed,Cancelled'. The procedure below and the page of the booking both use
-- this, so they always agree. An upcoming booking is cancelled with sp_cancel_booking.
CREATE FUNCTION fn_next_statuses(
    p_status VARCHAR(20), p_start DATETIME, p_end DATETIME) RETURNS VARCHAR(100)
READS SQL DATA
BEGIN
    DECLARE v_opens, v_too_late DATETIME;
    SET v_opens = p_start - INTERVAL fn_setting('checkin_open_minutes') MINUTE,
        v_too_late = p_start + INTERVAL fn_setting('noshow_grace_minutes') MINUTE;
    RETURN CONCAT_WS(',',       -- leaves out every NULL
        IF(p_status <> 'Confirmed' AND NOW() < p_start, 'Confirmed', NULL),
        IF(p_status <> 'CheckedIn' AND NOW() >= v_opens AND NOW() < p_end, 'CheckedIn', NULL),
        IF(p_status <> 'Completed' AND NOW() >= p_start, 'Completed', NULL),
        IF(p_status <> 'Cancelled' AND NOW() >= p_start, 'Cancelled', NULL),
        IF(p_status <> 'NoShow' AND NOW() >= v_too_late, 'NoShow', NULL));
END$$

-- For example, a group was there but forgot to check in. NoShow gives the creator a
-- penalty, and every other status takes the penalty of this booking back. A ban that
-- has already begun stays: sp_lift_ban ends it.
CREATE PROCEDURE sp_set_booking_status(
    IN p_actor_id INT, IN p_booking_id INT, IN p_status VARCHAR(20))
BEGIN
    DECLARE v_creator_id, v_room_id, v_count INT;
    DECLARE v_status VARCHAR(20);
    DECLARE v_start, v_end DATETIME;
    DECLARE v_members JSON;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        SET @booking_actor = NULL;
        RESIGNAL;
    END;

    SELECT user_id INTO v_creator_id FROM Booking WHERE booking_id = p_booking_id;
    CALL sp_begin_and_lock_users(JSON_ARRAY(v_creator_id, p_actor_id));
    SELECT COUNT(*) INTO v_count FROM `User`
    WHERE user_id = p_actor_id AND role = 'Librarian' AND status = 'Active';
    IF v_count = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only a librarian can change the status';
    END IF;

    SELECT room_id INTO v_room_id FROM Booking WHERE booking_id = p_booking_id;
    SELECT COUNT(*) INTO v_count FROM Room WHERE room_id = v_room_id FOR UPDATE;
    SELECT status, start_time, end_time INTO v_status, v_start, v_end
    FROM Booking WHERE booking_id = p_booking_id FOR UPDATE;
    IF COALESCE(FIND_IN_SET(p_status, fn_next_statuses(v_status, v_start, v_end)), 0) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This booking cannot get this status now';
    END IF;

    -- A cancelled or missed booking gets its room back, if nobody else has it now
    IF v_status IN ('Cancelled', 'NoShow') AND p_status IN ('Confirmed', 'CheckedIn', 'Completed') THEN
        SELECT COUNT(*) INTO v_count FROM Booking
        WHERE room_id = v_room_id AND booking_id <> p_booking_id
          AND status IN ('Confirmed', 'CheckedIn', 'Completed')
          AND start_time >= DATE(v_start) AND start_time < v_end AND end_time > v_start;
        IF v_count > 0 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Another group has booked the room at this time';
        END IF;
    END IF;
    -- An upcoming booking must still follow every rule, like a new one
    IF p_status = 'Confirmed' THEN
        SELECT COALESCE(JSON_ARRAYAGG(user_id), JSON_ARRAY()) INTO v_members
        FROM Booking_Member WHERE booking_id = p_booking_id;
        CALL sp_check_booking_rules(v_creator_id, v_room_id, v_start, v_end, v_members, p_booking_id);
    END IF;

    SET @booking_actor = p_actor_id;
    UPDATE Booking SET status = p_status WHERE booking_id = p_booking_id;
    SET @booking_actor = NULL;

    DELETE FROM Penalty WHERE booking_id = p_booking_id;
    IF p_status = 'NoShow' THEN
        INSERT INTO Penalty (booking_id, reason) VALUES (p_booking_id, 'NoShow');
    END IF;

    IF p_status = 'CheckedIn' THEN
        INSERT INTO CheckIn (booking_id, checked_in_by) VALUES (p_booking_id, p_actor_id)
        ON DUPLICATE KEY UPDATE checkout_time = NULL;
    ELSEIF p_status = 'Completed' THEN
        UPDATE CheckIn SET checkout_time = COALESCE(checkout_time, NOW()) WHERE booking_id = p_booking_id;
    ELSE        -- nobody was in the room
        DELETE FROM CheckIn WHERE booking_id = p_booking_id;
    END IF;
    COMMIT;
END$$

-- ---------- Bans -----------------------------------------------------

-- End a user's current ban now. The row stays as history. Penalties from
-- before this moment do not count toward the next ban (see trg_penalty_ban).
CREATE PROCEDURE sp_lift_ban(IN p_actor_id INT, IN p_user_id INT)
BEGIN
    DECLARE v_is_librarian INT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    CALL sp_begin_and_lock_users(JSON_ARRAY(p_user_id, p_actor_id));
    SELECT COUNT(*) INTO v_is_librarian FROM `User`
    WHERE user_id = p_actor_id AND role = 'Librarian' AND status = 'Active';
    IF v_is_librarian = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only a librarian can lift a ban';
    END IF;

    UPDATE Ban SET end_date = NOW()
    WHERE user_id = p_user_id AND start_date <= NOW() AND end_date > NOW();
    IF ROW_COUNT() = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This user is not banned now';
    END IF;
    COMMIT;
END$$

-- ---------- Registration and login -----------------------------------

-- The app hashes passwords with scrypt, and these encrypt and decrypt that
-- hash. p_key is PASSWORD_KEY from .env: it is never stored in the database.
-- Both set the encryption mode, because MySQL's default (ECB) ignores the IV.

-- Always creates a Student. Only a librarian can change the role later.
-- Returns one row with the new user_id.
CREATE PROCEDURE sp_register_user(
    IN p_name VARCHAR(100), IN p_email VARCHAR(255),
    IN p_scrypt_hash VARCHAR(255), IN p_key VARCHAR(255))
BEGIN
    DECLARE v_iv BINARY(16) DEFAULT RANDOM_BYTES(16);
    DECLARE EXIT HANDLER FOR 1062   -- duplicate email
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This email is already registered';

    SET SESSION block_encryption_mode = 'aes-256-cbc';
    INSERT INTO `User` (full_name, email, password_hash, password_iv, role)
    VALUES (p_name, p_email,
            AES_ENCRYPT(p_scrypt_hash, UNHEX(SHA2(p_key, 256)), v_iv), v_iv, 'Student');

    SELECT LAST_INSERT_ID() AS user_id;
END$$

-- Returns the user with this email, or no row. The app checks the password
-- against password_hash, which is NULL if the key is wrong.
CREATE PROCEDURE sp_get_login(IN p_email VARCHAR(255), IN p_key VARCHAR(255))
BEGIN
    SET SESSION block_encryption_mode = 'aes-256-cbc';
    SELECT user_id, full_name, role, status,
           CONVERT(AES_DECRYPT(password_hash, UNHEX(SHA2(p_key, 256)), password_iv)
                   USING utf8mb4) AS password_hash
    FROM `User`
    WHERE email = p_email;
END$$

-- A new password: from the user, or from a librarian for somebody who forgot the old one.
-- The app has checked the old password of the user before.
CREATE PROCEDURE sp_set_password(
    IN p_actor_id INT, IN p_user_id INT, IN p_scrypt_hash VARCHAR(255), IN p_key VARCHAR(255))
BEGIN
    DECLARE v_is_librarian INT;
    DECLARE v_iv BINARY(16) DEFAULT RANDOM_BYTES(16);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        SET @actor = NULL;
        RESIGNAL;
    END;

    SELECT COUNT(*) INTO v_is_librarian FROM `User`
    WHERE user_id = p_actor_id AND role = 'Librarian' AND status = 'Active';
    IF NOT (p_actor_id <=> p_user_id) AND v_is_librarian = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Only a librarian can give somebody else a new password';
    END IF;

    SET SESSION block_encryption_mode = 'aes-256-cbc';
    SET @actor = p_actor_id;        -- for trg_user_update_log
    UPDATE `User`
    SET password_hash = AES_ENCRYPT(p_scrypt_hash, UNHEX(SHA2(p_key, 256)), v_iv), password_iv = v_iv
    WHERE user_id = p_user_id;
    SET @actor = NULL;
END$$

-- ---------- Scheduled event ------------------------------------------

-- Complete bookings that have ended, and turn missed ones into no-shows.
-- Each booking has its own transaction, so users are never blocked for long.
-- Safe to run twice: each UPDATE checks the status again.
CREATE PROCEDURE sp_close_expired_bookings()
BEGIN
    DECLARE v_booking_id, v_creator_id INT;
    DECLARE v_done BOOLEAN DEFAULT FALSE;
    DECLARE cur CURSOR FOR
        SELECT booking_id, user_id FROM Booking
        WHERE (status = 'Confirmed'
               AND start_time <= NOW() - INTERVAL fn_setting('noshow_grace_minutes') MINUTE)
           OR (status = 'CheckedIn' AND end_time <= NOW())
        ORDER BY start_time;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = TRUE;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET @booking_actor = NULL;
    OPEN cur;
    booking_loop: LOOP
        FETCH cur INTO v_booking_id, v_creator_id;
        IF v_done THEN LEAVE booking_loop; END IF;
        CALL sp_begin_and_lock_users(JSON_ARRAY(v_creator_id));
        UPDATE Booking SET status = 'NoShow'
        WHERE booking_id = v_booking_id AND status = 'Confirmed';
        IF ROW_COUNT() = 1 THEN
            INSERT INTO Penalty (booking_id, reason) VALUES (v_booking_id, 'NoShow');
        ELSE
            UPDATE Booking SET status = 'Completed'
            WHERE booking_id = v_booking_id AND status = 'CheckedIn' AND end_time <= NOW();
        END IF;
        COMMIT;
    END LOOP;
    CLOSE cur;
END$$

CREATE EVENT ev_close_expired_bookings
ON SCHEDULE EVERY 1 MINUTE
DO CALL sp_close_expired_bookings()$$

DELIMITER ;
