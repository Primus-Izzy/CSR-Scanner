// Test double for a Nuxt 3 entry chunk: Vue's createSSRApp().mount() hydrates
// #__nuxt (sets window.__VUE__ and __vue_app__) without changing the text.
window.__VUE__ = true;
const root = document.getElementById("__nuxt");
root.__vue_app__ = { version: "3.4.21", _container: root };
