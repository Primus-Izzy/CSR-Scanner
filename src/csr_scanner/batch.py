"""Batch processing: read URLs from CSV/XLSX/text, scan them concurrently,
write one CSV row per URL as soon as it is done, and resume after an
interruption.

Memory use does not depend on the number of URLs: results are written to
disk immediately and only a small window of URLs is in flight at a time.
"""

from __future__ import annotations

import csv
import logging
import os
import re
import tempfile
import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Set, TextIO, Tuple

from .browser import BrowserNotAvailableError
from .models import (
    OUTPUT_COLUMNS,
    DetectorConfig,
    ErrorCategory,
    ProcessingResult,
    ProcessingStats,
    ProcessingStatus,
    RenderingType,
)
from .scanner import Scanner

logger = logging.getLogger(__name__)

_URL_LIKE = re.compile(r"^(https?:)?//|^[\w-]+(\.[\w-]+)+(:\d+)?(/|$)", re.IGNORECASE)
_URL_HEADERS = ("url", "urls", "website", "websites", "link", "links", "site", "domain", "address")


class InputError(Exception):
    """The input file cannot be used."""


class OutputError(Exception):
    """The output file cannot be used (for example, it has other columns)."""


# -- reading input -----------------------------------------------------------


def _looks_like_url(value: str) -> bool:
    return bool(_URL_LIKE.match(value.strip()))


def _pick_column(header: List[str], column: Optional[str]) -> Optional[int]:
    """Index of the URL column in a header row, or None if it is not a header."""
    names = [str(cell or "").strip() for cell in header]
    if column is not None:
        for index, name in enumerate(names):
            if name.lower() == column.lower():
                return index
        raise InputError(f"column '{column}' not found; the columns are: {', '.join(names)}")
    for wanted in _URL_HEADERS:
        for index, name in enumerate(names):
            if name.lower() == wanted:
                return index
    return None


def _rows_to_urls(rows: Iterable[List[object]], column: Optional[str]) -> Iterator[str]:
    iterator = iter(rows)
    first = next(iterator, None)
    if first is None:
        return
    index = _pick_column(list(first), column)
    if index is None:
        # No recognisable header: use the first column; the first row is a
        # header only if it does not look like a URL.
        index = 0
        if first and first[0] is not None and _looks_like_url(str(first[0])):
            iterator = _chain(first, iterator)
    for row in iterator:
        if index < len(row) and row[index] is not None:
            value = str(row[index]).strip()
            if value:
                yield value


def _chain(first: List[object], rest: Iterator[List[object]]) -> Iterator[List[object]]:
    yield first
    yield from rest


def _read_csv(path: Path, column: Optional[str]) -> Iterator[str]:
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        yield from _rows_to_urls(csv.reader(handle, dialect), column)


def _read_text(path: Path) -> Iterator[str]:
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            value = line.strip()
            if value and not value.startswith("#"):
                yield value


def _read_xlsx(path: Path, column: Optional[str]) -> Iterator[str]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - openpyxl is a hard dependency
        raise InputError("reading .xlsx files needs the openpyxl package") from exc
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc
    try:
        sheet = workbook.worksheets[0]
        rows = (list(row) for row in sheet.iter_rows(values_only=True))
        yield from _rows_to_urls(rows, column)
    finally:
        workbook.close()


def read_urls(path: str, column: Optional[str] = None) -> Iterator[str]:
    """Yield the URLs of a ``.csv``, ``.xlsx`` or ``.txt`` file, in order.

    The URL column is the one named ``url`` (or ``urls``, ``website``,
    ``link``, ``domain``...), or ``column`` if given; without a header the
    first column is used. Blank cells are skipped and duplicates are not
    removed here (see :func:`unique`).
    """
    file = Path(path)
    if not file.is_file():
        raise InputError(f"input file not found: {path}")
    suffix = file.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        return _read_xlsx(file, column)
    if suffix == ".xls":
        raise InputError("old .xls files are not supported; save the file as .xlsx or .csv")
    if suffix in (".txt", ".list"):
        return _read_text(file)
    return _read_csv(file, column)


def unique(urls: Iterable[str]) -> Iterator[str]:
    """Drop repeated URLs, keeping the first occurrence."""
    seen: Set[str] = set()
    for url in urls:
        if url not in seen:
            seen.add(url)
            yield url


# -- output file -------------------------------------------------------------


def _read_output_rows(path: Path) -> Tuple[List[str], List[Dict[str, str]], int]:
    """Read an existing output file; return (header, valid rows, dropped rows).

    A row is dropped if it has the wrong number of fields, which is what an
    interrupted write (power loss, ``kill -9``) leaves at the end of a file.
    """
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            return [], [], 0
        rows: List[Dict[str, str]] = []
        dropped = 0
        try:
            for record in reader:
                if len(record) == len(header):
                    rows.append(dict(zip(header, record)))
                elif record:
                    dropped += 1
        except csv.Error:
            dropped += 1  # an unterminated quote at the end of the file
    return header, rows, dropped


class ResultWriter:
    """Append results to a CSV file, flushing after every row."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._handle: Optional[TextIO] = None
        self._writer: Optional["csv._writer"] = None  # type: ignore[name-defined]

    def open(self, append: bool) -> "ResultWriter":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not append or not self.path.exists() or self.path.stat().st_size == 0
        self._handle = open(self.path, "w" if fresh else "a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._handle)
        if fresh:
            self._writer.writerow(OUTPUT_COLUMNS)
            self._handle.flush()
        return self

    def write(self, result: ProcessingResult) -> None:
        assert self._handle is not None and self._writer is not None
        row = result.to_dict()
        with self._lock:
            self._writer.writerow([row[column] for column in OUTPUT_COLUMNS])
            self._handle.flush()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> "ResultWriter":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def prepare_resume(path: str, retry_failed: bool = False) -> Tuple[Set[str], int]:
    """Look at an existing output file before a run.

    Returns ``(done_urls, rewritten)``: the URLs that must not be scanned
    again, and how many rows were removed from the file (damaged rows and,
    with ``retry_failed``, rows of failed scans that will be retried). The
    file is rewritten atomically when rows are removed.
    """
    file = Path(path)
    if not file.exists() or file.stat().st_size == 0:
        return set(), 0
    header, rows, dropped = _read_output_rows(file)
    if header != OUTPUT_COLUMNS:
        raise OutputError(
            f"{path} exists but does not look like CSR Scanner output (different columns). "
            "Choose another --output file, or delete it to start over."
        )
    kept = rows
    if retry_failed:
        kept = [row for row in rows if row.get("status") != ProcessingStatus.FAILED.value]
    removed = dropped + (len(rows) - len(kept))
    if removed:
        fd, temp_name = tempfile.mkstemp(dir=str(file.parent), prefix=file.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(OUTPUT_COLUMNS)
                for row in kept:
                    writer.writerow([row.get(column, "") for column in OUTPUT_COLUMNS])
            os.replace(temp_name, file)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    return {row["url"] for row in kept}, removed


# -- running -----------------------------------------------------------------


def _failure(url: str, exc: BaseException) -> ProcessingResult:
    return ProcessingResult(
        url=url,
        final_url=url,
        rendering_type=RenderingType.NOT_ACCESSIBLE.value,
        status=ProcessingStatus.FAILED.value,
        processing_time_sec=0.0,
        timestamp=datetime.now().astimezone().isoformat(timespec="seconds"),
        error_category=ErrorCategory.UNKNOWN_ERROR.value,
        error_message=f"{type(exc).__name__}: {exc}",
        reasons=[f"unexpected error: {type(exc).__name__}: {exc}"],
    )


class BatchSummary:
    """What a batch run did."""

    def __init__(self) -> None:
        self.stats = ProcessingStats(start_time=datetime.now())
        #: URLs found in the input (unique).
        self.total_input = 0
        #: URLs skipped because the output file already had them.
        self.already_done = 0
        #: Rows removed from the output file before resuming.
        self.rows_removed = 0
        #: True if the run was stopped before every URL was scanned.
        self.interrupted = False


def run_batch(
    urls: Iterable[str],
    output: str,
    config: Optional[DetectorConfig] = None,
    *,
    resume: bool = True,
    retry_failed: bool = False,
    on_result: Optional[Callable[[ProcessingResult], None]] = None,
    on_start: Optional[Callable[[int, int], None]] = None,
    scanner: Optional[Scanner] = None,
    stop_event: Optional[threading.Event] = None,
) -> BatchSummary:
    """Scan ``urls`` and append one row per URL to the CSV file ``output``.

    With ``resume`` (the default) URLs that already have a row in ``output``
    are skipped, so a run that was interrupted continues where it stopped.
    ``retry_failed`` scans URLs again whose earlier row has status ``Failed``.
    Rows are written in completion order, not input order.

    ``on_start(total, already_done)`` is called once the work is known and
    ``on_result(result)`` after every URL. Setting ``stop_event`` stops
    submitting new URLs; scans in progress finish and are saved.
    """
    config = config or DetectorConfig()
    summary = BatchSummary()
    unique_urls = list(unique(urls))
    summary.total_input = len(unique_urls)

    if resume:
        done, summary.rows_removed = prepare_resume(output, retry_failed)
    else:
        done = set()
    pending = [url for url in unique_urls if url not in done]
    summary.already_done = summary.total_input - len(pending)
    summary.stats.total_urls = len(pending)
    if on_start is not None:
        on_start(len(pending), summary.already_done)

    own_scanner = scanner is None
    scanner = scanner or Scanner(config)
    window = max(config.max_workers * 4, 8)
    futures: Dict[Future, str] = {}
    next_index = 0

    try:
        with ResultWriter(output).open(append=resume) as writer:
            if not pending:
                return summary
            scanner.start()  # fail fast if the browser is missing
            executor = ThreadPoolExecutor(
                max_workers=config.max_workers, thread_name_prefix="csr-scan"
            )

            def collect(future: Future) -> None:
                url = futures.pop(future)
                try:
                    result = future.result()
                except BrowserNotAvailableError:
                    raise
                except Exception as exc:  # a bug in the scanner must not lose the batch
                    logger.exception("Unexpected error while scanning %s", url)
                    result = _failure(url, exc)
                writer.write(result)
                summary.stats.add_result(result)
                if on_result is not None:
                    on_result(result)

            try:
                while next_index < len(pending) or futures:
                    stopping = stop_event is not None and stop_event.is_set()
                    while not stopping and next_index < len(pending) and len(futures) < window:
                        url = pending[next_index]
                        next_index += 1
                        futures[executor.submit(scanner.scan, url)] = url
                    if not futures:
                        break
                    finished, _ = wait(list(futures), timeout=0.5, return_when=FIRST_COMPLETED)
                    for future in finished:
                        collect(future)
            except KeyboardInterrupt:
                summary.interrupted = True
                logger.warning("Interrupted; finishing the scans in progress...")
                for future in list(futures):
                    future.cancel()
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
                # Save whatever finished while shutting down.
                for future in [f for f in futures if f.done() and not f.cancelled()]:
                    collect(future)
    finally:
        summary.stats.end_time = datetime.now()
        if own_scanner:
            scanner.close()
    if next_index < len(pending):
        summary.interrupted = True
    return summary
