// The booking form: buttons that add the people you booked with before.
const box = document.getElementById("members");
const buttons = document.querySelectorAll("#people-tools button");

// The addresses in the box. As on the server, there can be spaces, commas or
// line breaks between them, and capital letters make no difference.
function readBox() {
  return box.value.toLowerCase().split(/[\s,]+/).filter((text) => text);
}

// A button is on if its address is in the box, also when it was typed by hand.
function update() {
  const people = readBox();
  for (const button of buttons) {
    button.setAttribute("aria-pressed", people.includes(button.dataset.email.toLowerCase()));
  }
}

for (const button of buttons) {
  button.addEventListener("click", () => {
    const email = button.dataset.email.toLowerCase();
    const people = readBox();
    const others = people.filter((text) => text !== email);
    if (others.length === people.length) {    // it was not in the box yet
      others.push(email);
    }
    box.value = others.map((text) => text + "\n").join("");
    box.scrollTop = box.scrollHeight;         // show the line that was added
    update();
  });
}

box.addEventListener("input", update);
window.addEventListener("pageshow", update);  // Back can bring earlier text back into the box
update();
document.getElementById("people-tools").hidden = false;
