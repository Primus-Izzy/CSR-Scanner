"""Headless rendering with Playwright and Chromium.

One browser process is shared by all worker threads. Playwright's asyncio API
runs in a dedicated background thread; :meth:`BrowserService.render` is a
blocking call that any thread may use. Every render gets a fresh browser
context (no cookies, cache or storage carried between pages).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .models import BrowserConfig, TimeoutConfig
from .politeness import build_user_agent

logger = logging.getLogger(__name__)

#: Polling interval and quiet period used to decide that rendering settled.
SETTLE_POLL = 0.1
SETTLE_QUIET = 0.5
#: Launch a fresh browser after this many pages to keep memory bounded.
RECYCLE_AFTER = 500

#: Resource types whose loading keeps a page "busy" while it settles.
_TRACKED_TYPES = frozenset({"document", "script", "xhr", "fetch", "stylesheet"})

_SIGNATURE_JS = """() => [
  location.href,
  document.readyState,
  document.body ? document.body.innerText.length : -1,
  document.getElementsByTagName('*').length
]"""

# Collects visible text, cookie consent overlays and framework runtime traces.
_SNAPSHOT_JS = r"""() => {
  const out = {url: location.href, docUrl: document.URL, text: '', consent: [], probes: {}, roots: {}};
  try {
    const nav = performance.getEntriesByType('navigation')[0];
    if (nav && nav.name) out.docUrl = nav.name;
  } catch (e) {}
  out.text = document.body ? document.body.innerText : '';

  // Cookie consent overlays: fixed/sticky or dialog elements about cookies.
  const consentSelectors = [
    '[id*="cookie" i]', '[class*="cookie" i]', '[id*="consent" i]', '[class*="consent" i]',
    '[id*="gdpr" i]', '[class*="gdpr" i]', '[aria-label*="cookie" i]', '[aria-label*="consent" i]',
    '[role="dialog"]', '[role="alertdialog"]', '[aria-modal="true"]',
    '#onetrust-banner-sdk', '#onetrust-consent-sdk', '#CybotCookiebotDialog', '#didomi-host',
    '#qc-cmp2-container', '.fc-consent-root', '#truste-consent-track', '.cc-window',
    '.cky-consent-container'
  ].join(',');
  const keywords = /cookie|consent|gdpr|ccpa/i;
  const vw = window.innerWidth || 1, vh = window.innerHeight || 1;
  const isFixed = (el) => {
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      const pos = getComputedStyle(n).position;
      if (pos === 'fixed' || pos === 'sticky') return true;
    }
    return false;
  };
  const picked = [];
  try {
    for (const el of document.querySelectorAll(consentSelectors)) {
      if (picked.some((p) => p.contains(el))) continue;
      const style = getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 1 || rect.height < 1) continue;
      const text = (el.innerText || '').trim();
      if (!text || text.length > 3000 || !keywords.test(text)) continue;
      const role = el.getAttribute('role');
      const dialog = role === 'dialog' || role === 'alertdialog' || el.getAttribute('aria-modal') === 'true';
      if (!dialog && !isFixed(el)) continue;
      for (let i = picked.length - 1; i >= 0; i--) if (el.contains(picked[i])) picked.splice(i, 1);
      picked.push(el);
    }
  } catch (e) {}
  for (const el of picked) {
    const r = el.getBoundingClientRect();
    const w = Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0));
    const h = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0));
    out.consent.push({text: el.innerText, fixed: isFixed(el), area: (w * h) / (vw * vh)});
  }

  // Framework runtime traces.
  const P = out.probes, R = out.roots;
  const add = (name, evidence) => { if (!P[name]) P[name] = evidence; };
  const describe = (el) => el.id ? '#' + el.id : el.tagName.toLowerCase();
  const addRoot = (name, el) => {
    const list = R[name] || (R[name] = []);
    const sel = el.id ? '#' + el.id : el.tagName.toLowerCase();
    if (list.length < 5 && !list.includes(sel)) list.push(sel);
  };
  const all = document.querySelectorAll('*');
  const limit = Math.min(all.length, 5000);
  for (let i = 0; i < limit; i++) {
    const el = all[i];
    let keys;
    try { keys = Object.keys(el); } catch (e) { continue; }
    for (const k of keys) {
      if (k.startsWith('__reactContainer$') || k === '_reactRootContainer') {
        add('React', 'React root container on ' + describe(el)); addRoot('React', el);
      } else if (k.startsWith('__reactFiber$') || k.startsWith('__reactInternalInstance$')) {
        add('React', 'React fiber data on DOM nodes');
      } else if (k === '__vue_app__') {
        add('Vue', 'Vue 3 app mounted on ' + describe(el)); addRoot('Vue', el);
      } else if (k === '__vue__') {
        add('Vue', 'Vue 2 instance on ' + describe(el));
        if (!R['Vue']) addRoot('Vue', el);
      }
    }
  }
  const tryAdd = (fn) => { try { fn(); } catch (e) {} };
  tryAdd(() => { if (window.__NEXT_DATA__) add('Next.js', 'window.__NEXT_DATA__'); });
  tryAdd(() => { if (window.next && window.next.version) add('Next.js', 'window.next.version ' + window.next.version); });
  tryAdd(() => { if (self.__next_f) add('Next.js', 'self.__next_f (App Router)'); });
  tryAdd(() => { if (window.__NUXT__) add('Nuxt', 'window.__NUXT__'); else if (window.$nuxt) add('Nuxt', 'window.$nuxt'); });
  tryAdd(() => { if (window.___loader || window.___emitter || window.___webpackCompilationHash !== undefined) add('Gatsby', 'Gatsby runtime globals'); });
  tryAdd(() => { if (window.customElements && customElements.get('astro-island')) add('Astro', 'astro-island custom element is defined'); });
  tryAdd(() => { if (window.__svelte && window.__svelte.v) add('Svelte', 'window.__svelte (major version ' + Array.from(window.__svelte.v).join(', ') + ')'); });
  tryAdd(() => { if (Object.keys(window).some((k) => k.startsWith('__sveltekit_'))) add('SvelteKit', 'window.__sveltekit_* data'); });
  tryAdd(() => { const ng = document.querySelector('[ng-version]'); if (ng) { add('Angular', 'ng-version="' + ng.getAttribute('ng-version') + '" on ' + describe(ng)); addRoot('Angular', ng); } });
  tryAdd(() => { if (window.angular && window.angular.version) add('AngularJS', 'window.angular ' + window.angular.version.full); });
  tryAdd(() => { if (window.__remixContext) add('Remix', 'window.__remixContext'); else if (window.__reactRouterContext) add('Remix', 'window.__reactRouterContext'); });
  tryAdd(() => { if (window.Ember && window.Ember.VERSION) add('Ember', 'window.Ember ' + window.Ember.VERSION); });
  tryAdd(() => { if (window.jQuery && window.jQuery.fn && window.jQuery.fn.jquery) add('jQuery', 'window.jQuery ' + window.jQuery.fn.jquery); });
  tryAdd(() => { if (window.Vue && window.Vue.version) add('Vue', 'window.Vue ' + window.Vue.version); });
  tryAdd(() => { if (window.__VUE__) add('Vue', 'window.__VUE__'); });
  tryAdd(() => { if (window.React && window.React.version) add('React', 'window.React ' + window.React.version); });
  return out;
}"""


class BrowserNotAvailableError(RuntimeError):
    """Chromium could not be started."""


@dataclass
class RenderedPage:
    """A page after JavaScript has run."""

    #: ``location.href`` at the end (includes History API changes).
    url: str
    #: URL of the document that is loaded at the end (after redirects).
    document_url: str
    status_code: Optional[int]
    html: str
    #: ``document.body.innerText``: the visible text.
    text: str
    consent: List[Dict[str, Any]] = field(default_factory=list)
    probes: Dict[str, str] = field(default_factory=dict)
    roots: Dict[str, List[str]] = field(default_factory=dict)
    js_errors: List[str] = field(default_factory=list)
    #: False if the page was still changing when ``javascript_wait`` ran out.
    settled: bool = True
    elapsed: float = 0.0


class _NetworkTracker:
    """Count in-flight requests that can still change the page."""

    def __init__(self, page: Any) -> None:
        self.inflight: set = set()
        page.on("request", self._started)
        page.on("requestfinished", self._done)
        page.on("requestfailed", self._done)

    def _started(self, request: Any) -> None:
        if request.resource_type in _TRACKED_TYPES:
            self.inflight.add(request)

    def _done(self, request: Any) -> None:
        self.inflight.discard(request)


def _is_navigation_error(exc: BaseException) -> bool:
    message = str(exc)
    return (
        "Execution context was destroyed" in message
        or "navigation" in message.lower()
        or "Cannot find context" in message
    )


class BrowserService:
    """Run a shared headless Chromium in a background thread."""

    def __init__(
        self,
        config: Optional[BrowserConfig] = None,
        timeouts: Optional[TimeoutConfig] = None,
        max_concurrency: int = 5,
        recycle_after: int = RECYCLE_AFTER,
    ) -> None:
        self.config = config or BrowserConfig()
        self.timeouts = timeouts or TimeoutConfig()
        self.max_concurrency = max(1, max_concurrency)
        self.recycle_after = recycle_after
        self.user_agent: str = build_user_agent()
        self.browser_version: str = ""
        self.pages_rendered = 0
        self.browsers_launched = 0

        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()
        self._startup_error: Optional[BaseException] = None
        self._start_lock = threading.Lock()
        self._closed = False

        # The following are only touched from the event loop thread.
        self._playwright: Any = None
        self._browser: Any = None
        self._uses = 0
        self._active: Dict[Any, int] = {}
        self._retired: List[Any] = []
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._launch_lock: Optional[asyncio.Lock] = None

    # -- lifecycle -----------------------------------------------------------

    @property
    def started(self) -> bool:
        return self._ready.is_set() and self._startup_error is None and not self._closed

    def start(self) -> "BrowserService":
        with self._start_lock:
            if self._closed:
                raise RuntimeError("BrowserService is closed")
            if self._thread is not None:
                return self
            self._thread = threading.Thread(target=self._run, name="csr-scanner-browser", daemon=True)
            self._thread.start()
        self._ready.wait()
        if self._startup_error is not None:
            raise self._startup_error
        return self

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._astart())
        except BaseException as exc:  # report startup failures to start()
            self._startup_error = exc
            self._ready.set()
            try:
                loop.run_until_complete(self._astop_playwright())
            finally:
                loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self._aclose())
            except Exception:  # pragma: no cover - best effort cleanup
                logger.debug("Error while closing the browser", exc_info=True)
            loop.close()

    async def _astart(self) -> None:
        from playwright.async_api import async_playwright

        self._semaphore = asyncio.Semaphore(self.max_concurrency)
        self._launch_lock = asyncio.Lock()
        self._playwright = await async_playwright().start()
        self._browser = await self._launch()
        page = await self._browser.new_page()
        try:
            self.user_agent = build_user_agent(await page.evaluate("navigator.userAgent"))
        finally:
            await page.close()

    async def _launch(self) -> Any:
        options: Dict[str, Any] = {
            "headless": self.config.headless,
            # Docker's default /dev/shm is too small for Chromium.
            "args": ["--disable-dev-shm-usage"],
        }
        if self.config.channel:
            options["channel"] = self.config.channel
        if self.config.executable_path:
            options["executable_path"] = self.config.executable_path
        try:
            browser = await self._playwright.chromium.launch(**options)
        except Exception as exc:
            raise BrowserNotAvailableError(
                "Could not start Chromium. Install the browser with "
                "'python -m playwright install chromium', or use an installed "
                "browser with --browser-channel chrome or --browser-path PATH. "
                f"Details: {str(exc).splitlines()[0]}"
            ) from exc
        self.browsers_launched += 1
        self.browser_version = browser.version
        self._uses = 0
        logger.debug("Launched Chromium %s", browser.version)
        return browser

    async def _astop_playwright(self) -> None:
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:  # pragma: no cover
                pass
            self._playwright = None

    async def _aclose(self) -> None:
        for browser in [self._browser, *self._retired]:
            if browser is None:
                continue
            try:
                await browser.close()
            except Exception:
                pass
        self._browser = None
        self._retired.clear()
        await self._astop_playwright()

    def close(self) -> None:
        """Close the browser and stop the background thread."""
        with self._start_lock:
            if self._closed:
                return
            self._closed = True
        loop, thread = self._loop, self._thread
        if loop is not None and thread is not None and thread.is_alive():
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=30)

    def __enter__(self) -> "BrowserService":
        return self.start()

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- rendering -----------------------------------------------------------

    def render(self, url: str) -> RenderedPage:
        """Load ``url`` in a fresh browser context and wait for it to settle."""
        if not self.started:
            self.start()
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(self._render(url), self._loop)
        # Safety net on top of Playwright's own timeouts.
        limit = self.timeouts.browser_load + self.timeouts.javascript_wait + 30
        try:
            return future.result(timeout=limit)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(f"rendering {url} took longer than {limit:g}s") from None

    async def _acquire_browser(self) -> Any:
        assert self._launch_lock is not None
        async with self._launch_lock:
            if self._browser is None or not self._browser.is_connected():
                logger.warning("Browser is gone; launching a new one")
                self._browser = await self._launch()
            elif self._uses >= self.recycle_after:
                old = self._browser
                self._browser = await self._launch()
                self._retired.append(old)
            self._uses += 1
            browser = self._browser
            self._active[browser] = self._active.get(browser, 0) + 1
            return browser

    async def _release_browser(self, browser: Any) -> None:
        count = self._active.get(browser, 1) - 1
        if count > 0:
            self._active[browser] = count
            return
        self._active.pop(browser, None)
        if browser in self._retired:
            self._retired.remove(browser)
            try:
                await browser.close()
            except Exception:
                pass

    async def _render(self, url: str) -> RenderedPage:
        assert self._semaphore is not None
        async with self._semaphore:
            started = time.monotonic()
            browser = await self._acquire_browser()
            context = None
            try:
                context = await browser.new_context(
                    user_agent=self.user_agent,
                    ignore_https_errors=self.config.ignore_https_errors,
                    viewport={
                        "width": self.config.window_width,
                        "height": self.config.window_height,
                    },
                    locale="en-US",
                    service_workers="block",
                    accept_downloads=False,
                )
                blocked = set()
                if self.config.disable_images:
                    blocked.update({"image", "media", "font"})
                if self.config.disable_css:
                    blocked.add("stylesheet")
                if blocked:

                    async def block(route: Any) -> None:
                        if route.request.resource_type in blocked:
                            await route.abort()
                        else:
                            await route.continue_()

                    await context.route("**/*", block)

                page = await context.new_page()
                tracker = _NetworkTracker(page)
                js_errors: List[str] = []
                page.on("pageerror", lambda error: js_errors.append(str(error)))

                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self.timeouts.browser_load * 1000,
                )
                settled = await self._settle(page, tracker, self.timeouts.javascript_wait)
                snapshot = await self._evaluate_stable(page, _SNAPSHOT_JS)
                html = await page.content()
                self.pages_rendered += 1
                return RenderedPage(
                    url=snapshot["url"],
                    document_url=snapshot.get("docUrl") or snapshot["url"],
                    status_code=response.status if response is not None else None,
                    html=html,
                    text=snapshot.get("text") or "",
                    consent=snapshot.get("consent") or [],
                    probes=snapshot.get("probes") or {},
                    roots=snapshot.get("roots") or {},
                    js_errors=js_errors,
                    settled=settled,
                    elapsed=time.monotonic() - started,
                )
            finally:
                if context is not None:
                    try:
                        await context.close()
                    except Exception:
                        pass
                await self._release_browser(browser)

    async def _evaluate_stable(self, page: Any, script: str, attempts: int = 5) -> Any:
        """Evaluate a script, waiting out navigations that destroy the context."""
        from playwright.async_api import Error as PlaywrightError

        for attempt in range(attempts):
            try:
                return await page.evaluate(script)
            except PlaywrightError as exc:
                if attempt == attempts - 1 or not _is_navigation_error(exc):
                    raise
                try:
                    await page.wait_for_load_state(
                        "domcontentloaded", timeout=self.timeouts.browser_load * 1000
                    )
                except PlaywrightError:
                    pass
        raise AssertionError("unreachable")  # pragma: no cover

    async def _settle(self, page: Any, tracker: _NetworkTracker, max_wait: float) -> bool:
        """Wait until the DOM stops changing and no scripts or API calls are
        pending, or until ``max_wait`` seconds have passed."""
        from playwright.async_api import Error as PlaywrightError

        if max_wait <= 0:
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_wait
        last = None
        stable_since: Optional[float] = None
        while loop.time() < deadline:
            try:
                signature = await page.evaluate(_SIGNATURE_JS)
            except PlaywrightError as exc:
                if not _is_navigation_error(exc):
                    raise
                remaining = max(0.1, deadline - loop.time())
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=remaining * 1000)
                except PlaywrightError:
                    pass
                last, stable_since = None, None
                continue
            now = loop.time()
            if signature == last and not tracker.inflight and signature[1] != "loading":
                if stable_since is None:
                    stable_since = now
                elif now - stable_since >= SETTLE_QUIET:
                    return True
            else:
                last, stable_since = signature, None
            await asyncio.sleep(SETTLE_POLL)
        return False
