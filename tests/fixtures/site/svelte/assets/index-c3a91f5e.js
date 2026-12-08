// Test double for a Vite + Svelte 5 production bundle. Svelte discloses its major
// version on window.__svelte.v and compiles scoped styles to svelte-<hash> classes.
((window.__svelte ??= {}).v ??= new Set()).add("5");
const cls = "svelte-1n46o8q";
const target = document.getElementById("app");

function h(tag, ...children) {
  const el = document.createElement(tag);
  el.className = cls;
  for (const child of children.flat()) {
    el.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return el;
}

const forecasts = [
  ["Saturday", "Sunny spells in the morning, light showers after three, wind from the west."],
  ["Sunday", "Dry and bright with a cool breeze on the ridges, perfect for long walks."],
  ["Monday", "Low cloud on the summits and drizzle in the valleys until midday."],
  ["Tuesday", "Heavy rain overnight, paths near the river may be flooded in places."],
];

target.append(
  h("main",
    h("h1", "Trail Weather"),
    h("p", "Mountain forecasts for walkers, updated four times a day by our volunteer observers."),
    h("ul", forecasts.map(([day, text]) => h("li", h("h2", day), h("p", text)))),
    h("p", "Always check the forecast again before you set off and tell someone your route.")));
