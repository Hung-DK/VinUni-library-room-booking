-- =====================================================================
-- security.sql - MySQL accounts and what each one may do
-- Loaded last by reset_db.sh, which sets @admin_password, @member_password,
-- @librarian_password and @report_password from .env.
--
-- Accounts and roles belong to the whole MySQL server, not to one database.
-- This file never drops them, so it is safe to run again and for more than
-- one database. Every GRANT applies to the current database only.
-- =====================================================================

-- ---------- Accounts -------------------------------------------------

-- CREATE USER does not accept variables, so the statement is built as text.
-- QUOTE() escapes the passwords. ALTER USER then applies the passwords in
-- .env to accounts that already existed.
SET NAMES utf8mb4;   -- so a password may contain any character
SET @accounts = CONCAT(
    '''lib_admin''@''localhost'' IDENTIFIED BY ',
        QUOTE(CONVERT(@admin_password USING utf8mb4)),
    ', ''lib_member''@''localhost'' IDENTIFIED BY ',
        QUOTE(CONVERT(@member_password USING utf8mb4)),
    ', ''lib_librarian''@''localhost'' IDENTIFIED BY ',
        QUOTE(CONVERT(@librarian_password USING utf8mb4)),
    ', ''lib_report''@''localhost'' IDENTIFIED BY ',
        QUOTE(CONVERT(@report_password USING utf8mb4)));

SET @sql = CONCAT('CREATE USER IF NOT EXISTS ', @accounts);
PREPARE stmt FROM @sql;
EXECUTE stmt;

SET @sql = CONCAT('ALTER USER ', @accounts);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
SET @accounts = NULL, @sql = NULL;

-- ---------- Roles ----------------------------------------------------

-- Rights are granted to a role, and each account gets one role. A default
-- role is active as soon as the account connects.
CREATE ROLE IF NOT EXISTS role_lib_admin, role_lib_member, role_lib_librarian, role_lib_report;

GRANT role_lib_admin     TO 'lib_admin'@'localhost';
GRANT role_lib_member    TO 'lib_member'@'localhost';
GRANT role_lib_librarian TO 'lib_librarian'@'localhost';
GRANT role_lib_report    TO 'lib_report'@'localhost';

SET DEFAULT ROLE role_lib_admin     TO 'lib_admin'@'localhost';
SET DEFAULT ROLE role_lib_member    TO 'lib_member'@'localhost';
SET DEFAULT ROLE role_lib_librarian TO 'lib_librarian'@'localhost';
SET DEFAULT ROLE role_lib_report    TO 'lib_report'@'localhost';

-- ---------- lib_admin: maintenance -----------------------------------

-- Everything, on this database only. In a database-level GRANT, _ matches
-- any character, so it is escaped to match only this exact name.
SET @sql = CONCAT('GRANT ALL PRIVILEGES ON `', REPLACE(DATABASE(), '_', '\\_'),
                  '`.* TO role_lib_admin');
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
SET @sql = NULL;

-- ---------- lib_member: login, registration, students and staff ------

-- The procedures run with the rights of the account that created them, so
-- lib_member can book through them without write access to any table.
GRANT EXECUTE ON PROCEDURE sp_register_user  TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_get_login      TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_set_password   TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_search_rooms   TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_create_booking TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_modify_booking TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_cancel_booking TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_leave_booking  TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_check_in       TO role_lib_member;
GRANT EXECUTE ON PROCEDURE sp_check_out      TO role_lib_member;
GRANT EXECUTE ON FUNCTION  fn_bookings_made  TO role_lib_member;

GRANT SELECT ON Booking            TO role_lib_member;
GRANT SELECT ON Booking_Member     TO role_lib_member;
GRANT SELECT ON Amenity            TO role_lib_member;
GRANT SELECT ON Room_Amenity       TO role_lib_member;
GRANT SELECT ON System_Setting     TO role_lib_member;
GRANT SELECT ON Ban                TO role_lib_member;
GRANT SELECT ON vw_room_status_now TO role_lib_member;

-- No checkin_code: a member who can read it could check in from anywhere.
GRANT SELECT (room_id, room_name, floor, capacity, status) ON Room TO role_lib_member;
-- No password_hash or password_iv.
GRANT SELECT (user_id, full_name, email, role, status) ON `User` TO role_lib_member;

-- ---------- lib_librarian: logged-in librarians ----------------------

-- Librarians change other people's bookings, but cannot book or check in.
GRANT EXECUTE ON PROCEDURE sp_modify_booking TO role_lib_librarian;
GRANT EXECUTE ON PROCEDURE sp_cancel_booking TO role_lib_librarian;
GRANT EXECUTE ON PROCEDURE sp_lift_ban       TO role_lib_librarian;
GRANT EXECUTE ON PROCEDURE sp_set_booking_status TO role_lib_librarian;
GRANT EXECUTE ON FUNCTION  fn_next_statuses  TO role_lib_librarian;
GRANT EXECUTE ON PROCEDURE sp_set_password   TO role_lib_librarian;

GRANT SELECT ON Booking            TO role_lib_librarian;
GRANT SELECT ON Booking_Member     TO role_lib_librarian;
GRANT SELECT ON CheckIn            TO role_lib_librarian;
GRANT SELECT ON Penalty            TO role_lib_librarian;
GRANT SELECT ON Ban                TO role_lib_librarian;
GRANT SELECT ON Booking_Log        TO role_lib_librarian;
GRANT SELECT ON Admin_Log          TO role_lib_librarian;
GRANT SELECT ON vw_room_status_now TO role_lib_librarian;

-- Includes checkin_code, which is needed to print the QR codes.
GRANT SELECT, INSERT, UPDATE, DELETE ON Room         TO role_lib_librarian;
GRANT SELECT, INSERT, UPDATE, DELETE ON Amenity      TO role_lib_librarian;
GRANT SELECT, INSERT, UPDATE, DELETE ON Room_Amenity TO role_lib_librarian;

GRANT SELECT, UPDATE (setting_value) ON System_Setting TO role_lib_librarian;
GRANT SELECT (user_id, full_name, email, role, status), UPDATE (role, status)
    ON `User` TO role_lib_librarian;

-- ---------- lib_report: reports page ---------------------------------

GRANT SELECT ON vw_daily_room_usage  TO role_lib_report;
GRANT SELECT ON vw_room_open_minutes TO role_lib_report;
GRANT SELECT ON vw_hourly_usage      TO role_lib_report;
GRANT SELECT ON vw_monthly_usage     TO role_lib_report;
GRANT SELECT ON vw_yearly_usage      TO role_lib_report;
GRANT SELECT ON vw_user_penalties    TO role_lib_report;
