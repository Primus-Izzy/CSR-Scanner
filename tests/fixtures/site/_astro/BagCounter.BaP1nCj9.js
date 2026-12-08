// Test double for an island component: wires up the server-rendered buttons.
export default (element) => {
  const label = element.querySelector("span");
  let bags = 1;
  const [minus, plus] = element.querySelectorAll("button");
  minus.addEventListener("click", () => { bags = Math.max(1, bags - 1); label.textContent = bags + " bag"; });
  plus.addEventListener("click", () => { bags += 1; label.textContent = bags + " bags"; });
};
