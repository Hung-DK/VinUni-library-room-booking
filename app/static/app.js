document.addEventListener("submit", (event) => {
  const form = event.target;
  // Ask first if the form has a question, for example before deleting a room.
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) {
    event.preventDefault();
    return;
  }
  // Stop a double click from sending the same form twice.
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

// When "From" changes, "To" moves along, so that a booking keeps its length.
const startField = document.querySelector("#start");
const endField = document.querySelector("#end");
let steps = 0;      // between "From" and "To", in the list of times

function rememberLength() {
  steps = endField.selectedIndex - startField.selectedIndex;
}

if (startField) {
  window.addEventListener("pageshow", rememberLength);
  endField.addEventListener("change", rememberLength);
  startField.addEventListener("change", () => {
    if (steps > 0) {
      endField.selectedIndex = Math.min(startField.selectedIndex + steps, endField.options.length - 1);
    }
  });
}
