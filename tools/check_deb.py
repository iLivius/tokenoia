"""Try the .deb package on a system that nobody needs: install it with apt, run it, update it, remove it and purge it.

TOKENOIA_THROWAWAY_SYSTEM=1 python3 tools/check_deb.py PACKAGE.deb runs every step as root and checks what it did. It
adds an account, installs and removes packages, and moves files of the system's out of its way, so it refuses to start
without that variable, and wherever systemd runs, as on any real computer. CI runs it in its Ubuntu container.

A container has no systemd to restart or stop a service. So a stand-in for systemctl, with two accounts logged in,
writes down what the package's scripts ask of it while they run.
"""
import hashlib
import io
import os
import pwd
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ACCOUNT = "tester"   # an ordinary account, made for this check
UNIT = Path("/usr/lib/systemd/user/tokenoia.service")
ENTRY = "/usr/share/applications/io.github.tokenoia.desktop"
CODE = Path("/usr/share/tokenoia/tokenoia")
# The command, and what dh_python3 adds to compile the code again for a new Python.
PROGRAMS = {"/usr/bin/tokenoia", "/usr/share/python3/runtime.d/tokenoia.rtupdate"}
FILES = {*PROGRAMS, str(UNIT), ENTRY, str(CODE / "cli.py"),
         "/usr/share/plasma/plasmoids/io.github.tokenoia/metadata.json",
         "/usr/share/gnome-shell/extensions/tokenoia@ilivius.github.io/metadata.json",
         "/usr/share/man/man1/tokenoia.1.gz", "/usr/share/doc/tokenoia/copyright",
         "/usr/share/doc/tokenoia/changelog.gz"}
# Ubuntu's container image tells dpkg to leave these folders out.
LEFT_OUT = ("/usr/share/doc/", "/usr/share/man/")
# No provider is read and no notification sent: the service only has to start, answer and stop.
CONFIG = 'mute_notifications = true\n[claude]\nbinary = "/bin/false"\n[codex]\nbinary = "/bin/false"\n'
SYSTEMCTL = """#!/bin/sh
echo "$*" >> "{calls}"
case "$*" in
    *--version*) echo "systemd 259 (259)";;
    *list-units*) echo "user@1000.service loaded active running User Manager for UID 1000"
                  echo "user@1001.service loaded active running User Manager for UID 1001";;
esac
"""


def check(ok: object, what: str, seen: object = "") -> None:
    if not ok:
        sys.exit(f"FAILED  {what}\n{seen}")
    print(f"ok      {what}", flush=True)


def run(*command: str | Path, **options) -> str:
    """Run command and return what it printed; end the check when it fails."""
    done = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options)
    if done.returncode != 0:
        sys.exit(f"FAILED  {' '.join(map(str, command))} exited with {done.returncode}\n{done.stdout}")
    return done.stdout


def apt(action: str, *arguments: str | Path, stand_in: Path | None = None) -> str:
    path = f"{stand_in}:" if stand_in else ""
    return run("apt-get", "-y", "-o", f"DPkg::Path={path}/usr/sbin:/usr/bin:/sbin:/bin", action, *arguments)


def named_tokenoia(*left_out: Path) -> set[str]:
    """Every path on the system with tokenoia in its name, outside the folders left out."""
    skip, found = {"/proc", "/sys", "/dev", *map(str, left_out)}, set()
    for folder, folders, files in os.walk("/"):
        folders[:] = [name for name in folders if os.path.join(folder, name) not in skip]
        found.update(os.path.join(folder, name) for name in folders + files if "tokenoia" in name.lower())
    return found


def packed_files(package: Path) -> dict[str, tarfile.TarInfo]:
    """The package's files and folders, by the path they get."""
    data = subprocess.run(["dpkg-deb", "--fsys-tarfile", package], check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return {member.name.removeprefix("."): member for member in archive}


def newer(package: Path, folder: Path) -> Path:
    """The same package again with a higher version. Its command says that it is the update."""
    tree, new = folder / "newer", folder / "newer.deb"
    run("dpkg-deb", "--raw-extract", package, tree)
    control = tree / "DEBIAN" / "control"
    control.write_text(re.sub(r"(?m)^(Version: .*)$", r"\1+update", control.read_text()))
    Path(f"{tree}{CODE}/_build.py").write_text('COMMIT = "deb-update"\n')
    run("dpkg-deb", "--root-owner-group", "--build", tree, new)
    return new


class Account:
    """The ordinary account: its folders, and commands run in it."""

    def __init__(self, runtime: Path) -> None:
        run("useradd", "--create-home", "--shell", "/bin/sh", ACCOUNT)
        self.home = Path(pwd.getpwnam(ACCOUNT).pw_dir)
        self.env = {"HOME": str(self.home), "USER": ACCOUNT, "LOGNAME": ACCOUNT, "LANG": "C.UTF-8",
                    "PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(runtime)}
        self.options = {"user": ACCOUNT, "group": ACCOUNT, "extra_groups": [], "cwd": self.home, "env": self.env}
        config = self.home / ".config" / "tokenoia"
        run("mkdir", "-p", config, **self.options)
        (config / "config.toml").write_text(CONFIG)
        runtime.mkdir(mode=0o700)
        os.chown(runtime, pwd.getpwnam(ACCOUNT).pw_uid, pwd.getpwnam(ACCOUNT).pw_gid)

    def files(self) -> dict[str, str]:
        """Each file in the home folder, with a digest of what is in it."""
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(self.home.rglob("*")) if path.is_file()}

    def run_service(self) -> None:
        """Run the unit's command on a session bus of its own, ask it for the limits, and stop it as systemd would."""
        command = re.search(r"(?m)^ExecStart=(.*)$", UNIT.read_text()).group(1).split()
        pipes = {"text": True, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
        with subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--nopidfile", "--print-address"],
                              **self.options, **pipes) as bus:
            self.env["DBUS_SESSION_BUS_ADDRESS"] = bus.stdout.readline().strip()
            with subprocess.Popen(command, **self.options, **pipes) as service:
                deadline = time.monotonic() + 30
                while True:
                    status = subprocess.run(["tokenoia", "status"], **self.options, **pipes)
                    answered = status.returncode == 0 and "isn't running" not in status.stdout
                    if answered or service.poll() is not None or time.monotonic() > deadline:
                        break
                    time.sleep(0.2)
                service.send_signal(signal.SIGTERM)
                try:
                    log = service.communicate(timeout=20)[0]
                except subprocess.TimeoutExpired:
                    service.kill()   # systemd would do so too; the check below then fails
                    log = service.communicate()[0]
            bus.terminate()
        check(answered, f"{' '.join(command)} runs and answers tokenoia status", f"{status.stdout}\n{log}")
        others = [line for line in log.splitlines() if not line.startswith("INFO tokenoia.")]
        check(service.returncode == 0 and not others, "it stops cleanly, with nothing but its own log lines", log)


class StandIn:
    """The stand-in for systemctl, in a folder that goes first on the PATH of the package's scripts."""

    def __init__(self, folder: Path) -> None:
        self.folder, self._calls = folder, folder / "calls"
        folder.mkdir()
        (folder / "systemctl").write_text(SYSTEMCTL.format(calls=self._calls))
        (folder / "systemctl").chmod(0o755)
        Path("/run/systemd/system").mkdir(parents=True)   # where the scripts look for a running systemd
        policy = Path("/usr/sbin/policy-rc.d")            # the container's, which forbids every service
        if policy.exists():
            policy.rename("/usr/sbin/policy-rc.d.off")

    def asked(self) -> list[str]:
        """What the accounts' systemds were asked since the last time, as in "1000 daemon-reload"."""
        calls = self._calls.read_text() if self._calls.exists() else ""
        self._calls.unlink(missing_ok=True)
        return [f"{uid} {request}" for uid, request in re.findall(r"(?m)--machine[= ](\d+)@ (.*)$", calls)]


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        sys.exit("usage: TOKENOIA_THROWAWAY_SYSTEM=1 python3 tools/check_deb.py PACKAGE.deb")
    if os.environ.get("TOKENOIA_THROWAWAY_SYSTEM") != "1" or Path("/run/systemd/system").exists() or os.geteuid() != 0:
        sys.exit("This check installs and removes packages, as root, on a system that nobody needs, such as CI's "
                 "container. It never runs where systemd does, and elsewhere only with TOKENOIA_THROWAWAY_SYSTEM=1.")
    package = Path(arguments[0]).resolve()
    with tempfile.TemporaryDirectory() as folder:
        os.chmod(folder, 0o755)
        check_package(package, Path(folder))
    return 0


def check_package(package: Path, folder: Path) -> None:
    version = run("dpkg-deb", "--field", package, "Version").strip()
    packed, update = packed_files(package), newer(package, folder)
    account = Account(folder / "runtime")
    before = named_tokenoia(folder, account.home)

    check(FILES <= set(packed), "the package holds everything it should", FILES - set(packed))
    odd = [path for path, member in packed.items() if (member.uid, member.gid) != (0, 0)
           or member.mode != (0o755 if member.isdir() or path in PROGRAMS else 0o644)
           or not (member.isdir() or member.isfile())]
    check(not odd, "its files are root's, and everyone can read them", odd)
    recommends = {re.split(r"[ (|]", name.strip())[0]
                  for name in run("dpkg-deb", "--field", package, "Recommends").split(",")}
    chosen = set(re.findall(r"(?m)^Inst (\S+)", apt("install", "--simulate", package)))
    check(recommends <= chosen, "apt finds every package it recommends", recommends - chosen)

    apt("install", "--no-install-recommends", package)
    missing = [path for path in packed if not Path(path).exists() and not path.startswith(LEFT_OUT)]
    check(not missing, "apt installs it, with the packages it needs", missing)
    shebang = Path("/usr/bin/tokenoia").read_text().splitlines()[0]
    check(shebang == "#!/usr/bin/python3 -I", "the command runs Ubuntu's Python in isolated mode", shebang)
    slow = [path for path in CODE.rglob("*.py") if not list(path.parent.glob(f"__pycache__/{path.stem}.*.pyc"))]
    check(not slow, "all its Python code is compiled", slow)
    shown = run("tokenoia", "--version", **account.options)
    check(shown == f"tokenoia {version} (deb)\n", "tokenoia --version says that it is the package's", shown)
    run("desktop-file-validate", ENTRY)
    run("systemd-analyze", "verify", "--user", UNIT, **account.options)
    check(True, "the desktop entry and the unit are valid")
    enabled = subprocess.run(["systemctl", "--global", "is-enabled", UNIT.name], text=True, capture_output=True).stdout
    check(enabled == "disabled\n", "no account's service is turned on", enabled)
    account.run_service()
    files = account.files()

    systemd = StandIn(folder / "stand-in")
    run("/var/lib/dpkg/info/tokenoia.postinst", "configure", "", env={"PATH": f"{systemd.folder}:/usr/sbin:/usr/bin"})
    check((asked := systemd.asked()) == ["1000 daemon-reload", "1001 daemon-reload"],
          "a first install starts nothing", asked)
    apt("install", "--no-install-recommends", update, stand_in=systemd.folder)
    shown = run("tokenoia", "--version", **account.options)
    check(shown == f"tokenoia {version} (deb-update)\n", "an update replaces the code", shown)
    check((asked := systemd.asked()) == ["1000 daemon-reload", "1001 daemon-reload",
                                         "1000 try-restart tokenoia.service", "1001 try-restart tokenoia.service"],
          "an update restarts the service, only where it runs", asked)
    apt("remove", "tokenoia", stand_in=systemd.folder)
    check((asked := systemd.asked()) == ["1000 stop tokenoia.service", "1001 stop tokenoia.service",
                                         "1000 daemon-reload", "1001 daemon-reload"],
          "removing the package stops the service", asked)
    left = [path for path in packed if Path(path).is_file()]
    check(not left and not CODE.parent.exists(), "removing it takes its files away, compiled code included", left)
    apt("purge", "tokenoia", stand_in=systemd.folder)
    left = named_tokenoia(folder, account.home) - before
    check(not left, "purging it leaves nothing on the system", left)
    check(account.files() == files, "the home folder's settings and history stay as they were", account.files())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
