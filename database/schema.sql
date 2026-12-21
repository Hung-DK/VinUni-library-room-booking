-- =====================================================================
-- DRAFT SCHEMA - core tables only
--
-- Written by Le Huy Dung so the seed generator (generate_seed.py) and
-- reset_db.sh can be built and tested before the real schema exists.
-- Hung: this is your file. Please check it, replace or extend it, and
-- tell Dung about any renamed table, column or status value, so that
-- generate_seed.py can be updated to match.
--
-- Based on the "Planned Core Entities" table in the main README.
-- Not included yet: Booking_Member, CheckIn, Penalty, Ban, Booking_Rule,
-- System_Setting, Booking_Log. Indexes beyond PK/FK/UNIQUE belong in
-- views.sql (per the README).
-- =====================================================================

CREATE TABLE `User` (
    user_id       INT          NOT NULL AUTO_INCREMENT,
    full_name     VARCHAR(100) NOT NULL,
    email         VARCHAR(255) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role          ENUM('Student', 'Staff', 'Librarian') NOT NULL,
    status        ENUM('Active', 'Inactive') NOT NULL DEFAULT 'Active',
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_user_email (email)
);

CREATE TABLE Room (
    room_id      INT         NOT NULL AUTO_INCREMENT,
    room_name    VARCHAR(50) NOT NULL,
    floor        TINYINT     NOT NULL,
    capacity     TINYINT     NOT NULL,
    room_type    ENUM('Individual', 'Group') NOT NULL,
    checkin_code VARCHAR(10) NOT NULL,
    status       ENUM('Active', 'Inactive') NOT NULL DEFAULT 'Active',
    PRIMARY KEY (room_id),
    UNIQUE KEY uq_room_name (room_name),
    UNIQUE KEY uq_room_checkin_code (checkin_code),
    CONSTRAINT chk_room_capacity CHECK (capacity > 0)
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
    CONSTRAINT fk_ra_room    FOREIGN KEY (room_id)    REFERENCES Room (room_id),
    CONSTRAINT fk_ra_amenity FOREIGN KEY (amenity_id) REFERENCES Amenity (amenity_id)
);

CREATE TABLE Booking (
    booking_id INT          NOT NULL AUTO_INCREMENT,
    user_id    INT          NOT NULL,
    room_id    INT          NOT NULL,
    start_time DATETIME     NOT NULL,
    end_time   DATETIME     NOT NULL,
    purpose    VARCHAR(255) NOT NULL,
    status     ENUM('Confirmed', 'CheckedIn', 'Completed', 'Cancelled', 'NoShow') NOT NULL DEFAULT 'Confirmed',
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (booking_id),
    CONSTRAINT fk_booking_user FOREIGN KEY (user_id) REFERENCES `User` (user_id),
    CONSTRAINT fk_booking_room FOREIGN KEY (room_id) REFERENCES Room (room_id),
    CONSTRAINT chk_booking_times CHECK (end_time > start_time)
);
