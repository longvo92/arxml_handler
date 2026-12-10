"""Core modules are vendored into CodeGen Studio, which supports Python 3.8."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = re.compile(r"\.(is_relative_to|removeprefix|removesuffix)\(")
SKIPPED_DIRS = {"tests", "build", "dist", ".git", ".venv", "venv", "__pycache__"}


def test_core_modules_avoid_python_39_only_apis():
    offenders = []
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT)
        parents = relative.parts[:-1]
        if SKIPPED_DIRS.intersection(parents) or any(part.startswith(".") for part in parents):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if FORBIDDEN.search(line):
                offenders.append(f"{relative.as_posix()}:{number}: {line.strip()}")
    assert not offenders, (
        "Python 3.9-only API in a core module. CodeGen Studio vendors these files and runs on "
        "Python 3.8: use paths.is_within instead of Path.is_relative_to and slicing instead of "
        "str.removeprefix/removesuffix.\n" + "\n".join(offenders)
    )
