"""The integration tests. They need a private session bus: they would use the user's own bus otherwise.

make test-integration starts one with dbus-run-session and sets TOKENOIA_ITEST_BUS=1 inside it. Without that marker
the package refuses to load, so a run started any other way fails at once, before any test touches a bus.
"""
import os

if os.environ.get("TOKENOIA_ITEST_BUS") != "1":
    raise ImportError("The integration tests need a private session bus: run them with make test-integration, which "
                      "starts one with dbus-run-session and sets TOKENOIA_ITEST_BUS=1 inside it.")
