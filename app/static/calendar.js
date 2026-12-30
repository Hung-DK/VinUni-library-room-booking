// The week calendar on the booking page. The server draws the days of one room.
// This script shows the chosen time in them, and fills in the form after a click.
// startField, endField, longest, wantedLength, toMinutes(), lastEnd() and limitEnd() are in app.js.
const calendar = document.querySelector("#calendar");
const roomField = document.querySelector("#room_id");
const dateField = document.querySelector("#date");
const note = document.querySelector("#calendar-note");
const chosenRoom = document.querySelector("#chosen-room");
const choice = document.querySelector("#choice");

// The coloured parts of a day, for example all booked times
function blocksOf(day, kinds) {
  return [...day.querySelectorAll(kinds)].map((block) => ({
    start: Number(block.dataset.start),
    end: Number(block.dataset.end),
    text: block.textContent,
  }));
}

function say(text, isProblem) {
  note.textContent = text;
  note.classList.toggle("problem", isProblem);
}

function openingHours() {
  const week = calendar.querySelector(".week");
  return [Number(week.dataset.opens), Number(week.dataset.closes)];
}

// whenFree is what to say if nothing is in the way
function showChoice(whenFree = "This time is free") {
  const from = toMinutes(startField.value);
  const to = toMinutes(endField.value);
  if (from >= to) say("The end must be after the start.", true);
  else say(roomField.value ? "" : "Choose a room to see when it is free.", false);
  for (const day of calendar.querySelectorAll(".week-bar")) {
    const chosen = day.querySelector(".chosen");
    if (day.dataset.date !== dateField.value || from >= to) {
      chosen.setAttribute("height", 0);
      continue;
    }
    const [opens, closes] = openingHours();
    chosen.setAttribute("y", `${100 * (from - opens) / (closes - opens)}%`);
    chosen.setAttribute("height", `${100 * (to - from) / (closes - opens)}%`);

    // What is in the way? For "later" only the start counts, see week_plan() in rooms.py.
    const isDuring = (block) => block.start < to && block.end > from;
    const problems = [
      ...blocksOf(day, ".limit, .past, .busy").filter(isDuring),
      ...blocksOf(day, ".later").filter((block) => block.start < from),
    ].map((block) => block.text);
    if (from < opens || to > closes) problems.push("The library is closed at this time");
    if (to - from > longest) problems.push(`A booking can take at most ${longest} minutes`);
    chosen.classList.toggle("conflict", problems.length > 0);
    // Two rooms at the same time are allowed, so the user's own booking in another room is only a hint
    const hints = blocksOf(day, ".mine:not(.busy)").filter(isDuring)
      .map((block) => `${block.text}, is at the same time`);
    const texts = problems.length > 0 ? problems : [whenFree, ...hints];
    say(`${day.dataset.name}, ${startField.value} to ${endField.value}. ${texts.join(". ")}.`, problems.length > 0);
  }
  // The same in the summary next to the button, below the name of the room
  chosenRoom.textContent = roomField.selectedOptions[0].dataset.name ?? "";
  choice.textContent = note.textContent;
  choice.classList.toggle("problem", note.classList.contains("problem"));
}

calendar.addEventListener("click", (event) => {
  const day = event.target.closest(".week-bar");
  if (!day) return;
  const [opens, closes] = openingHours();
  const box = day.getBoundingClientRect();
  const clicked = opens + (closes - opens) * (event.clientY - box.top) / box.height;

  const taken = blocksOf(day, ".limit, .past, .busy, .mine");
  const blocked = [...taken, ...blocksOf(day, ".later")]
    .find((block) => block.start <= clicked && block.end > clicked);
  if (blocked) {
    say(`${blocked.text}. Please tap a free time.`, true);
    return;
  }
  // The free time around the click, from the end of one booking to the start of the next
  let freeFrom = opens;
  let freeTo = closes;
  for (const block of taken) {
    if (block.end <= clicked) freeFrom = Math.max(freeFrom, block.end);
    if (block.start > clicked) freeTo = Math.min(freeTo, block.start);
  }

  // Start at the last half hour before the click, and keep the length if it fits
  const times = [...startField.options].map((option) => option.value);
  const start = times.find((time) => toMinutes(time) >= Math.max(freeFrom, clicked - clicked % 30));
  const end = lastEnd(Math.min(freeTo, toMinutes(start) + wantedLength));
  const length = toMinutes(end) - toMinutes(start);
  if (length <= 0) {
    say("There is not enough free time here.", true);
    return;
  }

  dateField.value = day.dataset.date;
  startField.value = start;
  endField.value = end;
  limitEnd();
  // The next click tries the wanted length again
  showChoice(length < wantedLength ? `Only ${length} minutes are free from here` : undefined);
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
