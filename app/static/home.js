// The home page and the calendar.

// In a row of days or times that scrolls sideways, show the chosen one in the middle
for (const row of document.querySelectorAll(".days")) {
  const chosen = row.querySelector("[aria-current]");
  row.scrollLeft = chosen.offsetLeft - row.offsetLeft - (row.clientWidth - chosen.offsetWidth) / 2;
}

// Keep the next booking and the room list up to date. Every minute, load this page
// again in the background and take only these two parts from the answer.
const MINUTE = 60 * 1000;
let lastRefresh = Date.now();

async function refreshParts() {
  if (document.hidden) {      // nobody looks
    return;
  }
  const reply = await fetch(location.href);
  const page = new DOMParser().parseFromString(await reply.text(), "text/html");
  // An error page has no list, and neither has the login page after a logout
  if (!page.getElementById("room-list")) {
    return;
  }
  if (page.getElementById("day").textContent !== document.getElementById("day").textContent) {
    location.reload();      // a new day: the dates above the list are old too
    return;
  }
  for (const id of ["next-booking", "room-list"]) {
    const part = document.getElementById(id);      // the calendar has no next booking
    // A new part would take the keyboard focus away from a link in the old one, or a time
    // that the user has chosen by dragging
    if (part && !part.contains(document.activeElement) && !part.querySelector("#chosen-time:not([hidden])")) {
      part.replaceWith(page.getElementById(id));
    }
  }
  lastRefresh = Date.now();
}

// Without a connection nothing happens: the next minute tries again
const refresh = () => refreshParts().catch(() => {});

setInterval(refresh, MINUTE);
document.addEventListener("visibilitychange", () => {
  if (Date.now() - lastRefresh > MINUTE) {
    refresh();
  }
});
