"""Path helpers that behave the same on every supported Python version."""

from pathlib import Path


def is_within(path: Path, root: Path) -> bool:
    """Test lexical containment, including equality, without Path.is_relative_to (Python 3.8)."""
    return path == root or root in path.parents
