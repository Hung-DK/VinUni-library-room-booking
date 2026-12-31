// Choose a time by dragging over a bar, in steps of 15 minutes. Both calendars use this file:
// all-rooms.js (every room on one day) and calendar.js (one room for a week, on the booking form).
//
// A bar is one room on one day, from opening to closing time. The server draws it, and writes into
// every part that is not free from when to when it goes: data-start and data-end, in minutes since
// midnight. In the week calendar all days have one scale, so the closed hours of a Saturday are such
// a part too. This only helps to choose a time: MySQL checks it when the user books.
// longest and wantedLength are in app.js.

const STEP = 15;

const limit = (value, low, high) => Math.max(low, Math.min(value, high));
const nearest = (minute) => STEP * Math.round(minute / STEP);
const isWeek = (bar) => bar.matches(".week-bar");      // the days of a week go from top to bottom

// 510 becomes "08:30"
const toTime = (minute) =>
  [Math.floor(minute / 60), minute % 60].map((number) => String(number).padStart(2, "0")).join(":");

function openingHours(bar) {
  const { opens, closes } = bar.closest("[data-opens]").dataset;
  return [Number(opens), Number(closes)];
}

// The minute of the day under the mouse
function minuteAt(bar, event) {
  const [opens, closes] = openingHours(bar);
  const box = bar.getBoundingClientRect();
  const part = isWeek(bar) ? (event.clientY - box.top) / box.height : (event.clientX - box.left) / box.width;
  return opens + part * (closes - opens);
}

// The parts of a bar of some kinds, for example all booked times
function blocksOf(bar, kinds) {
  return [...bar.querySelectorAll(kinds)].map((block) => ({
    start: Number(block.dataset.start),
    end: Number(block.dataset.end),
    text: block.textContent,
  }));
}

// The free time around this minute: from when to when, and the last possible start.
// null if it is not free, or not for 15 minutes.
function freeTime(bar, minute) {
  const [opens, closes] = openingHours(bar);
  const taken = blocksOf(bar, ".limit, .closed, .past, .busy, .mine");
  const later = blocksOf(bar, ".later");      // no booking can start here yet, but it can end here
  if ([...taken, ...later].some((block) => block.start <= minute && block.end > minute)) return null;

  const from = Math.max(opens, ...taken.map((block) => block.end).filter((end) => end <= minute));
  const to = Math.min(closes, ...taken.map((block) => block.start).filter((start) => start > minute));
  const lastStart = Math.min(to, ...later.map((block) => block.start));
  const free = {
    from: STEP * Math.ceil(from / STEP),
    to: STEP * Math.floor(to / STEP),
    lastStart: STEP * Math.floor(lastStart / STEP),
  };
  return free.to - free.from >= STEP ? free : null;
}

// From when to when, if the mouse is at this minute now
function draggedTime({ held, pressed, start, end, free }, minute) {
  if (held === "all") {
    const length = end - start;
    const moved = nearest(start + minute - pressed);
    const newStart = limit(moved, free.from, Math.min(free.to - length, free.lastStart));
    return [newStart, newStart + length];
  }
  const fixed = held === "start" ? end : start;      // this end stays where it is
  const other = limit(nearest(minute), Math.max(free.from, fixed - longest), Math.min(free.to, fixed + longest));
  return [Math.min(fixed, other), Math.max(fixed, other)];
}

// Without dragging: as long as the user wants, from the place of the tap. It begins earlier,
// or is shorter, if the next booking is in the way.
function tappedTime({ bar, pressed, free }, isMouse) {
  // The calendar of all rooms shows the time under the mouse. Every other tap is less exact: half hours.
  const wanted = isMouse && !isWeek(bar) ? nearest(pressed) : 30 * Math.floor(pressed / 30);
  const length = Math.min(wantedLength, longest);
  const start = Math.max(free.from, Math.min(wanted, free.to - length, free.lastStart));
  return [start, Math.min(start + length, free.to)];
}

// Lets the user choose a time in the bars of this area. show(bar, start, end, isTap) has to draw it.
// refuse(bar, minute) is for a place that is not free. Parts of the drawing can have
// data-holds="start", "end" or "all": they change the chosen time.
function chooseByDragging(area, barName, show, refuse = () => {}) {
  let chosen = null;      // the start and end of the last time
  let drag = null;        // only while the mouse button is down

  const choose = (bar, [start, end], isTap) => {
    chosen = { start, end };
    show(bar, start, end, isTap);
  };

  area.addEventListener("pointerdown", (event) => {
    const bar = event.target.closest(barName);
    if (!bar || event.button !== 0 || event.target.closest("a")) return;
    const { holds: held } = event.target.dataset;
    const pressed = minuteAt(bar, event);
    const free = freeTime(bar, held ? chosen.start : pressed);
    if (!free) {
      refuse(bar, pressed);
      return;
    }
    const mark = limit(nearest(pressed), free.from, free.lastStart);
    const { start, end } = held ? chosen : { start: mark, end: mark };
    drag = { bar, held, pressed, start, end, free, isTap: !held, x: event.clientX, y: event.clientY };
    bar.setPointerCapture(event.pointerId);      // follow the mouse, also outside of the bar
  });

  area.addEventListener("pointermove", (event) => {
    if (!drag || (event.pointerType === "touch" && isWeek(drag.bar))) return;      // there a finger scrolls the page
    // A hand is never quite still: the first few pixels are still a tap
    if (drag.isTap && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
    const time = draggedTime(drag, minuteAt(drag.bar, event));
    if (time[0] === time[1] || time[0] > drag.free.lastStart) return;      // keep the last time that was possible
    drag.isTap = false;
    choose(drag.bar, time, false);
  });

  area.addEventListener("pointerup", (event) => {
    if (drag?.isTap) choose(drag.bar, tappedTime(drag, event.pointerType === "mouse"), true);
    drag = null;
  });

  // The finger scrolls the page instead
  area.addEventListener("pointercancel", () => { drag = null; });
}
