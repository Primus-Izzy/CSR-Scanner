// Test double for Gatsby's app bundle: sets the loader globals and hydrates
// #___gatsby with React (hydrateRoot) without changing the text.
(function () {
  window.___emitter = { on: function () {}, emit: function () {} };
  window.___loader = { enqueue: function () {}, loadPage: function () {} };
  var key = Math.random().toString(36).slice(2, 13);
  var root = document.getElementById("___gatsby");
  root["__reactContainer$" + key] = { tag: 3, hydrate: true };
  root.querySelectorAll("*").forEach(function (el) { el["__reactFiber$" + key] = {}; });
})();
