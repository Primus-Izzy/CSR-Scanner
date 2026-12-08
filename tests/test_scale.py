"""Thousands of URLs: correct results and flat memory use.

Takes several minutes (about 7 for 3000 URLs on a laptop), so it only runs when
asked::

    CSR_SCANNER_SCALE_TEST=3000 python -m pytest tests/test_scale.py -s
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import time
from collections import Counter

import pytest

COUNT = int(os.environ.get("CSR_SCANNER_SCALE_TEST", "0") or 0)
pytestmark = [
    pytest.mark.browser,
    pytest.mark.slow,
    pytest.mark.skipif(not COUNT, reason="set CSR_SCANNER_SCALE_TEST=<number of URLs> to run"),
    pytest.mark.skipif(not os.path.exists("/proc/self/status"), reason="reads /proc"),
]

EXPECTED = ["Server-Side Rendered", "Client-Side Rendered", "Hybrid"]


def rss_kb(pid: int) -> int:
    with open(f"/proc/{pid}/status") as handle:
        for line in handle:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    return 0


def test_many_urls(tmp_path, site, browser):
    urls = tmp_path / "many.csv"
    urls.write_text("url\n" + "\n".join(site.url(f"/many/{i}") for i in range(COUNT)) + "\n")
    out = tmp_path / "many_results.csv"
    command = [sys.executable, "-m", "csr_scanner", str(urls), "-o", str(out), "--quiet", "-w", "5",
               "--delay", "0", "--ignore-robots", "--retries", "0"]
    if os.environ.get("CSR_SCANNER_BROWSER_PATH"):
        command += ["--browser-path", os.environ["CSR_SCANNER_BROWSER_PATH"]]
    process = subprocess.Popen(command)
    samples = []
    while process.poll() is None:
        time.sleep(5)
        try:
            samples.append(rss_kb(process.pid))
        except OSError:
            break
    assert process.returncode == 0

    with open(out, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == COUNT and len({r["url"] for r in rows}) == COUNT
    outcome = Counter(
        r["status"] == "Success"
        and r["rendering_type"] == EXPECTED[int(r["url"].rsplit("/", 1)[1]) % 3]
        for r in rows
    )
    assert outcome == {True: COUNT}

    quarter = max(1, len(samples) // 4)
    early, late = max(samples[:quarter]), max(samples[-quarter:])
    print(f"python RSS: early {early / 1024:.0f} MB, late {late / 1024:.0f} MB over {COUNT} URLs")
    assert late - early < 60 * 1024, "memory grew by more than 60 MB"
