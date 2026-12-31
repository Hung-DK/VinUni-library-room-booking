// The map of the bookings: show the time, number and name of the booking under the mouse.
// A click needs no script, because every booking is a link.
const tip = document.getElementById("booking-tip");

function showTip(event) {
  const booking = event.target.closest("[data-tip]");
  tip.hidden = !booking;
  if (!booking) return;
  tip.textContent = booking.dataset.tip;
  // Above the booking, or below it if there is no space. Never outside of the window.
  const box = booking.getBoundingClientRect();
  const left = box.left + box.width / 2 - tip.offsetWidth / 2;
  const above = box.top - tip.offsetHeight - 6;
  tip.style.left = `${Math.max(8, Math.min(left, document.documentElement.clientWidth - tip.offsetWidth - 8))}px`;
  tip.style.top = `${above < 8 ? box.bottom + 6 : above}px`;
}

const hideTip = () => { tip.hidden = true; };

document.addEventListener("mouseover", showTip);
document.addEventListener("focusin", showTip);      // the Tab key
document.addEventListener("scroll", hideTip, { passive: true });
document.addEventListener("keydown", (event) => { if (event.key === "Escape") hideTip(); });
