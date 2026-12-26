"""Runs all tests and saves the result in traces/tests/, so that "all tests pass" has a file behind it.

uv run python -m scripts.testrun        # about three minutes
"""

import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from scripts.saved import ROOT, TRACES, commit, save

WORKERS = min(14, os.cpu_count() or 4)  # each holds a few of the 100 connections that Postgres allows


def main():
    began, version = time.monotonic(), commit()
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-n", str(WORKERS), f"--junitxml={report}"]
        done = subprocess.run(command, cwd=ROOT)
        cases = list(ElementTree.parse(report).iter("testcase"))
    ends = {
        f"{case.get('classname')}::{case.get('name')}": next(
            (kind for kind in ("failure", "error", "skipped") if case.find(kind) is not None), "passed"
        )
        for case in cases
    }
    files = Counter(name.split("::")[0] for name in ends)
    save(
        TRACES / "tests" / "latest.json",
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": version,
            "seconds": round(time.monotonic() - began),
            "workers": WORKERS,
            "tests": len(ends),
            "ended": dict(Counter(ends.values())),
            "by_file": dict(sorted(files.items())),
            "not_passed": [name for name, end in ends.items() if end != "passed"],
        },
    )
    sys.exit(done.returncode)


if __name__ == "__main__":
    main()
