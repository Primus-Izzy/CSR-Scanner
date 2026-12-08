"""JavaScript framework signatures.

Static signatures are read from markup only (element ids, attributes, script
URLs, inline script payloads, generator meta tags), never from prose, so a
page that merely mentions "React" is not reported as a React site. Runtime
signatures are collected in the browser by :mod:`csr_scanner.browser`.
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List

from bs4 import BeautifulSoup, Tag

#: Output order: meta-frameworks first, then UI libraries.
FRAMEWORK_ORDER = [
    "Next.js",
    "Nuxt",
    "Gatsby",
    "Astro",
    "SvelteKit",
    "Remix",
    "React",
    "Vue",
    "Angular",
    "AngularJS",
    "Svelte",
    "Ember",
    "jQuery",
]

#: A meta-framework always runs on top of this UI library.
IMPLIED = {
    "Next.js": "React",
    "Gatsby": "React",
    "Remix": "React",
    "Nuxt": "Vue",
    "SvelteKit": "Svelte",
}

#: Frameworks that render or hydrate the DOM (jQuery does neither).
COMPONENT_FRAMEWORKS = frozenset({"React", "Vue", "Angular", "AngularJS", "Svelte", "Ember"})

_MAX_INLINE_SCRIPT = 200_000

_RE_REACT_SRC = re.compile(r"(?:^|/)react(?:-dom)?(?:\.production|\.development)?(?:\.min)?\.js", re.I)
_RE_VUE_SRC = re.compile(r"(?:^|/)vue(?:\.global|\.runtime|\.esm-browser)?(?:\.prod)?(?:\.min)?\.js", re.I)
_RE_ANGULARJS_SRC = re.compile(r"(?:^|/)angular(?:\.min)?\.js", re.I)
_RE_JQUERY_SRC = re.compile(r"(?:^|/)jquery(?:[.-]\d[\w.]*)?(?:\.slim)?(?:\.min)?\.js", re.I)
_RE_VUE_SCOPED = re.compile(r"^data-v-[0-9a-f]{6,8}$")
_RE_SVELTE_CLASS = re.compile(r"^svelte-[a-z0-9]{4,10}$")
_RE_NUXT_STATE = re.compile(r"(?:window\.)?__NUXT__\s*=")


def _scripts(soup: BeautifulSoup):
    srcs: List[str] = []
    inline: List[str] = []
    for script in soup.find_all("script"):
        src = script.get("src")
        if src:
            srcs.append(str(src))
        else:
            inline.append((script.string or script.get_text() or "")[:_MAX_INLINE_SCRIPT])
    return srcs, inline


def _generator(soup: BeautifulSoup) -> str:
    meta = soup.find("meta", attrs={"name": re.compile(r"^generator$", re.I)})
    return str(meta.get("content", "")) if isinstance(meta, Tag) else ""


def static_signatures(soup: BeautifulSoup) -> Dict[str, str]:
    """Return ``{framework: evidence}`` found in the markup of ``soup``."""
    found: Dict[str, str] = {}

    def add(name: str, evidence: str) -> None:
        found.setdefault(name, evidence)

    srcs, inline = _scripts(soup)
    generator = _generator(soup)

    # Next.js
    if soup.find("script", id="__NEXT_DATA__"):
        add("Next.js", "__NEXT_DATA__ script")
    elif any("self.__next_f" in code for code in inline):
        add("Next.js", "self.__next_f payload (App Router)")
    elif any("/_next/static/" in src for src in srcs):
        add("Next.js", "scripts under /_next/static/")
    # Nuxt
    if soup.find("script", id="__NUXT_DATA__"):
        add("Nuxt", "__NUXT_DATA__ payload")
    elif any(_RE_NUXT_STATE.search(code) for code in inline):
        add("Nuxt", "window.__NUXT__ state")
    elif soup.find(id="__nuxt") and any("/_nuxt/" in src for src in srcs):
        add("Nuxt", "#__nuxt root and /_nuxt/ scripts")
    # Gatsby
    if soup.find(id="___gatsby"):
        add("Gatsby", "#___gatsby root")
    elif generator.lower().startswith("gatsby"):
        add("Gatsby", f'generator "{generator}"')
    # Astro
    if soup.find("astro-island"):
        add("Astro", "<astro-island> elements")
    elif generator.lower().startswith("astro"):
        add("Astro", f'generator "{generator}"')
    # SvelteKit / Remix payloads
    if any("__sveltekit_" in code for code in inline):
        add("SvelteKit", "__sveltekit_* data")
    if any("__remixContext" in code or "__reactRouterContext" in code for code in inline):
        add("Remix", "__remixContext payload")

    # Attribute based signatures, one pass over all elements.
    for element in soup.find_all(True):
        attrs = element.attrs
        if not attrs:
            continue
        for name in attrs:
            if name == "ng-version":
                add("Angular", f'ng-version="{attrs[name]}"')
            elif name.startswith(("_nghost-", "_ngcontent-")):
                add("Angular", f"{name.split('-')[0]}-* attributes")
            elif name == "ng-server-context":
                add("Angular", "ng-server-context (Angular SSR)")
            elif name in ("ng-app", "data-ng-app"):
                add("AngularJS", f"{name} attribute")
            elif name == "data-v-app":
                add("Vue", "data-v-app root")
            elif name == "data-server-rendered" and str(attrs[name]) == "true":
                add("Vue", 'data-server-rendered="true" (Vue 2 SSR)')
            elif _RE_VUE_SCOPED.match(name):
                add("Vue", "data-v-* scoped style attributes")
            elif name == "data-reactroot":
                add("React", "data-reactroot attribute")
            elif name == "data-reactid":
                add("React", "data-reactid attributes")
            elif name.startswith("data-sveltekit-"):
                add("SvelteKit", f"{name} attribute")
            elif name.startswith("data-astro-cid-"):
                add("Astro", "data-astro-cid-* attributes")
            elif name == "class":
                classes = attrs[name] if isinstance(attrs[name], list) else str(attrs[name]).split()
                for cls in classes:
                    if _RE_SVELTE_CLASS.match(cls):
                        add("Svelte", "svelte-* scoped classes")
                    elif cls == "ng-scope":
                        add("AngularJS", "ng-scope classes")
                    elif cls == "ember-application":
                        add("Ember", "ember-application class")

    for src in srcs:
        path = src.split("?", 1)[0]
        if _RE_REACT_SRC.search(path):
            add("React", f"script {path.rsplit('/', 1)[-1]}")
        elif _RE_VUE_SRC.search(path):
            add("Vue", f"script {path.rsplit('/', 1)[-1]}")
        elif _RE_ANGULARJS_SRC.search(path):
            add("AngularJS", f"script {path.rsplit('/', 1)[-1]}")
        elif _RE_JQUERY_SRC.search(path):
            add("jQuery", f"script {path.rsplit('/', 1)[-1]}")
    return found


def hydration_markers(soup: BeautifulSoup) -> List[str]:
    """Server-rendered state or markup that a framework hydrates on the client.

    Only meaningful for the HTML sent by the server (no JavaScript run).
    """
    markers: List[str] = []
    _, inline = _scripts(soup)
    if soup.find("script", id="__NEXT_DATA__"):
        markers.append("Next.js page data (__NEXT_DATA__)")
    if any("self.__next_f" in code for code in inline):
        markers.append("Next.js App Router payload (self.__next_f)")
    if soup.find("script", id="__NUXT_DATA__") or any(_RE_NUXT_STATE.search(c) for c in inline):
        markers.append("Nuxt state (__NUXT__)")
    gatsby = soup.find(id="___gatsby")
    if isinstance(gatsby, Tag) and gatsby.get_text(strip=True):
        markers.append("Gatsby pre-rendered HTML (#___gatsby)")
    if soup.find("astro-island"):
        markers.append("Astro islands (<astro-island>)")
    if soup.find(attrs={"data-reactroot": True}):
        markers.append("React server markup (data-reactroot)")
    if soup.find(attrs={"data-server-rendered": "true"}):
        markers.append("Vue server markup (data-server-rendered)")
    if soup.find(attrs={"ng-server-context": True}) or soup.find(attrs={"ngh": True}):
        markers.append("Angular server rendering (ng-server-context)")
    if any("__sveltekit_" in code for code in inline):
        markers.append("SvelteKit hydration data (__sveltekit_*)")
    if any("__remixContext" in code or "__reactRouterContext" in code for code in inline):
        markers.append("Remix hydration data (__remixContext)")
    return markers


def combine(*sources: Dict[str, str]) -> Dict[str, List[str]]:
    """Merge evidence from several sources and add implied frameworks."""
    evidence: Dict[str, List[str]] = {}
    for source in sources:
        for name, item in source.items():
            items = evidence.setdefault(name, [])
            if item not in items:
                items.append(item)
    for meta, base in IMPLIED.items():
        if meta in evidence and base not in evidence:
            evidence[base] = [f"implied by {meta}"]
    return evidence


def ordered(names: Iterable[str]) -> List[str]:
    rank = {name: index for index, name in enumerate(FRAMEWORK_ORDER)}
    return sorted(set(names), key=lambda name: (rank.get(name, len(rank)), name))
