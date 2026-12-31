document.addEventListener("submit", (event) => {
  const form = event.target;
  // Ask first if the form has a question, for example before deleting a room.
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) {
    event.preventDefault();
    return;
  }
  // Stop a double click from sending the same form twice. Not for a search: it changes
  // nothing, and if its address stays the same, no new page would switch the button on again.
  if (form.method === "get") return;
  for (const button of form.querySelectorAll("button")) {
    button.disabled = true;
  }
});

// Switch the buttons on again when Back brings the page back from memory.
window.addEventListener("pageshow", () => {
  for (const button of document.querySelectorAll("button")) {
    button.disabled = false;
  }
});

// The Print button on the QR code page.
document.querySelector("[data-print]")?.addEventListener("click", () => window.print());

// "Copy details" on the page after booking, to paste them into a chat. The newer way,
// navigator.clipboard, only works on https and localhost, so not on a phone in our network.
const copyButton = document.querySelector("#copy");
if (copyButton) {
  copyButton.hidden = false;
  copyButton.addEventListener("click", () => {
    getSelection().selectAllChildren(document.querySelector("#details"));
    copyButton.textContent = document.execCommand("copy") ? "Copied" : "Press Ctrl+C";
  });
}

// "Show password" on the pages to log in and to register
const showPassword = document.querySelector("#show-password input");
if (showPassword) {
  const fields = document.querySelectorAll("[type=password]");
  const show = (yes) => {
    showPassword.checked = yes;
    for (const field of fields) field.type = yes ? "text" : "password";
  };
  showPassword.parentElement.hidden = false;
  showPassword.addEventListener("change", () => show(showPassword.checked));
  // Hide it before sending, or the browser could remember it like any other text
  showPassword.form.addEventListener("submit", () => show(false));
}

// "From" and "To" dates of the librarians. If "From" is after "To", "To" moves along, but only
// when the cursor leaves the field: while somebody types a date, it is another one for a moment.
const firstDay = document.querySelector("#from");
const lastDay = document.querySelector("#to");
firstDay?.addEventListener("blur", () => {
  if (lastDay.value && lastDay.value < firstDay.value) lastDay.value = firstDay.value;
});

// "From" and "To" times on the search form and the booking form
const startField = document.querySelector("#start");
const endField = document.querySelector("#end");
const longest = Number(document.querySelector("[data-longest]")?.dataset.longest);      // the longest booking, in minutes
let wantedLength = 60;

const toMinutes = (time) => 60 * Number(time.slice(0, 2)) + Number(time.slice(3));    // "08:30" becomes 510

// The last time in the "To" list that is not after this minute of the day
function lastEnd(minute) {
  const times = [...endField.options].map((option) => option.value);
  return times.findLast((time) => toMinutes(time) <= minute);
}

// The "To" list offers only times after "From", up to the longest booking that is allowed
function limitEnd() {
  for (const option of endField.options) {
    const length = toMinutes(option.value) - toMinutes(startField.value);
    const fits = length > 0 && length <= longest;
    option.hidden = option.disabled = !fits && !option.selected;    // iPhones ignore hidden
  }
}

function rememberLength() {
  const length = toMinutes(endField.value) - toMinutes(startField.value);
  if (length > 0) wantedLength = Math.min(length, longest);
  limitEnd();
}

if (startField) {
  window.addEventListener("pageshow", rememberLength);
  endField.addEventListener("change", rememberLength);
  // When "From" changes, "To" moves along, so that a booking keeps its length
  startField.addEventListener("change", () => {
    endField.value = lastEnd(toMinutes(startField.value) + wantedLength);
    limitEnd();
  });
}
