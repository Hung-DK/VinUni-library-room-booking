// The home page and the calendar.

// In a row of days or times that scrolls sideways, show the chosen one in the middle
for (const row of document.querySelectorAll(".days")) {
  const chosen = row.querySelector("[aria-current]");
  row.scrollLeft = chosen.offsetLeft - row.offsetLeft - (row.clientWidth - chosen.offsetWidth) / 2;
}

// Keep the room list up to date. Every minute, load this page again in the
// background and take only the room list from the answer.
const MINUTE = 60 * 1000;
let lastRefresh = Date.now();

async function refreshRooms() {
  const list = document.getElementById("room-list");
  // Not if nobody looks. A new list would also take the keyboard focus away
  // from a link in the old one.
  if (document.hidden || list.contains(document.activeElement)) {
    return;
  }
  const reply = await fetch(location.href);
  const page = new DOMParser().parseFromString(await reply.text(), "text/html");
  const newList = page.getElementById("room-list");
  // An error page has no list, and neither has the login page after a logout
  if (!newList || list.contains(document.activeElement)) {
    return;
  }
  if (page.getElementById("day").textContent !== document.getElementById("day").textContent) {
    location.reload();      // a new day: the dates above the list are old too
    return;
  }
  list.replaceWith(newList);
  lastRefresh = Date.now();
}

// Without a connection nothing happens: the next minute tries again
const refresh = () => refreshRooms().catch(() => {});

setInterval(refresh, MINUTE);
document.addEventListener("visibilitychange", () => {
  if (Date.now() - lastRefresh > MINUTE) {
    refresh();
  }
});
