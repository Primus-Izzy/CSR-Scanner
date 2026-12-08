// Test double for a small React widget mounted client-side (createRoot) into an
// empty element of an otherwise server-rendered page.
(function () {
  var key = Math.random().toString(36).slice(2, 13);
  var root = document.getElementById("newsletter-widget");
  root["__reactContainer$" + key] = { tag: 3 };
  var form = document.createElement("form");
  form["__reactFiber$" + key] = {};
  form.innerHTML = "<label>Get our monthly newsletter <input type=email></label> <button>Subscribe</button>";
  root.append(form);
})();
