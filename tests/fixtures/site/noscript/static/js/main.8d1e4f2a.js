// A client-side app written without a framework: the server sends an empty
// body with a <noscript> message and this script builds the whole page.
(function () {
  var columns = {
    "To do": ["Write the release notes", "Book the meeting room for the planning session", "Update the onboarding guide"],
    "In progress": ["Migrate the billing service to the new database", "Review the accessibility audit findings"],
    "Done": ["Fix the login redirect loop", "Rotate the staging certificates", "Archive last year's tickets"],
  };
  var root = document.getElementById("root");
  var html = "<header><h1>Task Board</h1><p>Plan, track and finish the work of the platform team.</p></header><main>";
  Object.keys(columns).forEach(function (name) {
    html += "<section><h2>" + name + "</h2><ul>";
    columns[name].forEach(function (task) { html += "<li><a href=\"/noscript/task\">" + task + "</a></li>"; });
    html += "</ul></section>";
  });
  html += "</main><footer><p>Drag a card to move it to another column.</p></footer>";
  root.innerHTML = html;
})();
