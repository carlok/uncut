__version__ = "0.1.0"  # the one place the version lives; pyproject.toml and `uncut --version` read it

from .core import analyze, render, verify, report  # noqa: F401
