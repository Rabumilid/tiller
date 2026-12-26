"""What the scripts that save evidence have in common."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
TRACES = ROOT / "traces"


def git(*words: str) -> str:
    return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def commit() -> str:
    """The commit that is checked out, with "-dirty" when code differs from it. Saved results and texts are not code."""
    changed = git("status", "--porcelain", "--untracked-files=no", "--", ".", ":!traces", ":!*.md")
    return git("rev-parse", "--short", "HEAD") + ("-dirty" if changed else "")


def save(file: Path, value) -> Path:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(value, indent=1, default=str, ensure_ascii=False) + "\n")
    print(f"saved: {file.relative_to(ROOT)}")
    return file


def save_lines(file: Path, rows: list[dict]) -> None:
    """One JSON object per line, which is easy to search."""
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("".join(json.dumps(row, default=str, ensure_ascii=False) + "\n" for row in rows))
