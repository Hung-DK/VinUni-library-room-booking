// The booking form: count the other people, and buttons that add the people
// you booked with before. roomField is in calendar.js.
const membersBox = document.getElementById("members");
const peopleCount = document.getElementById("people-count");
const peopleButtons = document.querySelectorAll("#people-tools button");

// The addresses in the box. As on the server, there can be spaces, commas, semicolons
// or line breaks between them, and capital letters make no difference.
function readMembers() {
  return membersBox.value.toLowerCase().split(/[\s,;]+/).filter((text) => text);
}

function showPeople() {
  const people = readMembers();
  // A button is on if its address is in the box, also when it was typed by hand
  for (const button of peopleButtons) {
    button.setAttribute("aria-pressed", people.includes(button.dataset.email.toLowerCase()));
  }

  // A Set, because someone who is in the box twice is still one person.
  // Without an @ it is not an address yet: the user is still typing.
  const number = new Set(people.filter((text) => text.includes("@"))).size;
  let text = number === 1 ? "1 person with you" : `${number} people with you`;
  const searched = Number(peopleCount.dataset.searched);
  if (number + 1 < searched) text += `. You searched for ${searched} people`;
  const capacity = Number(roomField.selectedOptions[0].dataset.capacity);
  const tooMany = number + 1 > capacity;
  if (tooMany) text += `. This room is only for ${capacity} people, including you.`;
  peopleCount.classList.toggle("problem", tooMany);
  if (peopleCount.textContent !== text) {     // a screen reader reads every change aloud
    peopleCount.textContent = text;
  }
}

for (const button of peopleButtons) {
  button.addEventListener("click", () => {
    const email = button.dataset.email.toLowerCase();
    const people = readMembers();
    const others = people.filter((text) => text !== email);
    if (others.length === people.length) {    // it was not in the box yet
      others.push(email);
    }
    membersBox.value = others.map((text) => text + "\n").join("");
    membersBox.scrollTop = membersBox.scrollHeight;     // show the line that was added
    showPeople();
  });
}

membersBox.addEventListener("input", showPeople);
roomField.addEventListener("change", showPeople);
window.addEventListener("pageshow", showPeople);    // Back can bring earlier text back into the box
showPeople();
document.getElementById("people-tools").hidden = false;
