// The week calendar on the booking page. The server draws the days of one room.
// This script shows the chosen time in them, and fills in the form after a click.
// startField, endField and rememberLength() are in app.js.
const calendar = document.querySelector("#calendar");
const roomField = document.querySelector("#room_id");
const dateField = document.querySelector("#date");
const note = document.querySelector("#calendar-note");

const toMinutes = (time) => 60 * Number(time.slice(0, 2)) + Number(time.slice(3));    // "08:30" becomes 510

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

function showChoice() {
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
    const problems = [
      ...blocksOf(day, ".limit, .past, .busy, .mine").filter((block) => block.start < to && block.end > from),
      ...blocksOf(day, ".later").filter((block) => block.start < from),
    ].map((block) => block.text);
    chosen.classList.toggle("conflict", problems.length > 0);
    say(`${day.dataset.name}, ${startField.value} to ${endField.value}. `
      + `${problems.join(". ") || "This time is free"}.`, problems.length > 0);
  }
}

calendar.addEventListener("click", (event) => {
  const day = event.target.closest(".week-bar");
  if (!day) return;
  const [opens, closes] = openingHours();
  const box = day.getBoundingClientRect();
  const clicked = opens + (closes - opens) * (event.clientY - box.top) / box.height;

  // The free time around the click, from the end of one booking to the start of the next
  const taken = blocksOf(day, ".limit, .past, .busy");
  const blocked = [...taken, ...blocksOf(day, ".later")]
    .find((block) => block.start <= clicked && block.end > clicked);
  if (blocked) {
    say(`${blocked.text}. Please tap a free time.`, true);
    return;
  }
  const freeFrom = Math.max(opens, ...taken.map((block) => block.end).filter((end) => end <= clicked));
  const freeTo = Math.min(closes, ...taken.map((block) => block.start).filter((start) => start > clicked));

  // Start at the last half hour before the click, and keep the length if it fits
  const times = [...startField.options].map((option) => option.value);
  const length = toMinutes(endField.value) - toMinutes(startField.value);
  const start = times.find((time) => toMinutes(time) >= Math.max(freeFrom, clicked - clicked % 30));
  const latest = Math.min(freeTo, toMinutes(start) + (length > 0 ? length : 60));
  const end = times.findLast((time) => toMinutes(time) <= latest);
  if (toMinutes(start) >= toMinutes(end)) {
    say("There is not enough free time here.", true);
    return;
  }

  dateField.value = day.dataset.date;
  startField.value = start;
  endField.value = end;
  rememberLength();
  showChoice();
});

for (const field of [dateField, startField, endField]) {
  field.addEventListener("change", showChoice);
}
window.addEventListener("pageshow", showChoice);

roomField.addEventListener("change", async () => {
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
    showChoice();
  }
});
