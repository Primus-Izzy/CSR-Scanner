// Test double for a Vite + Vue 3 production bundle. It leaves the same traces
// as Vue 3: window.__VUE__, __vue_app__ and data-v-app on the mount element and
// data-v-<hash> scoped style attributes on component elements.
window.__VUE__ = true;
const scope = "data-v-7ba5bd90";
const mount = document.getElementById("app");

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  el.setAttribute(scope, "");
  for (const [name, value] of Object.entries(attrs || {})) el.setAttribute(name, value);
  for (const child of children.flat()) {
    el.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return el;
}

const recipes = [
  ["Lemon risotto", "Arborio rice cooked slowly with stock, lemon zest, butter and parmesan."],
  ["Chickpea curry", "A mild curry with spinach, tomatoes, coconut milk and fresh coriander."],
  ["Roast vegetables", "Carrots, parsnips and red onions roasted with rosemary and olive oil."],
  ["Apple crumble", "Bramley apples under a crunchy oat topping, served with warm custard."],
  ["Miso soup", "Dashi, white miso, tofu and spring onions, ready in ten minutes."],
];

mount.innerHTML = "";
mount.append(
  h("header", null, h("h1", null, "Recipe Box"),
    h("p", null, "Simple home cooking for busy weekdays, collected by our readers.")),
  h("main", null,
    h("h2", null, "This week's favourites"),
    h("ol", null, recipes.map(([title, text]) =>
      h("li", null, h("h3", null, title), h("p", null, text), h("a", { href: "/vue/recipe" }, "Open recipe")))),
    h("p", null, "Every recipe lists its ingredients, a shopping list and the time it takes to cook.")),
  h("footer", null, h("p", null, "Send us your own recipe and we will test it in our kitchen.")));
mount.__vue_app__ = { version: "3.4.21", _container: mount };
mount.setAttribute("data-v-app", "");
