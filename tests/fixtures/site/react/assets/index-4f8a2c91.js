// Test double for a Vite + React 18 production bundle (createRoot). It leaves the
// same traces as react-dom: a __reactContainer$<key> property on the root
// container and __reactFiber$<key> / __reactProps$<key> properties on nodes.
const key = Math.random().toString(36).slice(2, 13);
const container = document.getElementById("root");
container["__reactContainer$" + key] = { tag: 3 };
container["_reactListening" + key] = true;

function h(tag, props, ...children) {
  const el = document.createElement(tag);
  el["__reactFiber$" + key] = { type: tag };
  el["__reactProps$" + key] = props || {};
  for (const [name, value] of Object.entries(props || {})) {
    if (name === "className") el.className = value; else el.setAttribute(name, value);
  }
  for (const child of children.flat()) {
    el.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return el;
}

const products = [
  ["Trail Runner 2", "Lightweight running shoes with a grippy sole for muddy forest paths.", "£89"],
  ["Summit Pack 30", "A thirty litre backpack with a rain cover, hip belt and hydration sleeve.", "£74"],
  ["Ridge Shell Jacket", "Waterproof, breathable and packs into its own pocket for long days.", "£129"],
  ["Basecamp Tent", "Two person tent that pitches in five minutes and survives strong wind.", "£199"],
  ["Night Owl Headlamp", "Three hundred lumens, red light mode and a battery that lasts all weekend.", "£35"],
  ["Canyon Bottle", "Insulated steel bottle that keeps water cold for twenty four hours.", "£22"],
];

function App() {
  return h("div", { className: "app" },
    h("header", null,
      h("nav", null,
        h("a", { href: "/react/" }, "Shop"),
        h("a", { href: "/react/new" }, "New arrivals"),
        h("a", { href: "/react/sale" }, "Sale"),
        h("a", { href: "/react/help" }, "Help"))),
    h("main", null,
      h("h1", null, "Gear for every trail"),
      h("p", null, "Acme Outdoor Store has supplied hikers, climbers and campers since 2004. Every product " +
        "is tested by our staff on real trails before it reaches the shop."),
      h("h2", null, "Popular this week"),
      h("ul", { className: "products" },
        products.map(([name, text, price]) =>
          h("li", null, h("h3", null, name), h("p", null, text), h("span", null, price))))),
    h("footer", null, h("p", null, "Free delivery on orders over fifty pounds. Returns within sixty days.")));
}

// Bundles evaluate after the shell has been parsed; render shortly after.
setTimeout(() => container.append(App()), 30);
