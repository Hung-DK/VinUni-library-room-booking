"""Write a booking as a calendar file (.ics), for the user's own calendar app.

The format is a standard: RFC 5545.
"""

from datetime import timedelta


def escape(text):
    """These characters have a meaning in the file, so in a text they need a \\ in front."""
    for character in "\\;,":
        text = text.replace(character, "\\" + character)
    return "\\n".join(text.splitlines())


def utc(moment):
    """The file has UTC times. MySQL gives us Vietnam time, which is always 7 hours ahead."""
    return f"{moment - timedelta(hours=7):%Y%m%dT%H%M%SZ}"


def fold(line):
    """A line has at most 75 bytes. The rest goes on the next line, after a space."""
    lines = [""]
    for character in line:
        if len((lines[-1] + character).encode()) > 75:
            lines.append(" ")
        lines[-1] += character
    return "\r\n".join(lines)


def write(booking, now):
    """The file for one row of my_bookings(), with a reminder when check-in opens.

    The purpose and the people are left out: many people share their calendar.
    """
    room, opens, closes = booking["room_name"], booking["checkin_opens"], booking["checkin_closes"]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//COMP3030//VinUni Library study rooms//EN",
        "BEGIN:VEVENT",
        # Always the same for one booking. Without it, a second download is a second event.
        f"UID:booking-{booking['booking_id']}@vinuni-library-study-rooms",
        f"DTSTAMP:{utc(now)}",
        f"DTSTART:{utc(booking['start_time'])}",
        f"DTEND:{utc(booking['end_time'])}",
        "SUMMARY:" + escape(f"{room}, VinUni Library"),
        "LOCATION:" + escape(f"{room}, floor {booking['floor']}, VinUni Library"),
        "DESCRIPTION:" + escape(f"Check in between {opens:%H:%M} and {closes:%H:%M}.\n"
                                "If you change or cancel the booking, change this event too."),
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "DESCRIPTION:" + escape(f"Check-in is open for {room}"),
        f"TRIGGER:-PT{(booking['start_time'] - opens).seconds // 60}M",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "".join(fold(line) + "\r\n" for line in lines)
