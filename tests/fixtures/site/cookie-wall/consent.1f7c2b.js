// A consent management script that covers the page with a cookie wall.
document.addEventListener("DOMContentLoaded", function () {
  var wall = document.createElement("div");
  wall.id = "cookie-consent";
  wall.setAttribute("role", "dialog");
  wall.setAttribute("aria-modal", "true");
  wall.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center;z-index:9999";
  wall.innerHTML = '<div style="background:#fff;padding:24px;max-width:480px">' +
    "<h2>We value your privacy</h2>" +
    "<p>We use cookies to personalise content and ads, to provide social media features and to analyse our " +
    "traffic. We also share information about your use of our site with our social media, advertising and " +
    "analytics partners who may combine it with other information.</p>" +
    "<button>Accept all</button> <button>Reject all</button> <a href=\"/cookie-wall/settings\">Cookie settings</a></div>";
  document.body.appendChild(wall);
});
