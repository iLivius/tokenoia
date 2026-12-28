"""Tokenoia: Claude Code and Codex usage on the Linux desktop."""

# The one version, written by hand. pyproject.toml and the Plasma widget's metadata.json repeat it (tests/test_version).
__version__ = "0.1.0"
APP_ID = "io.github.tokenoia"


def full_version() -> str:
    """__version__, with what the install wrote in tokenoia/_build.py: the commit it came from, when git could tell it,
    or deb in the .deb package."""
    try:
        from tokenoia._build import COMMIT
    except ImportError:
        return __version__
    return f"{__version__} ({COMMIT})"
