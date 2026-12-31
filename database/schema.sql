-- =====================================================================
-- VinUni Library Study Room Booking System - schema.sql
-- MySQL 26.7.0 (CHECK constraints need 8.0.16 or later)
--
-- Creates the 12 tables and the default system settings.
-- Secondary indexes and views are in views.sql.
-- Load order: schema.sql, seed.sql, procedures.sql, views.sql, security.sql
-- =====================================================================

-- ---------- Users ----------------------------------------------------

CREATE TABLE `User` (
    user_id       INT            NOT NULL AUTO_INCREMENT,
    full_name     VARCHAR(100)   NOT NULL,
    email         VARCHAR(255)   NOT NULL,
    password_hash VARBINARY(255) NOT NULL,   -- scrypt hash, encrypted with AES-256
    password_iv   BINARY(16)     NOT NULL,   -- random, different for every user
    role          ENUM('Student', 'Staff', 'Librarian') NOT NULL,
    status        ENUM('Active', 'Inactive') NOT NULL DEFAULT 'Active',
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_user_email (email),
    CONSTRAINT chk_user_email CHECK (email LIKE '%_@vinuni.edu.vn')
);

-- ---------- System settings ------------------------------------------

CREATE TABLE System_Setting (
    setting_key   VARCHAR(50)  NOT NULL,
    setting_value VARCHAR(50)  NOT NULL,
    description   VARCHAR(255) NOT NULL,
    PRIMARY KEY (setting_key)
);

-- ---------- Rooms and amenities --------------------------------------

CREATE TABLE Room (
    room_id      INT         NOT NULL AUTO_INCREMENT,
    room_name    VARCHAR(50) NOT NULL,
    floor        TINYINT     NOT NULL,
    capacity     TINYINT     NOT NULL,
    checkin_code VARCHAR(10) NOT NULL,
    status       ENUM('Active', 'Inactive') NOT NULL DEFAULT 'Active',
    PRIMARY KEY (room_id),
    UNIQUE KEY uq_room_name (room_name),
    UNIQUE KEY uq_room_checkin_code (checkin_code),
    CONSTRAINT chk_room_capacity CHECK (capacity >= 2)
);

CREATE TABLE Amenity (
    amenity_id   INT         NOT NULL AUTO_INCREMENT,
    amenity_name VARCHAR(50) NOT NULL,
    PRIMARY KEY (amenity_id),
    UNIQUE KEY uq_amenity_name (amenity_name)
);

CREATE TABLE Room_Amenity (
    room_id    INT NOT NULL,
    amenity_id INT NOT NULL,
    PRIMARY KEY (room_id, amenity_id),
    CONSTRAINT fk_ra_room    FOREIGN KEY (room_id)    REFERENCES Room (room_id) ON DELETE CASCADE,
    CONSTRAINT fk_ra_amenity FOREIGN KEY (amenity_id)
        REFERENCES Amenity (amenity_id) ON DELETE CASCADE
);

-- ---------- Bookings -------------------------------------------------

CREATE TABLE Booking (
    booking_id INT          NOT NULL AUTO_INCREMENT,
    user_id    INT          NOT NULL,          -- the creator, who is responsible for the booking
    room_id    INT          NOT NULL,
    start_time DATETIME     NOT NULL,
    end_time   DATETIME     NOT NULL,
    purpose    VARCHAR(255) NOT NULL,
    status     ENUM('Confirmed', 'CheckedIn', 'Completed', 'Cancelled', 'NoShow')
                            NOT NULL DEFAULT 'Confirmed',
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (booking_id),
    CONSTRAINT fk_booking_user FOREIGN KEY (user_id) REFERENCES `User` (user_id),
    CONSTRAINT fk_booking_room FOREIGN KEY (room_id) REFERENCES Room (room_id),
    CONSTRAINT chk_booking_times    CHECK (end_time > start_time),
    CONSTRAINT chk_booking_same_day CHECK (DATE(start_time) = DATE(end_time)),
    CONSTRAINT chk_booking_start_quarter
        CHECK (MINUTE(start_time) % 15 = 0 AND SECOND(start_time) = 0),
    CONSTRAINT chk_booking_end_quarter
        CHECK (MINUTE(end_time) % 15 = 0 AND SECOND(end_time) = 0),
    CONSTRAINT chk_booking_purpose  CHECK (TRIM(purpose) <> '')
);

-- The other people in a group booking. The creator is not repeated here,
-- so group size = 1 + number of Booking_Member rows.
CREATE TABLE Booking_Member (
    booking_id INT NOT NULL,
    user_id    INT NOT NULL,
    PRIMARY KEY (booking_id, user_id),
    CONSTRAINT fk_bm_booking FOREIGN KEY (booking_id)
        REFERENCES Booking (booking_id) ON DELETE CASCADE,
    CONSTRAINT fk_bm_user    FOREIGN KEY (user_id)    REFERENCES `User` (user_id)
);

CREATE TABLE CheckIn (
    checkin_id    INT      NOT NULL AUTO_INCREMENT,
    booking_id    INT      NOT NULL,
    checked_in_by INT      NOT NULL,           -- the creator or any member
    checkin_time  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    checkout_time DATETIME NULL,
    PRIMARY KEY (checkin_id),
    UNIQUE KEY uq_checkin_booking (booking_id),
    CONSTRAINT fk_checkin_booking FOREIGN KEY (booking_id)    REFERENCES Booking (booking_id),
    CONSTRAINT fk_checkin_user    FOREIGN KEY (checked_in_by) REFERENCES `User` (user_id),
    CONSTRAINT chk_checkin_times CHECK (checkout_time IS NULL OR checkout_time >= checkin_time)
);

-- ---------- Penalties, bans and logs ---------------------------------

-- No user_id: the penalised user is always the booking's creator.
CREATE TABLE Penalty (
    penalty_id INT      NOT NULL AUTO_INCREMENT,
    booking_id INT      NOT NULL,
    reason     ENUM('NoShow', 'LateCancel') NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (penalty_id),
    UNIQUE KEY uq_penalty_booking (booking_id),
    CONSTRAINT fk_penalty_booking FOREIGN KEY (booking_id) REFERENCES Booking (booking_id)
);

CREATE TABLE Ban (
    ban_id     INT          NOT NULL AUTO_INCREMENT,
    user_id    INT          NOT NULL,
    start_date DATETIME     NOT NULL,
    end_date   DATETIME     NOT NULL,
    reason     VARCHAR(255) NOT NULL,
    PRIMARY KEY (ban_id),
    UNIQUE KEY uq_ban_user_start (user_id, start_date),
    CONSTRAINT fk_ban_user FOREIGN KEY (user_id) REFERENCES `User` (user_id),
    CONSTRAINT chk_ban_dates CHECK (end_date >= start_date)
);

-- old_status is NULL when the booking is created.
-- changed_by is NULL when the scheduled event made the change.
-- details is only filled for another room or time, or if a member left the group. Then
-- both statuses are the same.
CREATE TABLE Booking_Log (
    log_id     BIGINT   NOT NULL AUTO_INCREMENT,
    booking_id INT      NOT NULL,
    old_status ENUM('Confirmed', 'CheckedIn', 'Completed', 'Cancelled', 'NoShow') NULL,
    new_status ENUM('Confirmed', 'CheckedIn', 'Completed', 'Cancelled', 'NoShow') NOT NULL,
    changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    changed_by INT      NULL,
    details    VARCHAR(255) NULL,
    PRIMARY KEY (log_id),
    CONSTRAINT fk_log_booking FOREIGN KEY (booking_id) REFERENCES Booking (booking_id),
    CONSTRAINT fk_log_user    FOREIGN KEY (changed_by) REFERENCES `User` (user_id)
);

-- Changes of a user's role, status or password, and of a setting. Each row is about
-- one user or one setting, never both. For a password, the values are only words.
-- changed_by is NULL when the change was not made through the app.
CREATE TABLE Admin_Log (
    log_id      BIGINT      NOT NULL AUTO_INCREMENT,
    changed_at  DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    changed_by  INT         NULL,
    user_id     INT         NULL,              -- the user who was changed
    setting_key VARCHAR(50) NULL,              -- the setting that was changed
    old_value   VARCHAR(50) NOT NULL,
    new_value   VARCHAR(50) NOT NULL,
    PRIMARY KEY (log_id),
    CONSTRAINT fk_admin_log_changed_by FOREIGN KEY (changed_by)  REFERENCES `User` (user_id),
    CONSTRAINT fk_admin_log_user       FOREIGN KEY (user_id)     REFERENCES `User` (user_id),
    CONSTRAINT fk_admin_log_setting    FOREIGN KEY (setting_key) REFERENCES System_Setting (setting_key),
    CONSTRAINT chk_admin_log_subject CHECK ((user_id IS NULL) <> (setting_key IS NULL))
);

-- ---------- Default settings -----------------------------------------

INSERT INTO System_Setting (setting_key, setting_value, description) VALUES
    ('max_duration_minutes',  '120',   'Longest booking, in minutes'),
    ('max_advance_days',      '7',     'How many days ahead a room can be booked'),
    ('min_group_size',        '2',     'Fewest people in a booking, including the creator'),
    ('max_bookings_per_day',  '2',     'Bookings a user may create for one day'),
    ('max_bookings_per_week', '4',     'Bookings a user may create for one week (Mon-Sun)'),
    ('open_time',             '08:00', 'Opens, Monday to Friday'),
    ('close_time',            '21:00', 'Closes, Monday to Friday'),
    ('weekend_open_time',     '09:00', 'Opens, Saturday and Sunday'),
    ('weekend_close_time',    '17:00', 'Closes, Saturday and Sunday'),
    ('checkin_open_minutes',  '10',    'Check-in opens this many minutes before the start'),
    ('noshow_grace_minutes',  '10',    'No check-in this many minutes after the start is a no-show'),
    ('late_cancel_minutes',   '30',    'Cancelling later than this before the start earns a penalty'),
    ('ban_threshold',         '3',     'Penalties within the window that trigger a ban'),
    ('ban_window_days',       '30',    'Length of the penalty window in days'),
    ('ban_days',              '7',     'Length of a ban in days');
