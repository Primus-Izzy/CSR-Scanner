// An app bundle that crashes before it renders anything.
const config = undefined;
document.getElementById("root").textContent = config.title;
