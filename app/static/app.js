// Stop a double click from sending the same form twice.
document.addEventListener("submit", (event) => {
  for (const button of event.target.querySelectorAll("button")) {
    button.disabled = true;
  }
});

// Switch the buttons on again when Back brings the page back from memory.
window.addEventListener("pageshow", () => {
  for (const button of document.querySelectorAll("button")) {
    button.disabled = false;
  }
});
