"""Command line interface: ``csr-scanner`` and ``python -m csr_scanner``."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
from typing import List, Optional, Sequence

from ._version import __version__
from .batch import InputError, OutputError, read_urls, run_batch
from .browser import BrowserNotAvailableError
from .models import DetectorConfig, ProcessingResult
from .politeness import REPOSITORY_URL
from .scanner import Scanner

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

_INPUT_SUFFIXES = (".csv", ".xlsx", ".xlsm", ".xls", ".txt", ".list", ".tsv")


def _positive_float(value: str) -> float:
    number = float(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="csr-scanner",
        description=(
            "Find out whether web pages are client-side rendered (CSR), server-side "
            "rendered (SSR) or hybrid, and which JavaScript frameworks they use. "
            "INPUT is one or more URLs, or a .csv/.xlsx/.txt file with one URL per row."
        ),
        epilog=f"The scanner identifies itself in its user agent. More: {REPOSITORY_URL}",
    )
    parser.add_argument("inputs", nargs="+", metavar="INPUT", help="URL(s) or an input file")
    parser.add_argument("-V", "--version", action="version", version=f"csr-scanner {__version__}")

    io = parser.add_argument_group("input and output")
    io.add_argument(
        "-o", "--output", metavar="FILE",
        help="CSV file for the results (batch mode; default for files: <input>_results.csv). "
        "Without --output, URLs given on the command line are printed.",
    )
    io.add_argument("--column", metavar="NAME", help="name of the URL column in a CSV/XLSX file (default: url)")
    io.add_argument("--json", action="store_true", help="print results as JSON lines instead of text")
    io.add_argument("--no-resume", action="store_true", help="overwrite the output file instead of continuing it")
    io.add_argument("--retry-failed", action="store_true", help="when resuming, scan URLs again that failed before")

    perf = parser.add_argument_group("speed")
    perf.add_argument("-w", "--workers", type=_positive_int, default=5, metavar="N",
                      help="URLs analysed at the same time (default: 5)")
    perf.add_argument("--retries", type=_non_negative_int, default=2, metavar="N",
                      help="retries after a temporary error (default: 2)")
    perf.add_argument("--http-timeout", type=_positive_float, default=15, metavar="SEC",
                      help="timeout of the plain HTTP request (default: 15)")
    perf.add_argument("--browser-timeout", type=_positive_float, default=20, metavar="SEC",
                      help="timeout of the page load in the browser (default: 20)")
    perf.add_argument("--js-wait", type=_positive_float, default=5, metavar="SEC",
                      help="longest wait for JavaScript rendering to finish (default: 5)")

    polite = parser.add_argument_group("politeness")
    polite.add_argument("--delay", type=_positive_float, default=1.0, metavar="SEC",
                        help="minimum seconds between two requests to the same host (default: 1)")
    polite.add_argument("--ignore-robots", action="store_true",
                        help="do not check robots.txt (default: robots.txt is respected)")

    browser = parser.add_argument_group("browser")
    browser.add_argument("--browser-channel", metavar="NAME",
                         help="use an installed browser, e.g. chrome or msedge, instead of Playwright's Chromium")
    browser.add_argument("--browser-path", metavar="PATH", help="path of a Chromium-based browser executable")
    browser.add_argument("--load-images", action="store_true", help="load images and fonts (default: blocked)")
    browser.add_argument("--insecure", action="store_true",
                         help="analyse pages even if their TLS certificate is invalid")

    parser.add_argument("-v", "--verbose", action="store_true", help="log what happens")
    parser.add_argument("-q", "--quiet", action="store_true", help="no progress bar and no summary")
    return parser


def config_from_args(args: argparse.Namespace) -> DetectorConfig:
    config = DetectorConfig()
    config.max_workers = args.workers
    config.retry.max_retries = args.retries
    config.timeouts.http_request = args.http_timeout
    config.timeouts.browser_load = args.browser_timeout
    config.timeouts.javascript_wait = args.js_wait
    config.politeness.delay = args.delay
    config.politeness.respect_robots = not args.ignore_robots
    config.browser.channel = args.browser_channel
    config.browser.executable_path = args.browser_path
    config.browser.disable_images = not args.load_images
    config.browser.ignore_https_errors = args.insecure
    return config


def _is_file_input(value: str) -> bool:
    return os.path.isfile(value) or value.lower().endswith(_INPUT_SUFFIXES)


def format_result(result: ProcessingResult) -> str:
    """A readable multi-line description of one result."""
    lines = [f"{result.url}", f"  verdict:    {result.rendering_type}"]
    if result.status != "Success":
        lines[-1] += f" ({result.status.lower()})"
    if result.final_url and result.final_url != result.url:
        lines.append(f"  final URL:  {result.final_url}")
    if result.frameworks:
        lines.append(f"  frameworks: {', '.join(result.frameworks)}")
    if result.http_status_code:
        lines.append(f"  HTTP:       {result.http_status_code}")
    if result.error_category:
        lines.append(f"  error:      {result.error_category}: {result.error_message}")
    if result.raw_text_coverage is not None:
        lines.append(f"  text:       {result.raw_text_length:,} characters in the server HTML, "
                     f"{result.rendered_text_length:,} after rendering")
    for reason in result.reasons:
        lines.append(f"  - {reason}")
    return "\n".join(lines)


def _setup_logging(verbose: bool, quiet: bool) -> None:
    level = logging.DEBUG if verbose else logging.ERROR if quiet else logging.WARNING
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    if not verbose:
        logging.getLogger("asyncio").setLevel(logging.ERROR)


def _scan_and_print(urls: List[str], config: DetectorConfig, as_json: bool) -> int:
    failures = 0
    with Scanner(config) as scanner:
        for index, url in enumerate(urls):
            result = scanner.scan(url)
            if not result.ok:
                failures += 1
            if as_json:
                print(json.dumps(result.to_dict(), ensure_ascii=False), flush=True)
            else:
                if index:
                    print()
                print(format_result(result), flush=True)
    return EXIT_OK if failures == 0 else EXIT_ERROR


def _run_file_batch(urls: List[str], args: argparse.Namespace, config: DetectorConfig) -> int:
    output = args.output
    if output is None:
        base, _ = os.path.splitext(args.inputs[0]) if len(args.inputs) == 1 else ("csr_scanner", "")
        output = base + "_results.csv"

    bar = None
    stop = threading.Event()

    def on_start(total: int, already_done: int) -> None:
        nonlocal bar
        if already_done and not args.quiet:
            print(f"Resuming: {already_done} URLs are already in {output}; {total} left.", file=sys.stderr)
        if not args.quiet and total:
            try:
                from tqdm import tqdm
            except ImportError:  # pragma: no cover
                return
            bar = tqdm(total=total, unit="url", file=sys.stderr, dynamic_ncols=True)

    def on_result(result: ProcessingResult) -> None:
        if bar is not None:
            bar.update(1)
            bar.set_postfix_str(result.rendering_type)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False), flush=True)

    # First Ctrl-C: stop gracefully (finish scans in progress, keep results).
    # Second Ctrl-C: the default handler raises KeyboardInterrupt.
    def request_stop(signum: int, frame: object) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()
        print("\nStopping after the scans in progress; run the same command again to resume.",
              file=sys.stderr)

    previous = None
    if threading.current_thread() is threading.main_thread():
        previous = signal.signal(signal.SIGINT, request_stop)
    try:
        summary = run_batch(
            urls, output, config,
            resume=not args.no_resume, retry_failed=args.retry_failed,
            on_start=on_start, on_result=on_result, stop_event=stop,
        )
    finally:
        if bar is not None:
            bar.close()
        if previous is not None:
            signal.signal(signal.SIGINT, previous)

    stats = summary.stats
    if not args.quiet:
        print(f"\nResults: {os.path.abspath(output)}", file=sys.stderr)
        if summary.rows_removed:
            print(f"Removed {summary.rows_removed} damaged or failed rows from the file before resuming.",
                  file=sys.stderr)
        print(
            f"Scanned {stats.processed_urls} of {stats.total_urls} URLs"
            + (f" ({summary.already_done} were already done)" if summary.already_done else "")
            + f": {stats.ssr_count} SSR, {stats.csr_count} CSR, {stats.hybrid_count} hybrid, "
            f"{stats.not_accessible_count} not accessible.",
            file=sys.stderr,
        )
        for name, count in sorted(stats.error_breakdown.items(), key=lambda item: -item[1]):
            print(f"  {name}: {count}", file=sys.stderr)
    if summary.interrupted:
        print("Interrupted before all URLs were scanned. Run the same command again to resume.",
              file=sys.stderr)
        return EXIT_INTERRUPTED
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose, args.quiet)
    config = config_from_args(args)

    file_inputs = [item for item in args.inputs if _is_file_input(item)]
    try:
        if file_inputs and len(file_inputs) != len(args.inputs):
            parser.error("give either one or more URLs or one input file, not both")
        if len(file_inputs) > 1:
            parser.error("give only one input file")
        if file_inputs:
            urls = list(read_urls(file_inputs[0], args.column))
            if not urls:
                print(f"error: no URLs found in {file_inputs[0]}", file=sys.stderr)
                return EXIT_USAGE
            return _run_file_batch(urls, args, config)
        if args.output:
            return _run_file_batch(list(args.inputs), args, config)
        return _scan_and_print(list(args.inputs), config, args.json)
    except (InputError, OutputError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except BrowserNotAvailableError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
