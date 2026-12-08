# Python API

```python
from csr_scanner import (
    Scanner, scan_url, scan_urls,
    DetectorConfig,            # alias: ScannerConfig
    ProcessingResult, RenderingType, ProcessingStatus, ErrorCategory,
    BrowserNotAvailableError,
)
```

## `scan_url(url, config=None) -> ProcessingResult`

Starts a browser, scans one URL and closes the browser. Use `Scanner` for more than one URL.

## `scan_urls(urls, config=None) -> list[ProcessingResult]`

Scans several URLs with `config.max_workers` threads on one shared browser. Results are in input order. This keeps
everything in memory; for large lists use `csr_scanner.batch.run_batch`, which writes a CSV file as it goes.

## `Scanner(config=None)`

Thread-safe. Start it with `with Scanner(config) as scanner:` (or `scanner.start()` / `scanner.close()`).

* `scanner.scan(url) -> ProcessingResult` never raises for problems with the site (HTTP errors, timeouts, TLS
  errors, robots.txt, invalid URLs); they are returned as `status="Failed"` or `"Skipped"` with `error_category`
  and `error_message`. It raises `BrowserNotAvailableError` if Chromium cannot be started.
* `scanner.user_agent` is the user agent sent with every request.

## `ProcessingResult`

Fields: `url`, `final_url`, `rendering_type` (a `RenderingType` value such as `"Hybrid"`), `status`,
`processing_time_sec`, `timestamp`, `frameworks` (list), `error_category`, `error_message`, `retry_count`,
`http_status_code`, `reasons` (list of strings), `raw_text_length`, `rendered_text_length`, `raw_text_coverage`.
`result.ok` is true for `status == "Success"`; `result.to_dict()` returns the flat CSV row. The columns are described
in the README.

## `DetectorConfig`

```python
config = DetectorConfig()
config.max_workers = 5                      # used by scan_urls and run_batch
config.timeouts.http_request = 15           # seconds
config.timeouts.browser_load = 20
config.timeouts.javascript_wait = 5         # longest wait for rendering to settle
config.retry.max_retries = 2                # retries after the first attempt
config.retry.backoff_base = 1.0             # seconds; doubles with every retry
config.politeness.delay = 1.0               # seconds between requests to one host
config.politeness.respect_robots = True
config.politeness.max_crawl_delay = 30.0    # cap for Crawl-delay in robots.txt
config.browser.headless = True
config.browser.disable_images = True        # block images, media and fonts
config.browser.channel = None               # "chrome", "msedge", ...
config.browser.executable_path = None
config.browser.ignore_https_errors = False
```

## Batch processing

```python
from csr_scanner.batch import read_urls, run_batch

summary = run_batch(read_urls("urls.xlsx"), "results.csv", config)
print(summary.stats.processed_urls, summary.interrupted)
```

`run_batch(urls, output, config, resume=True, retry_failed=False, on_result=None, stop_event=None)` appends one CSV
row per unique URL as soon as it is done and skips URLs that are already in `output`. Set a `threading.Event` as
`stop_event` to stop gracefully.

## Lower-level pieces

| Module | Contents |
| --- | --- |
| `csr_scanner.detection` | `analyze(raw_html, rendered_page)`: the verdict logic, no network. |
| `csr_scanner.frameworks` | Framework signatures. |
| `csr_scanner.fetch` | `Fetcher`: plain HTTP fetching with redirects and decoding. |
| `csr_scanner.politeness` | `build_user_agent`, `RobotsRules`, `RobotsCache`, `HostThrottle`. |
| `csr_scanner.browser` | `BrowserService`: shared headless Chromium (Playwright). |
| `csr_scanner.errors`, `csr_scanner.retry` | Error categories and retry with backoff. |

These are public in the sense that they are documented and tested, but they may change in minor releases.
