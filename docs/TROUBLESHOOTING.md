# Troubleshooting

## "Could not start Chromium"

The browser is not installed. Run `python -m playwright install chromium`. On a bare Linux server also run
`python -m playwright install-deps chromium`, or use the Docker image, which has everything. If you already have
Chrome or Edge, use `--browser-channel chrome` or `--browser-path /path/to/browser`.

## Every URL fails with `HTTPError` 403 or a CAPTCHA page is analysed

The site blocks automated visitors. CSR Scanner identifies itself honestly and does not try to evade bot protection,
so these sites cannot be analysed. If you own the site, allow the user agent `CSR-Scanner` in your firewall or CDN.

## `RobotsDisallowed` (status `Skipped`)

The site's robots.txt does not allow the scanner. Respect that, or pass `--ignore-robots` for sites you own.

## A scan of one site is slow

The default is one request per second per host, and a page needs two or three requests (robots.txt once, the page
for the plain fetch, the page in the browser). Lower it with `--delay` only if the site owner agrees.

## The verdict looks wrong

Run the URL on its own (`csr-scanner URL -v`) and read the reasons: they show how many words are in the server HTML,
which mount nodes were empty and which frameworks were found. Common causes:

* Content appears after a click, a scroll or a consent decision: the scanner does not interact with the page.
* The page loads data slowly: raise `--js-wait`.
* The server sends different HTML to this scanner than to your browser.

Please open an issue with the URL (or a minimal HTML example) and the output.

## `SSLError`

The certificate is invalid, expired or self-signed. Use `--insecure` only for sites you trust.

## `TimeoutError`

The server or the page took longer than `--http-timeout` or `--browser-timeout`. Timeouts are retried `--retries`
times.

## Resuming does not skip URLs

URLs are matched exactly as written in the input file, so `example.com` and `https://example.com` are different.
Use the same input file and the same `-o` file. `--no-resume` starts over; `--retry-failed` scans failed rows again.

## "exists but does not look like CSR Scanner output"

The `-o` file has other columns. The scanner refuses to touch it; choose another file name.
