// Fetches the content from an API (the server answers slowly) and renders it.
fetch("/api/departures")
  .then(function (response) { return response.json(); })
  .then(function (data) {
    var html = "<h1>" + data.title + "</h1><p>" + data.intro + "</p><ul>";
    data.departures.forEach(function (d) {
      html += "<li><strong>" + d.time + "</strong> " + d.destination + " from platform " + d.platform + "</li>";
    });
    document.getElementById("app").innerHTML = html + "</ul><p>" + data.note + "</p>";
  });
