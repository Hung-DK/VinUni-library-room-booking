// The calendar of all rooms: drag over the free time of a room, and then press the button that hangs
// below the chosen time. drag.js works out the time. Here it is drawn.
const page = document.querySelector("main");
const choice = document.querySelector("#chosen-time");
const startsAt = document.querySelector("#starts-at");

// Put an element over a bar, from start to end
function place(element, bar, start, end) {
  const [opens, closes] = openingHours(bar);
  element.style.left = `${100 * (start - opens) / (closes - opens)}%`;
  element.style.width = `${100 * (end - start) / (closes - opens)}%`;
  // Later in the day there is only space for words on the left of it
  element.classList.toggle("late", start + end > opens + closes);
  if (element.parentElement !== bar) bar.append(element);
  element.hidden = false;
}

chooseByDragging(page, ".timeline", (bar, start, end) => {
  place(choice, bar, start, end);
  startsAt.hidden = true;
  const button = choice.querySelector("a");
  const link = new URL(bar.closest("li").querySelector(".name a").href);      // it has the room and the date
  link.searchParams.set("start", toTime(start));
  link.searchParams.set("end", toTime(end));
  button.href = link;
  button.textContent = `Book ${toTime(start)} to ${toTime(end)}`;
});

// Under the mouse: when a new time would begin
page.addEventListener("pointermove", (event) => {
  if (event.buttons) return;
  const bar = event.target.closest("#chosen-time") ? null : event.target.closest(".timeline");
  const minute = bar && minuteAt(bar, event);
  const free = bar && freeTime(bar, minute);
  startsAt.hidden = !free;
  if (free) {
    const start = limit(nearest(minute), free.from, free.lastStart);
    place(startsAt, bar, start, start);
    startsAt.querySelector("span").textContent = toTime(start);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") choice.hidden = true;
});
