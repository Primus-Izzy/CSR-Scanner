"""The command line: arguments, output, exit codes, interruption and resume."""

from __future__ import annotations

import csv
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from csr_scanner import __version__
from csr_scanner.cli import build_parser, config_from_args, main

FAST = ["--delay", "0", "--retries", "0", "--http-timeout", "3", "--js-wait", "3"]
if os.environ.get("CSR_SCANNER_BROWSER_PATH"):  # a browser Playwright did not install
    FAST += ["--browser-path", os.environ["CSR_SCANNER_BROWSER_PATH"]]


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def run_cli(*args, **kwargs):
    return subprocess.run(
        [sys.executable, "-m", "csr_scanner", *args], capture_output=True, text=True, timeout=120, **kwargs
    )


def test_defaults_are_polite():
    config = config_from_args(build_parser().parse_args(["https://example.com"]))
    assert config.politeness.respect_robots is True
    assert config.politeness.delay >= 1.0


def test_options_reach_the_config():
    args = build_parser().parse_args(
        ["x.csv", "-w", "7", "--retries", "5", "--delay", "2.5", "--ignore-robots", "--insecure",
         "--browser-path", "/b", "--load-images"]
    )
    config = config_from_args(args)
    assert config.max_workers == 7 and config.retry.max_retries == 5
    assert config.politeness.delay == 2.5 and config.politeness.respect_robots is False
    assert config.browser.ignore_https_errors and config.browser.executable_path == "/b"
    assert config.browser.disable_images is False


def test_version_and_help():
    out = run_cli("--version")
    assert out.returncode == 0 and __version__ in out.stdout
    out = run_cli("--help")
    assert out.returncode == 0 and "--ignore-robots" in out.stdout


def test_invalid_options_are_rejected():
    assert run_cli("x.csv", "--workers", "0").returncode == 2
    assert run_cli("x.csv", "--delay", "-1").returncode == 2


def test_missing_input_file(tmp_path, capsys):
    assert main([str(tmp_path / "nope.csv"), "--quiet"]) == 2
    assert "not found" in capsys.readouterr().err


def test_empty_input_file(tmp_path, capsys):
    path = tmp_path / "empty.csv"
    path.write_text("url\n")
    assert main([str(path), "--quiet"]) == 2
    assert "no URLs" in capsys.readouterr().err


def test_urls_and_files_cannot_be_mixed(tmp_path):
    path = tmp_path / "in.csv"
    path.write_text("url\nhttp://a.test\n")
    with pytest.raises(SystemExit):
        main([str(path), "http://b.test"])


@pytest.mark.browser
class TestWithBrowser:
    def test_single_url_text_output(self, site, browser, capsys):
        assert main([site.url("/next/"), *FAST]) == 0
        out = capsys.readouterr().out
        assert "verdict:    Hybrid" in out and "Next.js" in out and "__NEXT_DATA__" in out

    def test_json_output_has_the_csv_columns(self, site, browser, capsys):
        main([site.url("/react/"), site.url("/ssr/"), "--json", *FAST])
        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert [row["rendering_type"] for row in lines] == ["Client-Side Rendered", "Server-Side Rendered"]
        assert lines[0]["frameworks"] == "React"

    def test_failing_url_gives_exit_code_1(self, site, browser, capsys):
        assert main([site.url("/status/404"), *FAST]) == 1
        assert "HTTPError" in capsys.readouterr().out

    def test_file_batch_writes_default_output_next_to_input(self, tmp_path, site, browser, capsys):
        path = tmp_path / "sites.csv"
        path.write_text("url\n" + "\n".join(site.url(p) for p in ["/ssr/", "/react/", "/vue/"]) + "\n")
        assert main([str(path), "--quiet", "-w", "3", *FAST]) == 0
        rows = read_rows(tmp_path / "sites_results.csv")
        assert sorted(r["rendering_type"] for r in rows) == [
            "Client-Side Rendered", "Client-Side Rendered", "Server-Side Rendered"]

    def test_xlsx_input(self, tmp_path, site, browser):
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.append(["Website"])
        workbook.active.append([site.url("/ssr/")])
        workbook.active.append([site.url("/angular/")])
        path = tmp_path / "sites.xlsx"
        workbook.save(path)
        out = tmp_path / "out.csv"
        assert main([str(path), "-o", str(out), "--quiet", *FAST]) == 0
        assert {r["frameworks"] for r in read_rows(out)} == {"", "Angular"}

    def test_urls_with_output_option(self, tmp_path, site, browser):
        out = tmp_path / "out.csv"
        assert main([site.url("/ssr/"), "-o", str(out), "--quiet", *FAST]) == 0
        assert len(read_rows(out)) == 1

    def test_rerun_resumes_instead_of_scanning_again(self, tmp_path, site, browser, capsys):
        path = tmp_path / "sites.csv"
        path.write_text("url\n" + site.url("/ssr/") + "\n")
        main([str(path), "--quiet", *FAST])
        site.requests.clear()
        main([str(path), *FAST])
        assert "already in" in capsys.readouterr().err
        assert not site.hits("/ssr/")
        assert len(read_rows(tmp_path / "sites_results.csv")) == 1

    def test_missing_browser_is_a_clear_error(self, tmp_path, site, capsys):
        code = main([site.url("/ssr/"), *FAST, "--browser-path", str(tmp_path / "no-browser")])
        assert code == 1
        assert "Could not start Chromium" in capsys.readouterr().err


def _wait_for_rows(path, minimum, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if len(read_rows(path)) >= minimum:
                return
        except OSError:
            pass
        time.sleep(0.2)
    raise AssertionError(f"fewer than {minimum} rows after {timeout}s")


@pytest.mark.browser
@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX signals")
class TestInterruptedRuns:
    def make_input(self, tmp_path, site, count=24):
        path = tmp_path / "sites.csv"
        path.write_text("url\n" + "\n".join(site.url(f"/slow?s=1&n={i}") for i in range(count)) + "\n")
        return path, tmp_path / "out.csv"

    def args(self, path, out):
        return [sys.executable, "-m", "csr_scanner", str(path), "-o", str(out), "--quiet", "-w", "4",
                "--ignore-robots", *FAST]

    def test_ctrl_c_saves_progress_and_a_second_run_finishes(self, tmp_path, site, browser):
        path, out = self.make_input(tmp_path, site)
        process = subprocess.Popen(self.args(path, out), stderr=subprocess.PIPE, text=True)
        _wait_for_rows(out, 4)
        process.send_signal(signal.SIGINT)
        _, err = process.communicate(timeout=60)
        assert process.returncode == 130, err
        partial = read_rows(out)
        assert 4 <= len(partial) < 24

        rerun = subprocess.run(self.args(path, out), capture_output=True, text=True, timeout=120)
        assert rerun.returncode == 0, rerun.stderr
        urls = [r["url"] for r in read_rows(out)]
        assert len(urls) == 24 and len(set(urls)) == 24, "every URL exactly once"
        assert all(r["status"] == "Success" for r in read_rows(out))

    def test_killed_process_can_be_resumed(self, tmp_path, site, browser):
        path, out = self.make_input(tmp_path, site)
        process = subprocess.Popen(self.args(path, out), stderr=subprocess.DEVNULL)
        _wait_for_rows(out, 4)
        process.kill()  # no chance to clean up
        process.wait()
        rerun = subprocess.run(self.args(path, out), capture_output=True, text=True, timeout=120)
        assert rerun.returncode == 0, rerun.stderr
        rows = read_rows(out)
        assert len({r["url"] for r in rows}) == 24 == len(rows)
