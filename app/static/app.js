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
