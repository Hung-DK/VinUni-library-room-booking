// Choose a time by dragging over a bar, in steps of 15 minutes.
//
// A bar is one room on one day, from opening to closing time. The server draws it, and writes into
// every part that is not free from when to when it goes: data-start and data-end, in minutes since
// midnight. This only helps to choose a time: MySQL checks it when the user books.
// longest and wantedLength are in app.js.

const STEP = 15;

const limit = (value, low, high) => Math.max(low, Math.min(value, high));
const nearest = (minute, step = STEP) => step * Math.round(minute / step);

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
  return opens + (closes - opens) * (event.clientX - box.left) / box.width;
}

// The parts of a bar of some kinds, for example all booked times
function blocksOf(bar, kinds) {
  return [...bar.querySelectorAll(kinds)].map((block) => ({
    start: Number(block.dataset.start),
    end: Number(block.dataset.end),
  }));
}

// The free time around this minute: from when to when, and the last possible start.
// null if it is not free, or not for 15 minutes.
function freeTime(bar, minute) {
  const [opens, closes] = openingHours(bar);
  const taken = blocksOf(bar, ".past, .busy");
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

// Lets the user choose a time in the bars of this area. show(bar, start, end) has to draw it.
// Parts of the drawing can have data-holds="start", "end" or "all": they change the chosen time.
function chooseByDragging(area, barName, show) {
  let chosen = null;      // the start and end of the last time
  let drag = null;        // only while the mouse button is down

  const choose = (bar, start, end) => {
    chosen = { start, end };
    show(bar, start, end);
  };

  area.addEventListener("pointerdown", (event) => {
    const bar = event.target.closest(barName);
    if (!bar || event.button !== 0 || event.target.closest("a")) return;
    const { holds: held } = event.target.dataset;
    const pressed = minuteAt(bar, event);
    const free = freeTime(bar, held ? chosen.start : pressed);
    if (!free) return;

    // A new time begins at the nearest quarter of an hour. A finger is less exact: half an hour.
    const mark = limit(nearest(pressed, event.pointerType === "touch" ? 30 : STEP), free.from, free.lastStart);
    const { start, end } = held ? chosen : { start: mark, end: mark };
    drag = { bar, held, pressed, start, end, free, isClick: !held, x: event.clientX, y: event.clientY };
    bar.setPointerCapture(event.pointerId);      // follow the mouse, also outside of the bar
  });

  area.addEventListener("pointermove", (event) => {
    if (!drag) return;
    // A hand is never quite still: the first few pixels are still a click
    if (drag.isClick && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
    const [start, end] = draggedTime(drag, minuteAt(drag.bar, event));
    if (start === end || start > drag.free.lastStart) return;      // keep the last time that was possible
    drag.isClick = false;
    choose(drag.bar, start, end);
  });

  area.addEventListener("pointerup", () => {
    if (drag?.isClick) {      // one hour. It begins earlier, or is shorter, if the next booking is in the way.
      const { bar, start, free } = drag;
      const length = Math.min(wantedLength, longest);
      const from = limit(free.to - length, free.from, start);
      choose(bar, from, Math.min(from + length, free.to));
    }
    drag = null;
  });

  // The finger scrolls the page instead
  area.addEventListener("pointercancel", () => { drag = null; });
}
