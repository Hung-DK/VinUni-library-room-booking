// The charts on the reports page. They read their numbers from the table per
// day on the same page, so a chart and its table can never disagree.
const colours = getComputedStyle(document.documentElement);
const colour = (name) => colours.getPropertyValue(name).trim();

const dayRows = [...document.querySelectorAll("#days tbody tr")];
const dayNames = dayRows.map((row) => row.cells[0].textContent);
const column = (number) => dayRows.map((row) => parseFloat(row.cells[number].textContent));

Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.font.size = 13;
Chart.defaults.color = colour("--muted");
Chart.defaults.animation = false;
Chart.defaults.maintainAspectRatio = false;       // the height comes from style.css
// Pointing anywhere above a day shows all numbers of that day
Chart.defaults.interaction = { mode: "index", intersect: false };

const dayAxis = { grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 16 } };

new Chart("bookings-chart", {
  type: "bar",
  data: {
    labels: dayNames,
    datasets: [
      { label: "Used", data: column(2), backgroundColor: colour("--chart") },
      { label: "Cancelled", data: column(3), backgroundColor: colour("--edge") },
      { label: "No-shows", data: column(4), backgroundColor: colour("--red") },
    ],
  },
  options: {
    maxBarThickness: 24,
    elements: { bar: { borderColor: "#fff", borderWidth: { top: 1 } } },      // a thin line between the parts of a bar
    scales: {
      x: { ...dayAxis, stacked: true },
      y: { stacked: true, ticks: { precision: 0, maxTicksLimit: 6 }, grid: { color: colour("--grid") }, border: { display: false } },
    },
    plugins: { legend: { align: "start", labels: { boxWidth: 12, boxHeight: 12 } } },
  },
});

new Chart("time-chart", {
  type: "line",
  data: {
    labels: dayNames,
    datasets: [{
      label: "Room time used",
      data: column(5),
      borderColor: colour("--chart"),
      borderWidth: 2,
      backgroundColor: colour("--chart") + "1a",    // 1a: 10% visible
      fill: true,
      pointBackgroundColor: colour("--chart"),
      pointRadius: dayRows.length > 14 ? 0 : 4,     // dots only if there is space for them
    }],
  },
  options: {
    scales: {
      x: dayAxis,
      y: {
        min: 0,
        suggestedMax: 10,       // the axis ends a bit above the busiest day, but not below 10%
        ticks: { maxTicksLimit: 6, callback: (value) => `${value}%` },
        grid: { color: colour("--grid") },
        border: { display: false },
      },
    },
    plugins: {
      legend: { display: false },
      tooltip: { callbacks: { label: (item) => `Room time used: ${item.parsed.y}%` } },
    },
  },
});
