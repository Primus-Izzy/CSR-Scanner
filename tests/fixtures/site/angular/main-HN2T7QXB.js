// Test double for an Angular 17 production bundle. Angular marks the root
// component host with ng-version and adds _nghost/_ngcontent attributes for
// emulated view encapsulation.
const host = document.querySelector("app-root");
const id = "ng-c1937451245";
host.setAttribute("ng-version", "17.3.4");
host.setAttribute("_nghost-" + id, "");

function h(tag, ...children) {
  const el = document.createElement(tag);
  el.setAttribute("_ngcontent-" + id, "");
  for (const child of children.flat()) {
    el.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return el;
}

const vehicles = [
  ["Van 12", "Delivering parcels in the city centre, next stop in eight minutes."],
  ["Truck 4", "On the motorway to Bristol with a full load of building materials."],
  ["Van 7", "Parked at the depot for its annual service and tyre change."],
  ["Truck 9", "Waiting at the port for customs clearance of two containers."],
  ["Van 3", "Collecting returns from shops in the northern suburbs this afternoon."],
];

host.append(
  h("header", h("h1", "Fleet Tracker"), h("p", "Live status of every vehicle in the regional fleet.")),
  h("main",
    h("h2", "Vehicles on the road"),
    h("ul", vehicles.map(([name, status]) => h("li", h("h3", name), h("p", status)))),
    h("p", "Positions refresh every thirty seconds. Drivers report delays through the mobile app.")),
  h("footer", h("p", "Dispatch office open around the clock, telephone extension 240.")));
