// Test double for Astro's <astro-island> runtime: defines the custom element,
// loads the renderer and component and hydrates the server-rendered island.
class AstroIsland extends HTMLElement {
  async connectedCallback() {
    const [renderer, component] = await Promise.all([
      import(this.getAttribute("renderer-url")),
      import(this.getAttribute("component-url")),
    ]);
    renderer.default(this)(component.default, JSON.parse(this.getAttribute("props") || "{}"));
    this.removeAttribute("ssr");
  }
}
customElements.define("astro-island", AstroIsland);
