# Changelog

All notable changes to CSR Scanner are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-08

This release rebuilds the browser layer and the detection logic, and makes the project installable. The
command line is not compatible with 1.0.0 (see "Removed").

### Removed: bot-protection evasion

CSR Scanner no longer tries to look like a person or to get past bot protection:

- `undetected-chromedriver` and `fake-useragent` are gone, together with user-agent rotation, the stealth Chrome
  options and the `user_agent_rotation` setting. Both libraries broke with every Chrome release.
- Sites that block automated visitors now show up as `HTTPError` (for example 403) instead of being scanned in disguise.
- Also removed with the Selenium code: `selenium`, `webdriver-manager`, `pandas`, `psutil`, `python-dotenv`, the
  environment-variable and JSON configuration files (`config.py`, `--config-file`, `.env`), `--chunk-size`,
  `--debug`, `--headless` and the performance optimizer.

### Added

- **Standard headless browser**: Playwright for Python with Chromium (or an installed Chrome/Edge through
  `--browser-channel`/`--browser-path`). One browser is shared by all workers, each page gets a fresh context, and the
  browser is restarted after 500 pages.
- **Honest user agent** on every request: the browser's own user agent plus
  `CSR-Scanner/<version> (+https://github.com/Primus-Izzy/CSR-Scanner)`.
- **Politeness**: robots.txt is respected by default (RFC 9309 rules, `Crawl-delay`, 5xx treated as "disallowed";
  `--ignore-robots` to turn it off) and requests to one host are spaced by `--delay` (default 1 s). Disallowed URLs get
  status `Skipped` and error category `RobotsDisallowed`.
- **New detection**: the HTML a server sends is compared with the rendered DOM (visible words, key elements, empty mount
  nodes, `<noscript>` messages, hydration data, cookie banners, client-side redirects). Verdicts are `Server-Side
  Rendered`, `Client-Side Rendered`, `Hybrid` or `Not Accessible` and always come with `reasons`.
- **New output columns**: `reasons`, `raw_text_length`, `rendered_text_length`, `raw_text_coverage`; error category
  `RobotsDisallowed`; status `Skipped`.
- **Framework detection** for Next.js, Nuxt, Gatsby, Astro, SvelteKit, Remix, React, Vue, Angular, AngularJS, Svelte,
  Ember and jQuery, based on markup and runtime traces instead of words in the text.
- **Batch**: `.csv`, `.xlsx` and `.txt` input with automatic URL column detection (`--column`), row-by-row output,
  repair of damaged output rows after a crash, `--no-resume`, `--retry-failed`, graceful Ctrl-C, a bounded window of
  in-flight URLs, `Retry-After` support.
- `python -m csr_scanner` and the `csr-scanner` console command; `--json`, `--insecure`, `--version`.
- Test suite with a local fixture site (no internet needed), `tests/test_scale.py` for thousands of URLs.
- `pyproject.toml` as the only packaging file, GitHub Actions (`ci.yml`, `release.yml`), `Dockerfile` (Chromium
  included), `SECURITY.md`.

### Fixed

- `python src/run_analysis.py` could not start: it imported `progress_manager` and `output_manager`, which were
  never part of the repository (`run_analysis.py:58-59`), and `website_renderer.py:6` imported
  `chromedriver_autoinstaller`, which was not a declared dependency.
- The published wheel contained no code: `packages.find` looked in `src/`, which holds modules and no package, so the
  `csr-scanner = run_analysis:main` command could not work. The code is now the `csr_scanner` package.
- `pyproject.toml` and `setup.py` said MIT while `LICENSE` is GPL-3.0; the package now declares GPL-3.0-only, and
  `requires-python` matches what is tested (3.10 to 3.13; Python 3.9 reached end of life in October 2025).
- A page that only *mentions* React, Vue, Angular, Next.js or Nuxt in its text was reported as using them
  (`website_renderer.py:336-361` searched the whole lower-cased HTML for patterns).
- Invalid TLS certificates were ignored by the plain HTTP fetch (`website_renderer.py:786`, `verify=False`) but not by
  the browser, so results differed by code path; now both verify certificates and a bad certificate is reported as
  `SSLError` unless `--insecure` is given.
- Errors are categorised by exception type first (DNS, TLS, timeout, connection refused), with readable messages.

### Detection accuracy on the fixture site

29 fixture pages (plain SSR, React/Vue/Angular/Svelte shells, Next.js, Nuxt, Gatsby, Astro, partial rendering,
JavaScript and meta-refresh redirects, cookie walls, `noscript` shell, crashing bundle, 403/404/500, timeout, invalid
certificate):

| | correct verdict | correct verdict and frameworks |
| --- | --- | --- |
| 1.0.0 detection logic (see note) | 16 of 29 | 14 of 29 |
| 1.1.0 | 29 of 29 | 29 of 29 |

The 1.0.0 row was measured by running the original detection methods on the same pages through a thin adapter, because
the original Selenium/undetected-chromedriver layer cannot start in a clean environment (see "Fixed").

Scale test: 3000 fixture URLs, 5 workers, 7.5 minutes; all 3000 verdicts correct, Python process 48 to 53 MB,
Chromium about 830 MB, no growth.

## [1.0.0] - 2025-01-15

### Added
- **Core Features**
  - Client-Side Rendering (CSR) vs Server-Side Rendering (SSR) detection
  - JavaScript framework detection (React, Vue, Angular, Svelte, etc.)
  - Batch processing with multi-threading support
  - Comprehensive error handling and retry mechanisms
  - Resume processing from interruption
  - Configurable timeouts and performance settings

- **Browser Automation**
  - Selenium WebDriver integration
  - Undetected Chrome driver for anti-bot bypass
  - Headless and non-headless browser modes
  - Custom user agent rotation
  - Image and CSS loading optimization

- **Performance Features**
  - Concurrent processing with configurable workers
  - Chunked batch processing
  - Memory usage optimization
  - Progress tracking and reporting
  - Automatic checkpoint saving

- **Detection Capabilities**
  - DOM content analysis
  - JavaScript execution detection
  - Content change monitoring
  - Framework-specific pattern matching
  - HTTP status code analysis

- **Configuration System**
  - Command-line argument support
  - Environment variable configuration
  - JSON configuration files
  - Multiple configuration profiles
  - Runtime configuration validation

- **Output and Reporting**
  - CSV output format
  - Detailed error categorization
  - Processing time metrics
  - Framework detection results
  - HTTP status codes and redirects

- **Error Handling**
  - Comprehensive error categorization
  - Automatic retry with exponential backoff
  - DNS resolution error handling
  - Network timeout management
  - Browser crash recovery

- **Examples and Documentation**
  - Sample input files
  - Configuration examples
  - Batch processing scripts
  - Performance tuning guides
  - Troubleshooting documentation

### Technical Details
- **Dependencies**
  - Selenium 4.7.2+ for browser automation
  - Pandas for data processing
  - Requests for HTTP client functionality
  - BeautifulSoup for HTML parsing
  - Undetected ChromeDriver for stealth browsing
  - TQDM for progress bars
  - Fake UserAgent for user agent rotation

- **Platform Support**
  - Windows 10/11
  - macOS 10.15+
  - Linux (Ubuntu 18.04+, CentOS 7+)
  - Python 3.8+ required

- **Performance Benchmarks**
  - Processes 500+ URLs per minute (optimal conditions)
  - Supports up to 25 concurrent workers
  - Memory usage: ~2GB for 10,000 URLs
  - 95%+ accuracy in rendering detection

### Known Issues
- Some anti-bot systems may still detect automation
- Memory usage can be high with many concurrent workers
- Processing speed varies significantly based on target site performance

### Migration Notes
- This is the initial release, no migration required
- All configuration options are backward compatible
- Default settings are optimized for most use cases

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for details on how to contribute to this project.

## Support

For questions, issues, or feature requests:
- Create an issue on GitHub
- Check the documentation in the `docs/` directory
- Review the troubleshooting guide
