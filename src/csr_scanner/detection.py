"""Decide whether a page is client-side, server-side or hybrid rendered.

The decision compares two views of the same URL:

* the HTML sent by the server, as a client without JavaScript sees it, and
* the DOM after a headless browser has run the page's JavaScript.

The main measure is *raw text coverage*: the share of the words visible in
the rendered page that already appear in the server HTML. Supporting signals
are key elements (headings, paragraphs, links), empty mount nodes that
JavaScript fills, ``<noscript>`` messages, hydration data and framework
traces. Every verdict comes with human readable reasons.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from bs4 import BeautifulSoup, Tag
from bs4.element import (
    CData,
    Comment,
    Declaration,
    Doctype,
    NavigableString,
    ProcessingInstruction,
)

from . import frameworks as fw
from .browser import RenderedPage
from .models import RenderingType

#: Pages with fewer visible words than this are judged on structure.
MIN_WORDS = 10
#: JavaScript adding fewer words than this does not change the verdict.
MIN_ADDED_WORDS = 10
#: Raw text coverage at or above this means the server sent the content.
SSR_COVERAGE = 0.9
#: Raw text coverage below this means most content needs JavaScript.
CSR_COVERAGE = 0.5
#: Minimum text a mount node must receive to count as filled by JavaScript.
MOUNT_MIN_CHARS = 80

_INVISIBLE_TAGS = frozenset(
    {"script", "style", "noscript", "template", "head", "title", "meta", "link", "iframe", "object"}
)
_SKIPPED_STRINGS = (Comment, CData, Declaration, Doctype, ProcessingInstruction)
_INLINE_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_TOKEN = re.compile(r"\w+", re.UNICODE)
_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿]")
_NOSCRIPT_JS = re.compile(r"java\s*script|\bjs\b", re.IGNORECASE)
_NOSCRIPT_ASK = re.compile(r"enabl|requir|need|turn on|without|support|activate", re.IGNORECASE)
_CONSENT_WORDS = re.compile(r"cookie|consent", re.IGNORECASE)
_CONSENT_ACTION = re.compile(r"\baccept|\bagree|\ballow|\breject", re.IGNORECASE)

KEY_ELEMENTS: Dict[str, Sequence[str]] = {
    "headings": ("h1", "h2", "h3", "h4", "h5", "h6"),
    "paragraphs": ("p",),
    "links": ("a",),
    "images": ("img",),
    "list items": ("li",),
}


def normalize_space(text: str) -> str:
    return " ".join(text.split())


def tokenize(text: str) -> List[str]:
    """Lower-case word tokens; CJK characters count as one token each."""
    tokens: List[str] = []
    for match in _TOKEN.finditer(text.lower()):
        token = match.group()
        if _CJK.search(token):
            tokens.extend(token)
        else:
            tokens.append(token)
    return tokens


def word_overlap(raw_sequence: Sequence[str], rendered: "Counter[str]") -> int:
    """How many rendered words also appear in the raw text (multiset overlap).

    The raw text is extracted with a space between all elements, while the
    browser's ``innerText`` joins adjacent inline elements (``<a>Blog</a><a>About</a>``
    becomes ``BlogAbout``). A rendered word that equals two to four adjacent
    raw words joined together therefore counts as present.
    """
    raw = Counter(raw_sequence)
    overlap = sum((rendered & raw).values())
    unmatched = rendered - raw
    if unmatched:
        joined = set()
        for size in (2, 3, 4):
            for start in range(len(raw_sequence) - size + 1):
                joined.add("".join(raw_sequence[start : start + size]))
        overlap += sum(count for token, count in unmatched.items() if token in joined)
    return overlap


def _is_hidden(element: Tag) -> bool:
    if element.name in _INVISIBLE_TAGS:
        return True
    attrs = element.attrs or {}
    if "hidden" in attrs:
        return True
    if element.name == "input" and str(attrs.get("type", "")).lower() == "hidden":
        return True
    style = attrs.get("style")
    return bool(style and _INLINE_HIDDEN.search(str(style)))


def visible_text(root: Optional[Tag]) -> str:
    """Text a reader would see without JavaScript (and without CSS files).

    Skips scripts, styles, ``<noscript>``, ``<template>``, ``hidden`` elements
    and inline ``display: none``.
    """
    if root is None:
        return ""
    parts: List[str] = []
    stack: List[object] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, NavigableString):
            if not isinstance(node, _SKIPPED_STRINGS):
                parts.append(str(node))
            continue
        if not isinstance(node, Tag) or (node is not root and _is_hidden(node)):
            continue
        stack.extend(reversed(node.contents))
    return normalize_space(" ".join(parts))


def body_of(soup: BeautifulSoup) -> Tag:
    return soup.body if isinstance(soup.body, Tag) else soup


def key_element_counts(soup: BeautifulSoup) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    body = body_of(soup)
    for label, tags in KEY_ELEMENTS.items():
        total = 0
        for element in body.find_all(list(tags)):
            if label == "links" and not element.get("href"):
                continue
            if element.find_parent(["noscript", "template"]):
                continue
            total += 1
        counts[label] = total
    return counts


def noscript_message(soup: BeautifulSoup) -> Optional[str]:
    """A ``<noscript>`` text that asks the reader to enable JavaScript."""
    for element in body_of(soup).find_all("noscript"):
        text = normalize_space(element.get_text(" "))
        if text and _NOSCRIPT_JS.search(text) and _NOSCRIPT_ASK.search(text):
            return text if len(text) <= 120 else text[:117] + "..."
    return None


def _selector(element: Tag) -> str:
    element_id = element.get("id")
    return f"#{element_id}" if element_id else element.name


def _find_same(soup: BeautifulSoup, selector: str) -> Optional[Tag]:
    if selector.startswith("#"):
        found = soup.find(id=selector[1:])
    else:
        found = soup.find(selector)
    return found if isinstance(found, Tag) else None


def find_mount_nodes(raw: BeautifulSoup, rendered: BeautifulSoup) -> List[Tuple[str, int]]:
    """Elements that are empty in the server HTML but hold text after rendering.

    Candidates are elements with an ``id`` and custom elements such as
    ``<app-root>``. Returns ``[(selector, rendered_characters)]``, largest first,
    without nested duplicates.
    """
    results: List[Tuple[str, int, Tag]] = []
    for element in body_of(raw).find_all(True):
        if not (element.get("id") or "-" in element.name):
            continue
        if _is_hidden(element) or len(visible_text(element)) >= 20:
            continue
        selector = _selector(element)
        counterpart = _find_same(rendered, selector)
        if counterpart is None:
            continue
        filled = len(visible_text(counterpart))
        if filled >= MOUNT_MIN_CHARS:
            results.append((selector, filled, element))
    results.sort(key=lambda item: -item[1])
    kept: List[Tuple[str, int, Tag]] = []
    for selector, filled, element in results:
        if any(element in other.descendants or other in element.descendants for _, _, other in kept):
            continue
        kept.append((selector, filled, element))
    return [(selector, filled) for selector, filled, _ in kept[:3]]


@dataclass
class Analysis:
    rendering_type: RenderingType
    frameworks: List[str]
    reasons: List[str]
    raw_text_length: int
    rendered_text_length: int
    raw_text_coverage: float
    raw_words: int = 0
    rendered_words: int = 0
    added_words: int = 0
    hydration: List[str] = field(default_factory=list)
    mount_nodes: List[Tuple[str, int]] = field(default_factory=list)
    framework_evidence: Dict[str, List[str]] = field(default_factory=dict)
    consent_overlay: bool = False


def _key_element_change(raw: Dict[str, int], rendered: Dict[str, int]) -> Optional[str]:
    changes = []
    for label in KEY_ELEMENTS:
        before, after = raw.get(label, 0), rendered.get(label, 0)
        if after > before and (before == 0 or after >= 2 * before) and after - before >= 2:
            changes.append(f"{label} {before}→{after}")
    if not changes:
        return None
    return "key elements without → with JavaScript: " + ", ".join(changes)


def _hydrated_roots(raw: BeautifulSoup, rendered: RenderedPage) -> List[str]:
    """Framework roots that already held server-rendered text."""
    found = []
    for name, selectors in rendered.roots.items():
        for selector in selectors:
            element = _find_same(raw, selector)
            if element is not None and len(visible_text(element)) >= 50:
                found.append(f"{name} took over server-rendered markup in {selector}")
                break
    return found


def analyze(
    raw_html: str,
    rendered: RenderedPage,
    *,
    client_redirect: Optional[str] = None,
    javascript_wait: Optional[float] = None,
) -> Analysis:
    """Compare the server HTML with the rendered page and return a verdict."""
    raw_soup = BeautifulSoup(raw_html, "html.parser")
    rendered_soup = BeautifulSoup(rendered.html, "html.parser")

    raw_text = visible_text(body_of(raw_soup))
    rendered_text = normalize_space(rendered.text)
    consent_text = " ".join(normalize_space(item.get("text", "")) for item in rendered.consent)

    raw_sequence = tokenize(raw_text)
    content_tokens = Counter(tokenize(rendered_text)) - Counter(tokenize(consent_text))
    raw_words = len(raw_sequence)
    rendered_words = sum(content_tokens.values())
    overlap = word_overlap(raw_sequence, content_tokens)
    added = rendered_words - overlap
    coverage = overlap / rendered_words if rendered_words else 1.0

    raw_keys = key_element_counts(raw_soup)
    rendered_keys = key_element_counts(rendered_soup)
    mounts = find_mount_nodes(raw_soup, rendered_soup)
    noscript = noscript_message(raw_soup)
    hydration = fw.hydration_markers(raw_soup)

    evidence = fw.combine(
        fw.static_signatures(raw_soup),
        fw.static_signatures(rendered_soup),
        rendered.probes,
    )
    names = fw.ordered(evidence)
    active_components = [name for name in names if name in fw.COMPONENT_FRAMEWORKS]
    hydrated = _hydrated_roots(raw_soup, rendered)

    reasons: List[str] = []
    if client_redirect:
        reasons.append(client_redirect)
    reasons.append(
        f"server HTML contains {overlap:,} of the {rendered_words:,} words visible after "
        f"rendering ({coverage:.0%})"
    )

    shell = bool(mounts or noscript)
    if rendered_words < MIN_WORDS and raw_words < MIN_WORDS and not shell:
        empty_mounts = [
            _selector(el)
            for el in body_of(raw_soup).find_all(True)
            if (el.get("id") in ("root", "app", "__next", "__nuxt", "svelte") or "-" in el.name)
            and not visible_text(el)
        ]
        shell = bool(empty_mounts) and bool(raw_soup.find("script", src=True))
        if shell:
            mounts = [(selector, 0) for selector in empty_mounts[:3]]

    if rendered_words < MIN_WORDS and raw_words < MIN_WORDS:
        if shell:
            verdict = RenderingType.CLIENT_SIDE_RENDERED
            reasons.append(
                "the server sends an app shell, but JavaScript rendered almost no text "
                f"({rendered_words} words)"
            )
            if rendered.js_errors:
                reasons.append(f"{len(rendered.js_errors)} JavaScript error(s) on the page")
        else:
            verdict = RenderingType.SERVER_SIDE_RENDERED
            reasons.append("the page has very little text with or without JavaScript")
    elif added < MIN_ADDED_WORDS or coverage >= SSR_COVERAGE:
        takeover = hydration or hydrated
        if takeover:
            verdict = RenderingType.HYBRID
            reasons.append("the server sends the content and a framework hydrates it: " + "; ".join(takeover))
        else:
            verdict = RenderingType.SERVER_SIDE_RENDERED
            if added > 0:
                reasons.append(f"JavaScript adds only {added:,} words")
            if active_components:
                reasons.append(
                    f"{', '.join(active_components)} runs on the page but no hydration of "
                    "server markup was found"
                )
    elif coverage >= CSR_COVERAGE:
        verdict = RenderingType.HYBRID
        reasons.append(
            f"partially client-rendered: {1 - coverage:.0%} of the visible text "
            f"({added:,} words) is added by JavaScript"
        )
        if hydration:
            reasons.append("hydration data: " + "; ".join(hydration))
    else:
        verdict = RenderingType.CLIENT_SIDE_RENDERED
        reasons.append(f"{1 - coverage:.0%} of the visible text is added by JavaScript")

    if verdict == RenderingType.CLIENT_SIDE_RENDERED or verdict == RenderingType.HYBRID:
        for selector, filled in mounts:
            if filled:
                reasons.append(
                    f"{selector} has no content in the server HTML and is filled by JavaScript "
                    f"({filled:,} characters)"
                )
            else:
                reasons.append(f"{selector} is an empty mount element in the server HTML")
        if noscript:
            reasons.append(f'<noscript> says "{noscript}"')
        change = _key_element_change(raw_keys, rendered_keys)
        if change:
            reasons.append(change)

    consent_overlay = bool(rendered.consent)
    if consent_overlay:
        consent_words = sum(Counter(tokenize(consent_text)).values())
        covering = max(float(item.get("area", 0) or 0) for item in rendered.consent)
        kind = "cookie wall covering the page" if covering >= 0.5 else "cookie consent banner"
        reasons.append(f"{kind} detected; its {consent_words:,} words are left out of the comparison")
    elif (
        rendered_words < 150
        and _CONSENT_WORDS.search(rendered_text)
        and _CONSENT_ACTION.search(rendered_text)
    ):
        reasons.append(
            "the page looks like a cookie consent screen; the site may show other "
            "content after consent"
        )

    if not rendered.settled and javascript_wait:
        reasons.append(f"the page was still loading or changing when the {javascript_wait:g}s wait ended")

    if names:
        details = []
        for name in names:
            items = evidence[name]
            details.append(f"{name} ({items[0]})")
        reasons.append("frameworks: " + ", ".join(details))

    return Analysis(
        rendering_type=verdict,
        frameworks=names,
        reasons=reasons,
        raw_text_length=len(raw_text),
        rendered_text_length=len(rendered_text),
        raw_text_coverage=coverage,
        raw_words=raw_words,
        rendered_words=rendered_words,
        added_words=added,
        hydration=hydration,
        mount_nodes=mounts,
        framework_evidence=evidence,
        consent_overlay=consent_overlay,
    )
