"""tools/desktop_entry.py, which make install-user runs to write the desktop entry. Exec names the launcher by its full
path between double quotes, so GLib loads the entry whatever PATH holds; a path that can't be written there keeps the
bare name, with a warning. Also the template's own keys. GLib's load runs in a process of its own, whose PATH and XDG
folders the test sets, and the stand-in launcher is never run."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from gi.repository import GLib

from tokenoia import APP_ID

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / "tools" / "desktop_entry.py"
TEMPLATE = REPO / "data" / f"{APP_ID}.desktop"   # the window's app id names it: GNOME finds the app by that name
BARE = "Exec=tokenoia dashboard"
WARNING = "The launcher's path can't be written in a desktop entry; the app-grid entry needs ~/.local/bin on PATH."
NOTHING = "/nonexistent"   # a PATH on which nothing is found


def _load_tool():
    # tools/ is neither a package nor on sys.path, so the module is loaded from its file.
    spec = importlib.util.spec_from_file_location("desktop_entry", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


desktop_entry = _load_tool()

# Run as `python3 -I -c GIO_LOAD <entry>`: Exec as JSON when GLib loads the entry, else null. PyGObject has
# DesktopAppInfo in GioUnix (Gio's is deprecated), and answers its constructor's NULL with a TypeError.
GIO_LOAD = """import json, sys
from gi.repository import GioUnix
try:
    info = GioUnix.DesktopAppInfo.new_from_filename(sys.argv[1])
except TypeError:   # constructor returned NULL: GLib didn't load the entry
    info = None
print(json.dumps(None if info is None else info.get_commandline()))
"""


def gio_command_line(entry: Path, path: str) -> str | None:
    """Exec as GLib reads it from entry with PATH set to path, or None when GLib won't load the entry, as when it can't
    find the program (gdesktopappinfo.c, g_desktop_app_info_load_from_keyfile). GNOME then has no app for it. HOME and
    the XDG folders are entry's folder, so GLib reads none of the machine's own entries."""
    folder = str(entry.parent)
    env = {"PATH": path, "HOME": folder, "XDG_CONFIG_HOME": folder, "XDG_CONFIG_DIRS": folder, "XDG_DATA_HOME": folder,
           "XDG_DATA_DIRS": folder}
    result = subprocess.run([sys.executable, "-I", "-c", GIO_LOAD, str(entry)], env=env, capture_output=True,
                            text=True)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.template = TEMPLATE.read_text(encoding="utf-8")
        self.lines = self.template.split("\n")

    def test_a_plain_path_goes_between_double_quotes(self):
        entry, warning = desktop_entry.render(self.template, "/home/u/.local/bin/tokenoia")
        self.assertIsNone(warning)
        at = self.lines.index(BARE)
        self.assertEqual(entry.split("\n"),
                         [*self.lines[:at], 'Exec="/home/u/.local/bin/tokenoia" dashboard', *self.lines[at + 1:]])

    def test_each_unsafe_character_keeps_the_bare_name(self):
        # Between the quotes, `"`, backtick, `$` and `\` would need escaping and `%` would need `%%`, which GLib's load
        # check doesn't expand. The spec bars `=` from the program's path, and control characters from a string value.
        self.assertEqual(desktop_entry.UNSAFE, set('"`$\\%=') | {chr(c) for c in range(32)} | {"\x7f"})
        self.assertEqual(desktop_entry.WARNING, WARNING)
        for char in [*sorted(desktop_entry.UNSAFE), "\udcff"]:   # the last: a path that isn't UTF-8, as Python gets it
            with self.subTest(char=char):
                self.assertEqual(desktop_entry.render(self.template, f"/home/a{char}b/.local/bin/tokenoia"),
                                 (self.template, WARNING))

    def test_a_template_without_the_bare_exec_is_refused(self):
        with self.assertRaises(ValueError):
            desktop_entry.render(self.template.replace(BARE, "Exec=tokenoia status"), "/home/u/.local/bin/tokenoia")


class GioLoadTest(unittest.TestCase):
    def test_a_path_with_a_space_loads_with_nothing_on_path(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        launcher = tmp / "a home" / ".local" / "bin" / "tokenoia"   # a stand-in: GLib checks that it's executable
        launcher.parent.mkdir(parents=True)
        launcher.write_text("#!/bin/sh\nexit 1\n")
        launcher.chmod(0o755)
        entry, warning = desktop_entry.render(TEMPLATE.read_text(encoding="utf-8"), str(launcher))
        self.assertIsNone(warning, "the temporary folder's path can't be written in a desktop entry")
        rendered = tmp / f"{APP_ID}.desktop"
        rendered.write_text(entry, encoding="utf-8")
        command = gio_command_line(rendered, NOTHING)
        self.assertEqual(command, f'"{launcher}" dashboard')
        # GLib splits Exec so at the load and again at launch: the path is one argument.
        self.assertEqual(GLib.shell_parse_argv(command)[1], [str(launcher), "dashboard"])
        # The bare name, by contrast, loads only with the launcher's folder on PATH.
        bare = tmp / "bare" / f"{APP_ID}.desktop"
        bare.parent.mkdir()
        bare.write_bytes(TEMPLATE.read_bytes())
        self.assertIsNone(gio_command_line(bare, NOTHING))
        self.assertEqual(gio_command_line(bare, str(launcher.parent)), "tokenoia dashboard")


class MainTest(unittest.TestCase):
    """The tool as make install-user runs it: the entry on stdout, byte for byte, and the warning on stderr."""

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True)

    def test_writes_the_entry(self):
        launcher = "/home/u/a home/.local/bin/tokenoia"
        entry, _ = desktop_entry.render(TEMPLATE.read_text(encoding="utf-8"), launcher)
        result = self.run_tool(str(TEMPLATE), launcher)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, entry.encode(), b""))

    def test_warns_and_writes_the_template_as_it_is(self):
        # The install goes on: the entry works once ~/.local/bin is on PATH.
        result = self.run_tool(str(TEMPLATE), "/home/u/100%/.local/bin/tokenoia")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, TEMPLATE.read_bytes(), WARNING.encode() + b"\n"))

    def test_usage(self):
        result = self.run_tool(str(TEMPLATE))
        self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.assertTrue(result.stderr.startswith(b"usage: "), result.stderr)


class TemplateTest(unittest.TestCase):
    def test_the_dashboard_from_the_app_grid(self):
        data = TEMPLATE.read_text(encoding="utf-8")
        keys = GLib.KeyFile()
        keys.load_from_data(data, len(data.encode()), GLib.KeyFileFlags.NONE)
        group = "Desktop Entry"
        self.assertEqual(data.split("\n").count(BARE), 1)   # the one line render replaces
        self.assertEqual(keys.get_string(group, "Exec"), "tokenoia dashboard")
        self.assertEqual(keys.get_string(group, "Icon"), APP_ID)   # also the notifications' app_icon
        # GNOME passes an activation token, which the window needs to take focus, only to an entry with StartupNotify.
        self.assertTrue(keys.get_boolean(group, "StartupNotify"))
        self.assertTrue(keys.get_boolean(group, "SingleMainWindow"))
        # Shown in the app grid, and started through Exec: the dashboard isn't D-Bus activated.
        names = keys.get_keys(group)[0]
        self.assertNotIn("NoDisplay", names)
        self.assertNotIn("DBusActivatable", names)


if __name__ == "__main__":
    unittest.main()
