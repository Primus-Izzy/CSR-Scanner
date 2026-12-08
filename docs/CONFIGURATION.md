# Configuration

CSR Scanner is configured with command line options (see the table in the README and `csr-scanner --help`) or, from
Python, with a `DetectorConfig` object (see [API.md](API.md)). There are no configuration files and no environment
variables.

## Choosing values

| Goal | Setting |
| --- | --- |
| Be gentler on a site | Raise `--delay` (for example `--delay 3`) and lower `--workers`. |
| Scan your own site quickly | `--delay 0 --ignore-robots -w 10`. |
| Slow pages or slow connection | Raise `--browser-timeout` and `--js-wait`. Pages that keep changing until the wait ends are reported as such in `reasons`. |
| Fewer false "hybrid" or "CSR" verdicts on pages that load data late | Raise `--js-wait`. |
| Flaky network | Raise `--retries`. Only timeouts, network errors and HTTP 408/425/429/5xx are retried. |
| Self-signed or expired certificates (staging sites) | `--insecure` (also applies to the plain HTTP request). |
| Use Chrome or Edge instead of Playwright's Chromium | `--browser-channel chrome` / `--browser-channel msedge`, or `--browser-path`. |

## Workers and memory

All workers share one headless Chromium; each page gets its own short-lived browser context. Chromium is restarted
after 500 pages so memory stays flat on long runs. Plan for about 170 MB of RAM per worker (5 workers used about 830 MB of Chromium memory in a 3000-URL run). The result
file is written row by row, so the number of URLs does not matter for memory.

Workers only speed things up across different hosts: requests to one host are spaced by `--delay`.

## robots.txt and the delay

* `Disallow` rules for the token `CSR-Scanner` (or `*`) apply to the page and to every HTTP redirect hop.
* The robots.txt of each host is fetched once per run.
* A 4xx answer for robots.txt means "no restrictions"; a 5xx answer means the site is treated as disallowed (RFC 9309).
* `Crawl-delay` raises the delay for that host, up to 30 seconds.
* Robots rules are not applied to the sub-resources the browser loads while rendering (scripts, API calls) because
  these are what a visitor's browser would load too.
