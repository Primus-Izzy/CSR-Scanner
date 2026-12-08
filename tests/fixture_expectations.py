"""Expected scanner results for every page of the fixture site."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

CSR = "Client-Side Rendered"
SSR = "Server-Side Rendered"
HYBRID = "Hybrid"
NA = "Not Accessible"


@dataclass(frozen=True)
class Expected:
    path: str
    rendering_type: str
    frameworks: Tuple[str, ...] = ()
    description: str = ""
    #: Path the result's final_url must end with (after redirects).
    final_path: Optional[str] = None
    error_category: Optional[str] = None
    http_status: Optional[int] = None
    #: Text that must appear in the reasons column.
    reason: Optional[str] = None

    @property
    def id(self) -> str:
        return self.path.strip("/").replace("/", "-").replace("?", "-") or "root"


DETECTION_FIXTURES = [
    Expected("/ssr/", SSR, description="plain server-rendered page"),
    Expected("/ssr-mentions/", SSR, description="SSR article that names frameworks in its text"),
    Expected("/ssr-utf8/", SSR, description="UTF-8 page served without a charset header"),
    Expected("/ssr-jquery/", SSR, ("jQuery",), description="SSR page using jQuery"),
    Expected(
        "/ssr-react-widget/",
        SSR,
        ("React",),
        description="SSR page with a small React widget mounted on the client",
        reason="no hydration of server markup",
    ),
    Expected("/empty/", SSR, description="empty page without scripts", reason="very little text"),
    Expected("/react/", CSR, ("React",), "React SPA shell", reason="#root has no content"),
    Expected("/vue/", CSR, ("Vue",), "Vue SPA shell", reason="#app has no content"),
    Expected("/angular/", CSR, ("Angular",), "Angular SPA shell", reason="app-root has no content"),
    Expected("/svelte/", CSR, ("Svelte",), "Svelte SPA shell", reason="#app has no content"),
    Expected("/noscript/", CSR, (), "empty body with a noscript message", reason="<noscript> says"),
    Expected("/csr-loading/", CSR, (), "shell that renders data from a slow API"),
    Expected("/spa-error/", CSR, (), "app shell whose bundle crashes", reason="JavaScript error"),
    Expected("/next/", HYBRID, ("Next.js", "React"), "Next.js page with __NEXT_DATA__", reason="__NEXT_DATA__"),
    Expected("/nuxt/", HYBRID, ("Nuxt", "Vue"), "Nuxt page with __NUXT__", reason="__NUXT__"),
    Expected("/gatsby/", HYBRID, ("Gatsby", "React"), "Gatsby static page", reason="#___gatsby"),
    Expected("/astro/", HYBRID, ("Astro", "React"), "Astro page with an island", reason="Astro islands"),
    Expected("/partial/", HYBRID, (), "SSR page whose reviews render on the client", reason="partially client-rendered"),
    Expected(
        "/js-redirect/",
        SSR,
        (),
        "JavaScript-only redirect to the SSR page",
        final_path="/ssr/",
        reason="client-side redirect (JavaScript)",
    ),
    Expected(
        "/meta-refresh/",
        SSR,
        (),
        "meta refresh redirect to the SSR page",
        final_path="/ssr/",
        reason="client-side redirect (meta refresh)",
    ),
    Expected("/redirect", SSR, (), "HTTP 301 redirect to the SSR page", final_path="/ssr/"),
    Expected("/cookie-wall/", SSR, (), "SSR article behind a JavaScript cookie wall", reason="cookie wall"),
    Expected(
        "/consent-wall-server/",
        SSR,
        (),
        "server-side cookie consent page",
        reason="cookie consent screen",
    ),
    Expected("/slow-subresource/", SSR, (), "SSR page with a script that never finishes loading"),
    Expected("/status/403", NA, (), "HTTP 403", error_category="HTTPError", http_status=403),
    Expected("/status/404", NA, (), "HTTP 404", error_category="HTTPError", http_status=404),
    Expected("/status/500", NA, (), "HTTP 500", error_category="HTTPError", http_status=500),
    Expected("/slow?s=10", NA, (), "server slower than the timeout", error_category="TimeoutError"),
]

#: Served by the HTTPS fixture server with a self-signed certificate.
TLS_FIXTURE = Expected(
    "/ssr/", NA, (), "self-signed TLS certificate", error_category="SSLError", reason="certificate"
)
