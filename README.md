# CSR Scanner

CSR Scanner tells you whether a web page is **client-side rendered (CSR)**, **server-side rendered (SSR)** or
**hybrid**, and which JavaScript frameworks it uses. It can scan one URL or a list of thousands, and every verdict
comes with the reasons behind it.

```console
$ csr-scanner http://127.0.0.1:8000/react/
http://127.0.0.1:8000/react/
  verdict:    Client-Side Rendered
  frameworks: React
  HTTP:       200
  text:       0 characters in the server HTML, 833 after rendering
  - server HTML contains 0 of the 139 words visible after rendering (0%)
  - 100% of the visible text is added by JavaScript
  - #root has no content in the server HTML and is filled by JavaScript (836 characters)
  - key elements without → with JavaScript: headings 0→8, paragraphs 0→8, links 0→4
  - frameworks: React (React root container on #root)
```

## How it decides

For every URL the scanner looks at the page twice:

1. **Without JavaScript.** It downloads the HTML the server sends, like a crawler that does not run scripts.
2. **With JavaScript.** It opens the page in headless Chromium (through [Playwright](https://playwright.dev/python/)),
   waits until the page stops changing (no pending scripts or API calls, no DOM changes for half a second, at most
   `--js-wait` seconds) and reads the visible text and the final DOM.

The main measure is **raw text coverage**: the share of the words visible in the rendered page that are already in the
server HTML.

| Verdict | When |
| --- | --- |
| **Server-Side Rendered** | At least 90% of the visible words are in the server HTML (or JavaScript adds fewer than 10 words), and no framework takes over the server markup. |
| **Hybrid** | The server HTML has the content *and* a framework hydrates it (`__NEXT_DATA__`, `__NUXT__`, Gatsby, Astro islands, `data-reactroot`, Angular SSR, SvelteKit, Remix), **or** between 50% and 90% of the words are in the server HTML and JavaScript renders the rest. |
| **Client-Side Rendered** | Less than 50% of the visible words are in the server HTML: the server sends an app shell and JavaScript builds the page. An empty shell whose script fails still counts as CSR, with the JavaScript errors listed. |
| **Not Accessible** | The page could not be analysed: HTTP error, timeout, TLS or DNS failure, not HTML, invalid URL, or disallowed by robots.txt. `error_category` says which. |

Supporting signals appear in the reasons: empty mount nodes (`#root`, `app-root`) that JavaScript fills, `<noscript>`
messages, key elements (headings, paragraphs, links) that only exist after rendering, cookie banners (their text is
left out of the comparison), client-side redirects (JavaScript and `<meta http-equiv="refresh">`; the verdict then
describes the page you land on) and pages that were still changing when the wait ended.

**Frameworks** are detected from markup and runtime traces, never from words in the page text: element ids and
attributes (`ng-version`, `data-v-app`, `data-reactroot`), script URLs, `__NEXT_DATA__`/`__NUXT__` payloads, generator
tags, and, in the rendered page, framework objects and root containers. Meta-frameworks imply their base library
(Next.js → React). An article that merely mentions React is not reported as a React site.

The rules were checked against a local fixture site (`tests/fixtures`) covering plain SSR, React/Vue/Angular/Svelte
shells, Next.js, Nuxt, Gatsby, Astro, redirects, cookie walls, `noscript` pages, HTTP errors, timeouts and an invalid
certificate: all 29 cases give the expected verdict and frameworks, and `pytest` repeats that check without internet.

## Limits

- **It sees what a first visit sees.** Content that needs a click, a scroll, a login or a consent decision is not
  part of the comparison. A cookie wall that blocks the whole page is reported as such; the content behind it is not
  analysed.
- **Bot protection is not bypassed.** The scanner sends an honest user agent (below). Sites that answer it with
  `403`, a CAPTCHA or a "checking your browser" page are reported as `HTTPError` or analysed as the challenge page.
  This is deliberate.
- **The server may answer differently** to this scanner than to a browser or to Googlebot (user-agent based
  rendering, A/B tests, geo-dependent pages).
- **Verdicts are heuristics** based on word counts. A page with very little text (fewer than 10 words) is judged by
  its structure. Thresholds are in `src/csr_scanner/detection.py`.
- **Framework detection** finds what leaves a trace. Frameworks that are fully compiled away or hidden by a bundler
  can be missed; versions are not reported.
- **Speed:** the default of one request per second per host (see below) keeps big scans of a single site slow on
  purpose. Different hosts are scanned in parallel.

## Good citizen by default

- **Honest user agent.** Every request, from the browser and from the plain HTTP fetch, carries
  `Mozilla/5.0 … HeadlessChrome/… Safari/… CSR-Scanner/1.1.0 (+https://github.com/Primus-Izzy/CSR-Scanner)`. It names
  the tool and links to this repository; nothing is rotated or disguised.
- **robots.txt is respected** (RFC 9309: longest match, `*` and `$`, `Crawl-delay`, 5xx means "do not crawl").
  Disallowed URLs are not fetched and get status `Skipped`. Switch it off with `--ignore-robots` for sites you own.
- **Per-host delay.** At least `--delay` seconds (default 1) between requests to the same host, including redirects
  and robots.txt. A larger `Crawl-delay` in robots.txt wins (capped at 30 s).
- Fresh browser context per page: no cookies or cache are shared between URLs.

Scan only sites you are allowed to scan, and keep the delay at a level the site can handle.

## Install

Python 3.10 or newer.

```bash
pip install csr-scanner
python -m playwright install chromium      # one-time download of the browser
```

On a Linux server also run `python -m playwright install-deps chromium` (or use the Docker image) for the system
libraries Chromium needs. To use a Chrome or Edge you already have, skip the download and pass
`--browser-channel chrome` (or `msedge`), or `--browser-path /path/to/chromium`.

From source:

```bash
git clone https://github.com/Primus-Izzy/CSR-Scanner.git
cd CSR-Scanner
pip install -e ".[dev]"
python -m playwright install chromium
```

**Docker** (Chromium included):

```bash
docker run --rm ghcr.io/primus-izzy/csr-scanner https://example.com
docker run --rm -v "$PWD:/data" ghcr.io/primus-izzy/csr-scanner /data/urls.csv -o /data/results.csv
```

## Command line

```bash
csr-scanner https://example.com https://react.dev      # scan URLs, print the result
csr-scanner urls.csv                                   # scan a file, write urls_results.csv
csr-scanner urls.xlsx -o results.csv -w 8 --delay 2    # Excel input, 8 URLs at a time, 2 s per host
csr-scanner urls.csv --column website --retry-failed   # other column name, retry earlier failures
python -m csr_scanner --help                           # same program
```

Input can be a `.csv`, `.xlsx` or `.txt` file (one URL per line, `#` comments allowed). The URL column is the one
called `url` (also `urls`, `website`, `link`, `domain`…), or the first column if there is no header. URLs without a
scheme get `http://` (the server's redirect decides on HTTPS). Duplicates are scanned once; invalid values get a
`Failed` row with `InvalidURL`.

| Option | Default | Meaning |
| --- | --- | --- |
| `-o, --output FILE` | `<input>_results.csv` | Result file (CSV). With URLs on the command line, giving `-o` switches to batch mode. |
| `--column NAME` | `url` | URL column of a CSV/XLSX file. |
| `-w, --workers N` | 5 | URLs analysed at the same time (they share one browser). |
| `--retries N` | 2 | Retries after a temporary error (timeouts, network errors, HTTP 408/425/429/5xx), with exponential backoff; `Retry-After` is honoured. |
| `--delay SEC` | 1 | Minimum seconds between requests to the same host. |
| `--ignore-robots` | off | Do not check robots.txt. |
| `--http-timeout SEC` | 15 | Timeout of the plain HTTP request. |
| `--browser-timeout SEC` | 20 | Timeout of the page load in the browser. |
| `--js-wait SEC` | 5 | Longest wait for JavaScript rendering to settle. |
| `--no-resume` | off | Overwrite the output file instead of continuing it. |
| `--retry-failed` | off | When resuming, scan URLs again whose earlier row has status `Failed`. |
| `--insecure` | off | Analyse pages with an invalid TLS certificate (default: `SSLError`). |
| `--load-images` | off | Load images and fonts (blocked by default for speed). |
| `--browser-channel`, `--browser-path` | | Use an installed browser. |
| `--json` | off | Print results as JSON lines. |
| `-q`, `-v` | | Quiet / verbose. |

Exit codes: `0` success (batch: finished; single URLs: all succeeded), `1` at least one URL failed (single-URL mode)
or the browser could not start, `2` unusable input or arguments, `130` interrupted.

### Batch runs and resuming

Every result is written to the CSV file as soon as it is known, so nothing is lost when a run stops. Press Ctrl-C
once to stop gracefully (scans in progress finish and are saved), and run the **same command again** to continue:
URLs already in the output file are skipped. This also works after a crash or `kill -9`: a half-written last row is
detected and scanned again. A file that does not have the scanner's columns is never overwritten. Rows are written in
completion order, not input order. Memory use stays flat: 3000 URLs with 5 workers took 7.5 minutes, the Python process stayed at 48 to 53 MB and
Chromium at about 830 MB (`tests/test_scale.py` repeats the measurement).

## Output columns

| Column | Meaning |
| --- | --- |
| `url` | The URL as given. |
| `final_url` | Page that was analysed, after HTTP redirects and client-side redirects. |
| `rendering_type` | `Server-Side Rendered`, `Client-Side Rendered`, `Hybrid` or `Not Accessible`. |
| `status` | `Success`, `Failed` (error, see `error_category`) or `Skipped` (robots.txt). |
| `processing_time_sec` | Time spent on the URL including retries and delays. |
| `timestamp` | When the scan finished (ISO 8601 with time zone). |
| `frameworks` | Comma-separated frameworks, meta-frameworks first (`Next.js,React`). |
| `error_category` | `TimeoutError`, `HTTPError`, `SSLError`, `NetworkError`, `DNSError`, `BrowserError`, `ParseError`, `InvalidURL`, `UnsupportedContent`, `RobotsDisallowed` or `UnknownError`. |
| `error_message` | Short description of the error. |
| `retry_count` | Number of retries that were made. |
| `http_status_code` | Status of the HTTP request for the page (also for HTTP errors). |
| `reasons` | The explanation of the verdict, separated by `;`. |
| `raw_text_length` | Characters of visible text in the server HTML. |
| `rendered_text_length` | Characters of visible text after rendering. |
| `raw_text_coverage` | Share (0 to 1) of the rendered words that are in the server HTML. |

## Python API

```python
from csr_scanner import Scanner, DetectorConfig, scan_url

result = scan_url("https://example.com")
print(result.rendering_type, result.frameworks, result.reasons)

config = DetectorConfig()
config.politeness.delay = 2.0
with Scanner(config) as scanner:          # one browser for all URLs
    for url in urls:
        print(scanner.scan(url).to_dict())
```

`scan()` never raises for problems with the site; they come back as a result with `status="Failed"`. See
[docs/API.md](docs/API.md) and [examples/](examples/).

## Contributing

Bug reports and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). In short:

```bash
pip install -e ".[dev]"
python -m playwright install chromium
python -m pytest            # no internet needed: it scans a fixture site on 127.0.0.1
```

Security issues: see [SECURITY.md](SECURITY.md).

## License

GPL-3.0-only, see [LICENSE](LICENSE). Copyright Isreal Oyarinde.
