// The week calendar on the booking page. The server draws the days of one room.
// This script shows the chosen time in them, and fills in the form after a drag or a tap.
// The From and To fields, longest, wantedLength, toMinutes(), limitEnd() and rememberLength() are
// in app.js. How dragging works is in drag.js.
const calendar = document.querySelector("#calendar");
const roomField = document.querySelector("#room_id");
const dateField = document.querySelector("#date");
const note = document.querySelector("#calendar-note");
const chosenRoom = document.querySelector("#chosen-room");
const choice = document.querySelector("#choice");
const when = document.querySelector("#when");      // the room, the calendar and the time. It can be closed.

function say(text, isProblem) {
  note.textContent = text;
  note.classList.toggle("problem", isProblem);
}

// whenFree is what to say if nothing is in the way
function showChoice(whenFree = "This time is free") {
  const from = toMinutes(startField.value);
  const to = toMinutes(endField.value);
  if (from >= to) say("The end must be after the start.", true);
  else say(roomField.value ? "" : "Choose a room to see when it is free.", false);
  for (const day of calendar.querySelectorAll(".week-bar")) {
    const chosen = day.querySelector(".chosen");
    const label = day.nextElementSibling;      // the chosen time, just above the block
    label.hidden = day.dataset.date !== dateField.value || !(from < to);
    if (day.dataset.date !== dateField.value || from >= to) {
      chosen.setAttribute("height", 0);
      continue;
    }
    const [opens, closes] = openingHours(day);
    chosen.setAttribute("y", `${100 * (from - opens) / (closes - opens)}%`);
    chosen.setAttribute("height", `${100 * (to - from) / (closes - opens)}%`);
    label.textContent = `${startField.value} to ${endField.value}`;
    // At the top of the day there is only space below the block
    const top = 100 * (from - opens) / (closes - opens);
    label.classList.toggle("below", top < 7);
    label.style.top = `${limit(top < 7 ? 100 * (to - opens) / (closes - opens) : top, 0, 100)}%`;

    // What is in the way? For "later" only the start counts, see week_plan() in rooms.py.
    const isDuring = (block) => block.start < to && block.end > from;
    const problems = [
      ...blocksOf(day, ".limit, .closed, .past, .busy").filter(isDuring),
      ...blocksOf(day, ".later").filter((block) => block.start < from),
    ].map((block) => block.text);
    if (from < opens || to > closes) problems.push("The library is closed at this time");
    if (to - from > longest) problems.push(`A booking can take at most ${longest} minutes`);
    chosen.classList.toggle("conflict", problems.length > 0);
    // Two rooms at the same time are allowed, so the user's own booking in another room is only a hint
    const hints = blocksOf(day, ".mine:not(.busy)").filter(isDuring)
      .map((block) => `${block.text}, is at the same time`);
    // A Set, because a time can begin before the library opens and also end after it closes
    const texts = problems.length > 0 ? [...new Set(problems)] : [whenFree, ...hints];
    say(`${day.dataset.name}, ${startField.value} to ${endField.value}. ${texts.join(". ")}.`, problems.length > 0);
  }
  // The same in the summary next to the button, below the name of the room
  chosenRoom.textContent = roomField.selectedOptions[0].dataset.name ?? "";
  choice.textContent = note.textContent;
  choice.classList.toggle("problem", note.classList.contains("problem"));
  document.querySelector("#when-text").textContent = `${chosenRoom.textContent}, ${note.textContent}`;
  if (note.classList.contains("problem")) when.open = true;
}

// The browser cannot show what is wrong with a field while it is hidden
when.addEventListener("invalid", () => { when.open = true; }, true);

chooseByDragging(calendar, ".week-bar", (day, start, end, isTap) => {
  dateField.value = day.dataset.date;
  startField.value = toTime(start);
  endField.value = toTime(end);
  // The next tap takes the length of this drag. After a tap in a short gap, it tries the wanted length again.
  if (isTap) limitEnd();
  else rememberLength();
  const length = end - start;
  showChoice(length < wantedLength ? `Only ${length} minutes are free here` : undefined);
}, (day, minute) => {
  const blocked = blocksOf(day, "[data-start]").find((block) => block.start <= minute && block.end > minute);
  say(`${blocked?.text ?? "There is not enough free time here"}. Please choose a free time.`, true);
});

for (const field of [dateField, startField, endField]) {
  field.addEventListener("change", () => showChoice());
}

// The room whose calendar is on the page. At first it is the one the server chose.
let shownRoom = roomField.querySelector("[selected]")?.value ?? "";

async function loadCalendar() {
  const room = roomField.value;
  let html = "";
  try {
    const answer = await fetch(`${calendar.dataset.url}?room=${room}&leave_out=${calendar.dataset.booking}`);
    // A redirect means that the login has ended: then this is the login page
    if (answer.ok && !answer.redirected) html = await answer.text();
  } catch {
    // No connection: show no calendar instead of the one of the old room
  }
  if (room === roomField.value) {
    calendar.innerHTML = html;
    shownRoom = room;
    showChoice();
    if (room && !html) say("The calendar of this room could not be loaded. Please reload the page.", true);
  }
}

roomField.addEventListener("change", loadCalendar);
// After a refused booking: the rooms that are free at this time
const freeRooms = document.querySelectorAll("#free-rooms button");
for (const button of freeRooms) {
  button.addEventListener("click", () => {
    for (const other of freeRooms) other.removeAttribute("aria-current");
    button.setAttribute("aria-current", "true");
    document.querySelector(".alert-danger")?.remove();      // it was about the room before
    roomField.value = button.dataset.room;
    roomField.dispatchEvent(new Event("change"));
  });
}
// After Back, the browser puts the last chosen room back into the list
window.addEventListener("pageshow", () => (roomField.value === shownRoom ? showChoice() : loadCalendar()));
