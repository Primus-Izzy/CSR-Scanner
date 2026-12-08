"""Batch processing: input formats, output columns, workers, retries, resume."""

from __future__ import annotations

import csv
import threading
import time
from datetime import datetime

import pytest
from conftest import fast_config

from csr_scanner.batch import (
    InputError,
    OutputError,
    prepare_resume,
    read_urls,
    run_batch,
    unique,
)
from csr_scanner.models import OUTPUT_COLUMNS, ProcessingResult


class FakeScanner:
    """Stands in for Scanner so that batch logic is tested without a browser."""

    def __init__(self, delay=0.0, fail=()):
        self.delay = delay
        self.fail = set(fail)
        self.calls = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def start(self):
        return self

    def close(self):
        pass

    def scan(self, url):
        with self._lock:
            self.calls.append(url)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(self.delay)
        finally:
            with self._lock:
                self.active -= 1
        failed = url in self.fail
        return ProcessingResult(
            url=url,
            final_url=url,
            rendering_type="Not Accessible" if failed else "Server-Side Rendered",
            status="Failed" if failed else "Success",
            processing_time_sec=self.delay,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            error_category="HTTPError" if failed else None,
            error_message="boom" if failed else None,
        )


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


# -- input -------------------------------------------------------------------------------


class TestReadUrls:
    def test_csv_with_url_column_among_others(self, tmp_path):
        path = tmp_path / "in.csv"
        path.write_text("id,URL,note\n1,https://a.test,x\n2,b.test,y\n3,,z\n", encoding="utf-8")
        assert list(read_urls(str(path))) == ["https://a.test", "b.test"]

    def test_csv_without_header_uses_first_column(self, tmp_path):
        path = tmp_path / "in.csv"
        path.write_text("https://a.test,1\nhttps://b.test,2\n")
        assert list(read_urls(str(path))) == ["https://a.test", "https://b.test"]

    def test_csv_header_not_named_url_is_skipped(self, tmp_path):
        path = tmp_path / "in.csv"
        path.write_text("Site\nhttps://a.test\n")
        assert list(read_urls(str(path))) == ["https://a.test"]

    def test_bom_and_semicolons(self, tmp_path):
        path = tmp_path / "in.csv"
        path.write_bytes("﻿name;url\nA;https://a.test\nB;https://b.test\n".encode("utf-8"))
        assert list(read_urls(str(path))) == ["https://a.test", "https://b.test"]

    def test_named_column(self, tmp_path):
        path = tmp_path / "in.csv"
        path.write_text("home,other\nhttps://a.test,https://wrong.test\n")
        assert list(read_urls(str(path), column="home")) == ["https://a.test"]
        with pytest.raises(InputError, match="column 'nope' not found"):
            list(read_urls(str(path), column="nope"))

    def test_xlsx(self, tmp_path):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["name", "Website"])
        sheet.append(["A", "https://a.test"])
        sheet.append(["B", None])
        sheet.append(["C", "c.test"])
        path = tmp_path / "in.xlsx"
        workbook.save(path)
        assert list(read_urls(str(path))) == ["https://a.test", "c.test"]

    def test_xlsx_without_header(self, tmp_path):
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.append(["https://a.test"])
        workbook.active.append(["https://b.test"])
        path = tmp_path / "in.xlsx"
        workbook.save(path)
        assert list(read_urls(str(path))) == ["https://a.test", "https://b.test"]

    def test_text_file_ignores_blank_lines_and_comments(self, tmp_path):
        path = tmp_path / "in.txt"
        path.write_text("# my sites\nhttps://a.test\n\nhttps://b.test\n")
        assert list(read_urls(str(path))) == ["https://a.test", "https://b.test"]

    def test_missing_and_unsupported_files(self, tmp_path):
        with pytest.raises(InputError, match="not found"):
            read_urls(str(tmp_path / "missing.csv"))
        old = tmp_path / "in.xls"
        old.write_bytes(b"x")
        with pytest.raises(InputError, match="xlsx"):
            read_urls(str(old))

    def test_corrupt_xlsx(self, tmp_path):
        path = tmp_path / "in.xlsx"
        path.write_bytes(b"not a zip file")
        with pytest.raises(InputError):
            list(read_urls(str(path)))

    def test_empty_file(self, tmp_path):
        path = tmp_path / "in.csv"
        path.write_text("")
        assert list(read_urls(str(path))) == []

    def test_unique_keeps_first_occurrence(self):
        assert list(unique(["a", "b", "a", "c", "b"])) == ["a", "b", "c"]


# -- output and resume ------------------------------------------------------------------------


class TestRunBatch:
    def test_writes_header_and_one_row_per_unique_url(self, tmp_path):
        out = str(tmp_path / "out.csv")
        urls = [f"http://h{i}.test/" for i in range(20)] + ["http://h0.test/"]
        summary = run_batch(urls, out, fast_config(), scanner=FakeScanner())
        rows = read_rows(out)
        assert list(rows[0]) == OUTPUT_COLUMNS
        assert sorted(r["url"] for r in rows) == sorted(set(urls))
        assert summary.stats.processed_urls == 20 and summary.total_input == 20

    def test_resume_skips_finished_urls(self, tmp_path):
        out = str(tmp_path / "out.csv")
        urls = [f"http://h{i}.test/" for i in range(40)]
        stop = threading.Event()
        first = FakeScanner(delay=0.05)
        config = fast_config()
        config.max_workers = 1
        seen = []

        def on_result(result):
            seen.append(result.url)
            if len(seen) == 4:
                stop.set()

        summary = run_batch(urls, out, config, scanner=first, on_result=on_result, stop_event=stop)
        assert summary.interrupted
        done = {r["url"] for r in read_rows(out)}
        assert 4 <= len(done) < 40

        second = FakeScanner()
        summary = run_batch(urls, out, config, scanner=second)
        assert not summary.interrupted
        assert set(second.calls) == set(urls) - done
        assert summary.already_done == len(done)
        rows = read_rows(out)
        assert sorted(r["url"] for r in rows) == sorted(urls), "every URL exactly once"

    def test_resume_with_everything_done_scans_nothing(self, tmp_path):
        out = str(tmp_path / "out.csv")
        urls = ["http://a.test/", "http://b.test/"]
        run_batch(urls, out, fast_config(), scanner=FakeScanner())
        again = FakeScanner()
        summary = run_batch(urls, out, fast_config(), scanner=again)
        assert again.calls == [] and summary.stats.processed_urls == 0
        assert len(read_rows(out)) == 2

    def test_no_resume_overwrites(self, tmp_path):
        out = str(tmp_path / "out.csv")
        run_batch(["http://a.test/", "http://b.test/"], out, fast_config(), scanner=FakeScanner())
        run_batch(["http://c.test/"], out, fast_config(), resume=False, scanner=FakeScanner())
        assert [r["url"] for r in read_rows(out)] == ["http://c.test/"]

    def test_damaged_last_row_is_dropped_and_rescanned(self, tmp_path):
        out = tmp_path / "out.csv"
        urls = ["http://a.test/", "http://b.test/", "http://c.test/"]
        run_batch(urls, str(out), fast_config(), scanner=FakeScanner())
        text = out.read_text(encoding="utf-8")
        out.write_text(text[: text.rstrip().rfind(",") - 5], encoding="utf-8")  # cut the last row
        done, removed = prepare_resume(str(out))
        assert removed == 1 and len(done) == 2
        scanner = FakeScanner()
        run_batch(urls, str(out), fast_config(), scanner=scanner)
        assert len(scanner.calls) == 1
        assert sorted(r["url"] for r in read_rows(out)) == sorted(urls)

    def test_unterminated_quote_at_end_of_file(self, tmp_path):
        out = tmp_path / "out.csv"
        run_batch(["http://a.test/"], str(out), fast_config(), scanner=FakeScanner())
        with open(out, "a", encoding="utf-8") as handle:
            handle.write('http://b.test/,"unterminated')
        done, removed = prepare_resume(str(out))
        assert done == {"http://a.test/"} and removed >= 1
        assert len(read_rows(out)) == 1

    def test_retry_failed_scans_failed_urls_again(self, tmp_path):
        out = str(tmp_path / "out.csv")
        urls = ["http://ok.test/", "http://bad.test/"]
        run_batch(urls, out, fast_config(), scanner=FakeScanner(fail={"http://bad.test/"}))
        # Without --retry-failed the failure stays.
        plain = FakeScanner()
        run_batch(urls, out, fast_config(), scanner=plain)
        assert plain.calls == []
        retry = FakeScanner()
        run_batch(urls, out, fast_config(), retry_failed=True, scanner=retry)
        assert retry.calls == ["http://bad.test/"]
        rows = {r["url"]: r for r in read_rows(out)}
        assert rows["http://bad.test/"]["status"] == "Success" and len(rows) == 2

    def test_foreign_csv_is_never_overwritten(self, tmp_path):
        out = tmp_path / "precious.csv"
        out.write_text("name,email\nAda,ada@example.org\n")
        with pytest.raises(OutputError):
            run_batch(["http://a.test/"], str(out), fast_config(), scanner=FakeScanner())
        assert out.read_text() == "name,email\nAda,ada@example.org\n"

    def test_worker_count_limits_concurrency(self, tmp_path):
        for workers in (1, 3):
            config = fast_config()
            config.max_workers = workers
            scanner = FakeScanner(delay=0.05)
            run_batch([f"http://h{i}.test/" for i in range(12)], str(tmp_path / f"w{workers}.csv"),
                      config, scanner=scanner)
            assert scanner.max_active == workers

    def test_unexpected_scanner_exception_becomes_a_failed_row(self, tmp_path):
        class Exploding(FakeScanner):
            def scan(self, url):
                if "bad" in url:
                    raise RuntimeError("bug")
                return super().scan(url)

        out = str(tmp_path / "out.csv")
        run_batch(["http://good.test/", "http://bad.test/"], out, fast_config(), scanner=Exploding())
        rows = {r["url"]: r for r in read_rows(out)}
        assert rows["http://bad.test/"]["status"] == "Failed"
        assert "RuntimeError" in rows["http://bad.test/"]["error_message"]
        assert rows["http://good.test/"]["status"] == "Success"

    def test_thousands_of_urls_stay_bounded(self, tmp_path):
        out = str(tmp_path / "many.csv")
        urls = (f"http://h{i}.test/" for i in range(5000))  # a generator: nothing is pre-built
        config = fast_config()
        config.max_workers = 8
        summary = run_batch(urls, out, config, scanner=FakeScanner())
        assert summary.stats.processed_urls == 5000
        assert len(read_rows(out)) == 5000


# -- with the real scanner --------------------------------------------------------------------------


@pytest.mark.browser
class TestRealBatch:
    def test_batch_over_fixture_pages(self, tmp_path, site, browser):
        from csr_scanner import Scanner

        out = str(tmp_path / "real.csv")
        paths = ["/ssr/", "/react/", "/next/", "/status/404", "/partial/", "/cookie-wall/"]
        config = fast_config()
        with Scanner(config, browser=browser) as scanner:
            summary = run_batch([site.url(p) for p in paths], out, config, scanner=scanner)
        rows = {r["url"].replace(site.url(""), ""): r for r in read_rows(out)}
        assert rows["/ssr/"]["rendering_type"] == "Server-Side Rendered"
        assert rows["/react/"]["rendering_type"] == "Client-Side Rendered"
        assert rows["/react/"]["frameworks"] == "React"
        assert rows["/next/"]["rendering_type"] == "Hybrid"
        assert rows["/partial/"]["rendering_type"] == "Hybrid"
        assert rows["/status/404"]["http_status_code"] == "404"
        assert summary.stats.not_accessible_count == 1

    def test_retry_recovers_from_a_temporary_503(self, make_scanner, site):
        scanner = make_scanner()
        scanner.config.retry.max_retries = 2
        scanner.retry.config.max_retries = 2
        result = scanner.scan(site.url("/flaky?key=recover&fail=1"))
        assert result.status == "Success" and result.retry_count == 1

    def test_no_retry_when_retries_are_off(self, make_scanner, site):
        scanner = make_scanner()
        result = scanner.scan(site.url("/flaky?key=noretry&fail=1"))
        assert result.status == "Failed" and result.http_status_code == 503 and result.retry_count == 0

    def test_retry_gives_up_and_counts_attempts(self, make_scanner, site):
        scanner = make_scanner()
        scanner.retry.config.max_retries = 2
        result = scanner.scan(site.url("/flaky?key=giveup&fail=10"))
        assert result.status == "Failed" and result.retry_count == 2

    def test_retry_after_header_delays_the_retry(self, make_scanner, site):
        scanner = make_scanner()
        scanner.retry.config.max_retries = 1
        started = time.monotonic()
        result = scanner.scan(site.url("/throttled?key=ra"))
        assert result.status == "Success" and result.retry_count == 1
        assert time.monotonic() - started >= 1.0

    def test_client_errors_are_not_retried(self, make_scanner, site):
        scanner = make_scanner()
        scanner.retry.config.max_retries = 3
        site.requests.clear()
        result = scanner.scan(site.url("/status/404"))
        assert result.retry_count == 0 and len(site.hits("/status/404")) == 1

    def test_redirect_loop_and_non_html(self, scanner, site):
        loop = scanner.scan(site.url("/redirect-loop"))
        assert loop.status == "Failed" and "redirect" in loop.error_message
        pdf = scanner.scan(site.url("/file.pdf"))
        assert pdf.error_category == "UnsupportedContent"

    def test_dns_failure_is_categorised(self, scanner):
        result = scanner.scan("http://no-such-host.invalid/")
        assert result.status == "Failed"
        assert result.error_category == "DNSError"
        assert "no-such-host.invalid" in result.error_message

    def test_connection_refused(self, scanner):
        import socket

        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        result = scanner.scan(f"http://127.0.0.1:{port}/")
        assert result.status == "Failed" and result.error_category == "NetworkError"
        assert "refused" in result.error_message.lower() and str(port) in result.error_message
