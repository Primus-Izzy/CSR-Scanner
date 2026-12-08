// Test double for @astrojs/react's client renderer (hydrateRoot on the island).
export default (element) => (Component, props) => {
  const key = Math.random().toString(36).slice(2, 13);
  element["__reactContainer$" + key] = { tag: 3, hydrate: true };
  element.querySelectorAll("*").forEach((el) => { el["__reactFiber$" + key] = {}; });
  Component(element, props);
};
