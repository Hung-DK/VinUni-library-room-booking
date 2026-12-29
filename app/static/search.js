// The search page. As on the big booking websites, an amenity or another order works at
// once. Like home.js, this loads the page in the background and takes only one part from it.
const searchForm = document.getElementById("search");

async function showResults() {
  const address = "?" + new URLSearchParams(new FormData(searchForm));
  const reply = await fetch(address);
  const page = new DOMParser().parseFromString(await reply.text(), "text/html");
  const results = page.getElementById("results");
  if (!results) {      // the login page, or an error: let the browser show it
    searchForm.requestSubmit();
    return;
  }
  document.getElementById("results").replaceWith(results);
  // A screen reader reads this aloud
  document.getElementById("number-found").textContent = results.querySelector("h2")?.textContent ?? "";
  history.replaceState(null, "", address);     // so that Back and Reload show the same search
}

for (const field of searchForm.querySelectorAll("[name=amenity], [name=sort]")) {
  field.addEventListener("change", () => showResults().catch(() => searchForm.requestSubmit()));
}
