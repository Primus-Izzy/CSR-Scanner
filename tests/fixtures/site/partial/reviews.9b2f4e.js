// Renders the customer reviews in the browser (the server only sends an empty
// section), like many shops that load reviews from a third-party widget.
document.addEventListener("DOMContentLoaded", function () {
  var reviews = [
    ["Hannah, Leeds", "Beautiful kettle and the thermometer is accurate. It has improved my morning coffee a lot."],
    ["Marco, Bristol", "Heavy and well made. The pour is slow and controlled, exactly what I wanted for filter coffee."],
    ["Aisha, Glasgow", "Arrived quickly and well packed. The handle gets a little warm after several boils."],
  ];
  var section = document.getElementById("reviews");
  var html = "<h2>Customer reviews</h2>";
  reviews.forEach(function (r) { html += "<blockquote><p>" + r[1] + "</p><cite>" + r[0] + "</cite></blockquote>"; });
  section.innerHTML = html;
});
