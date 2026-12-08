// Test double for the Next.js client: hydrates the server markup in #__next.
// Hydration attaches React's internal properties to the existing nodes and
// does not change the text.
(function () {
  var data = JSON.parse(document.getElementById("__NEXT_DATA__").textContent);
  var key = Math.random().toString(36).slice(2, 13);
  var root = document.getElementById("__next");
  root["__reactContainer$" + key] = { tag: 3, hydrate: true };
  root.querySelectorAll("*").forEach(function (el) { el["__reactFiber$" + key] = {}; });
  window.next = { version: "14.2.3", router: { route: data.page } };
})();
