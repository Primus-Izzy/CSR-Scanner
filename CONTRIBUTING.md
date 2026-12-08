# Contributing to CSR Scanner

Thank you for helping. Bug reports, fixture pages for sites that are detected wrongly, and pull requests are all
welcome.

## Development setup

```bash
git clone https://github.com/Primus-Izzy/CSR-Scanner.git
cd CSR-Scanner
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m playwright install chromium
python -m pytest
```

The tests need no internet access: they start a web server on 127.0.0.1 that serves `tests/fixtures/site` and a few
dynamic routes (`tests/fixture_server.py`). Tests that need a browser are skipped when Chromium cannot be started;
set `CSR_SCANNER_REQUIRE_BROWSER=1` to make that an error (CI does). Run the fixture site yourself to look at the
pages in a browser: `python tests/fixture_server.py --port 8000`.

## Reporting a wrong verdict

The most useful report contains the URL, the output of `csr-scanner URL -v` and what you expected. If you can, add a
minimal page to `tests/fixtures/site/<name>/index.html`, an entry in `tests/fixture_expectations.py` and open a pull
request: the parametrised test in `tests/test_fixture_detection.py` picks it up.

## Pull requests

* Keep changes focused, add or update tests, and run `python -m pytest` before you push.
* Code must work on Python 3.10 to 3.13 (`from __future__ import annotations` is used throughout).
* Keep the scanner honest and polite: do not add features that hide the scanner's identity or get around bot
  protection, robots.txt or rate limits. Such pull requests will be declined.
* Document user-visible changes in `CHANGELOG.md` under "Unreleased".
* Commit messages: imperative mood, subject of at most 72 characters.

## Layout

```
src/csr_scanner/
  cli.py          command line            batch.py        input files, CSV output, resume
  scanner.py      one URL end to end      detection.py    server HTML vs rendered page -> verdict
  browser.py      Playwright/Chromium     frameworks.py   framework signatures
  fetch.py        plain HTTP fetch        politeness.py   user agent, robots.txt, per-host delay
  errors.py retry.py models.py
tests/            pytest suite, fixture_server.py, fixtures/site/
docs/             API, configuration, troubleshooting
```

## Releasing (maintainers)

1. Update `src/csr_scanner/_version.py` and `CHANGELOG.md`, merge to `main`.
2. Tag and push: `git tag v1.1.0 && git push origin v1.1.0`.
3. `.github/workflows/release.yml` builds the package, publishes it to PyPI (trusted publishing) and pushes the
   Docker image to `ghcr.io/primus-izzy/csr-scanner`.

By contributing you agree that your contribution is licensed under GPL-3.0-only, like the rest of the project.
