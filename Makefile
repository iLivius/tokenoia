.PHONY: test test-qml test-integration install-user uninstall-user install ppa-source docs docs-check docs-images

# The user install. Every path is under $(HOME); the tests swap SYSTEMCTL, KPACKAGETOOL, GNOME_SHELL, GNOME_EXTENSIONS,
# GSETTINGS and DPKG_QUERY for stand-ins.
SYSTEMCTL ?= systemctl
KPACKAGETOOL ?= kpackagetool6
GNOME_SHELL ?= gnome-shell
GNOME_EXTENSIONS ?= gnome-extensions
GSETTINGS ?= gsettings
DPKG_QUERY ?= dpkg-query
LIB_DIR = $(HOME)/.local/lib/tokenoia
BIN_DIR = $(HOME)/.local/bin
UNIT_DIR = $(HOME)/.config/systemd/user
APP_DIR = $(HOME)/.local/share/applications
EXTENSION_UUID = tokenoia@ilivius.github.io
EXTENSIONS_DIR = $(HOME)/.local/share/gnome-shell/extensions

# The system-wide install, for every account on the computer; the .deb package is made with it. Every path is under
# PREFIX. A package build also sets DESTDIR, the folder it packs: the files are written under it, and none names it.
PREFIX ?= /usr/local
SYSTEM_DIR = $(DESTDIR)$(PREFIX)
SYSTEM_WIDGETS_DIR = $(SYSTEM_DIR)/share/plasma/plasmoids
SYSTEM_EXTENSIONS_DIR = $(SYSTEM_DIR)/share/gnome-shell/extensions

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -t . -v

# The QML tests run offscreen. XHR may read file:// so they can share the Python suite's fixtures. The runner is the
# first qmltestrunner found, unless QMLTESTRUNNER names one. Without one the target says what to install and passes,
# unless QML_STRICT=1, as in CI: then it fails, so a packaging break doesn't pass unseen.
QML_PACKAGES = qt6-declarative-dev-tools qml6-module-qttest qml6-module-qtquick qml6-module-qtquick-shapes
test-qml:
	@runner="$(QMLTESTRUNNER)"; \
	[ -n "$$runner" ] || runner=$$(command -v qmltestrunner6 || command -v qmltestrunner || ls /usr/lib/qt6/bin/qmltestrunner 2>/dev/null); \
	if [ ! -x "$$runner" ]; then \
		echo "qmltestrunner not found: sudo apt install $(QML_PACKAGES)"; \
		if [ "$(QML_STRICT)" = 1 ]; then exit 1; fi; \
		exit 0; \
	fi; \
	QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 "$$runner" -input tests/qml \
		&& echo "QML tests: PASS" || { echo "QML tests: FAIL"; exit 1; }

# The documentation site, from mkdocs.yml and docs/. make docs serves it at http://127.0.0.1:8000/tokenoia/ while you
# edit; make docs-check builds it strictly, into a throwaway folder, so a broken link or a missing page fails. MkDocs
# comes from Ubuntu's packages, never pip, as the first mkdocs found unless MKDOCS names one. Without it docs-check
# says what to install and passes, unless DOCS_STRICT=1, as in CI: then it fails, so a docs break doesn't pass unseen.
DOCS_PACKAGES = mkdocs mkdocs-material
docs:
	@mk="$(MKDOCS)"; \
	[ -n "$$mk" ] || mk=$$(command -v mkdocs); \
	if [ ! -x "$$mk" ]; then echo "mkdocs not found: sudo apt install $(DOCS_PACKAGES)"; exit 1; fi; \
	"$$mk" serve

docs-check:
	@mk="$(MKDOCS)"; \
	[ -n "$$mk" ] || mk=$$(command -v mkdocs); \
	if [ ! -x "$$mk" ]; then \
		echo "mkdocs not found: sudo apt install $(DOCS_PACKAGES)"; \
		if [ "$(DOCS_STRICT)" = 1 ]; then exit 1; fi; \
		exit 0; \
	fi; \
	out=$$(mktemp -d); \
	"$$mk" build --strict --site-dir "$$out"; status=$$?; \
	rm -rf "$$out"; \
	exit $$status

# The docs' pictures, rendered offscreen from the widget's own QML parts and the sample view (tools/docs-images). They
# are drawn at twice their size, so they stay sharp on HiDPI screens; the pages show them at half. Unlike test-qml, a
# missing runner fails: without it there are no pictures to make.
docs-images:
	@runner="$(QMLTESTRUNNER)"; \
	[ -n "$$runner" ] || runner=$$(command -v qmltestrunner6 || command -v qmltestrunner || ls /usr/lib/qt6/bin/qmltestrunner 2>/dev/null); \
	if [ ! -x "$$runner" ]; then \
		echo "qmltestrunner not found: sudo apt install $(QML_PACKAGES)"; \
		exit 1; \
	fi; \
	QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 "$$runner" -input tools/docs-images

# The marker is set inside dbus-run-session, on the private bus only: without it the itests package refuses to load.
test-integration:
	PYTHONPATH=src dbus-run-session -- env TOKENOIA_ITEST_BUS=1 python3 -m unittest discover -s itests -t . -v

# The code in $(2) and its launcher in $(3), for both installs. $(1) is DESTDIR: it goes before both paths, but not into
# the launcher. The package copy replaces the earlier one, so no removed module lingers, and leaves out the bytecode
# caches. It holds the files the dashboard's shared QML links to, not the links, and gets the commit it comes from, when
# git can tell, for tokenoia --version and the service's start line; $(4), if there is one, stands in for the commit.
# The launcher runs the system Python in isolated mode, which ignores PYTHONPATH and the user's site-packages.
define install_code
	rm -rf "$(1)$(2)/tokenoia"
	mkdir -p "$(1)$(2)" "$(1)$(3)"
	cp -RL src/tokenoia "$(1)$(2)/tokenoia"
	find "$(1)$(2)/tokenoia" -name __pycache__ -prune -exec rm -rf {} +
	@commit=$$($(if $(4),echo "$(4)",git describe --always --dirty 2>/dev/null) | tr -cd 'A-Za-z0-9._+-'); \
	if [ -n "$$commit" ]; then printf 'COMMIT = "%s"\n' "$$commit" > "$(1)$(2)/tokenoia/_build.py"; fi
	printf '%s\n' '#!/usr/bin/python3 -I' 'import sys' 'sys.path.insert(0, "$(2)")' \
		'from tokenoia.cli import main' 'raise SystemExit(main())' > "$(1)$(3)/tokenoia"
	chmod 755 "$(1)$(3)/tokenoia"
endef

# The desktop entry in $(2) for the launcher in $(3), for both installs. $(1) is DESTDIR, as above. The entry names the
# launcher by its full path (tools/desktop_entry.py), as GNOME skips an entry whose program it can't find and
# ~/.local/bin joins PATH only from the next login. The same isolated Python renders it, never the python3 first on
# PATH. It is written beside the old entry and renamed over it once complete, so a failed render leaves the old entry
# as it was and nothing beside it.
define install_desktop_entry
	mkdir -p "$(1)$(2)"
	new="$(1)$(2)/.io.github.tokenoia.desktop.new"; \
	/usr/bin/python3 -I tools/desktop_entry.py data/io.github.tokenoia.desktop "$(3)/tokenoia" > "$$new" \
		&& chmod 644 "$$new" && mv -f "$$new" "$(1)$(2)/io.github.tokenoia.desktop" \
		|| { rm -f "$$new"; exit 1; }
endef

# Where gnome-shell exists, the GNOME Shell extension's folder replaces the earlier one. The install never turns the
# extension on: it says how while GNOME Shell's settings don't list it as on, and when GNOME Shell runs no extension a
# user installs (disable-user-extensions). GNOME Shell finds a new extension, and runs a new version of one, only from
# the next login, and until then gnome-extensions enable answers that the extension does not exist. Everything in the
# home folder goes before what the .deb package installs, so when the package is there too, the install says so.
install-user:
	$(call install_code,,$(LIB_DIR),$(BIN_DIR))
	install -D -m 644 data/tokenoia.service "$(UNIT_DIR)/tokenoia.service"
	$(call install_desktop_entry,,$(APP_DIR),$(BIN_DIR))
	@if command -v $(KPACKAGETOOL) >/dev/null 2>&1; then \
		$(KPACKAGETOOL) -t Plasma/Applet -u plasmoid/io.github.tokenoia \
			|| $(KPACKAGETOOL) -t Plasma/Applet -i plasmoid/io.github.tokenoia; \
	else \
		echo "Plasma widget skipped: $(KPACKAGETOOL) not found"; \
	fi
	@if command -v $(GNOME_SHELL) >/dev/null 2>&1; then \
		rm -rf "$(EXTENSIONS_DIR)/$(EXTENSION_UUID)" && install -d -m 755 "$(EXTENSIONS_DIR)/$(EXTENSION_UUID)" \
			&& install -m 644 "gnome-extension/$(EXTENSION_UUID)"/* "$(EXTENSIONS_DIR)/$(EXTENSION_UUID)" || exit 1; \
		case "$$($(GSETTINGS) get org.gnome.shell enabled-extensions 2>/dev/null)" in \
			*"'$(EXTENSION_UUID)'"*) echo "GNOME Shell extension updated: the new version runs from your next login.";; \
			*) echo "GNOME Shell extension installed. GNOME Shell finds it at your next login: log out and back" \
				"in, then turn it on with gnome-extensions enable $(EXTENSION_UUID)";; \
		esac; \
		if [ "$$($(GSETTINGS) get org.gnome.shell disable-user-extensions 2>/dev/null)" = true ]; then \
			echo "GNOME Shell runs no extension you install yourself until you allow it:" \
				"gsettings set org.gnome.shell disable-user-extensions false"; \
		fi; \
	else \
		echo "GNOME Shell extension skipped: $(GNOME_SHELL) not found"; \
	fi
	$(SYSTEMCTL) --user daemon-reload
	@case ":$$PATH:" in *":$(BIN_DIR):"*|*":$(BIN_DIR)/:"*) ;; \
		*) echo "$(BIN_DIR) isn't on your PATH yet: Ubuntu adds it at your next login. Until then, run" \
			"$(BIN_DIR)/tokenoia";; \
	esac
	@if [ "$$($(DPKG_QUERY) -W -f='$${db:Status-Status}' tokenoia 2>/dev/null)" = installed ]; then \
		echo "The tokenoia package is installed too. This copy in your home folder runs instead of it, and the" \
			"package's updates don't change it. To go back to the package, run make uninstall-user, then" \
			"systemctl --user enable --now tokenoia.service"; \
	fi

# The service stops before its files go, and it may not be installed or enabled at all. The data in
# ~/.local/state/tokenoia and the settings in ~/.config/tokenoia stay. The widget may not be installed either, nor
# kpackagetool6, as on GNOME. The GNOME Shell extension is turned off first, so its dials go at once and no setting
# lists it as on; GNOME Shell drops its code at the next login.
uninstall-user:
	@if command -v $(KPACKAGETOOL) >/dev/null 2>&1; then \
		$(KPACKAGETOOL) -t Plasma/Applet -r io.github.tokenoia || true; \
	fi
	@if [ -d "$(EXTENSIONS_DIR)/$(EXTENSION_UUID)" ] && command -v $(GNOME_EXTENSIONS) >/dev/null 2>&1; then \
		$(GNOME_EXTENSIONS) disable $(EXTENSION_UUID) >/dev/null 2>&1 || true; \
	fi
	rm -rf "$(EXTENSIONS_DIR)/$(EXTENSION_UUID)"
	-$(SYSTEMCTL) --user disable --now tokenoia.service
	rm -rf "$(LIB_DIR)"
	rm -f "$(BIN_DIR)/tokenoia" "$(UNIT_DIR)/tokenoia.service" "$(APP_DIR)/io.github.tokenoia.desktop"
	$(SYSTEMCTL) --user daemon-reload

# PREFIX is written into the launcher, the unit and the desktop entry, so it may only hold characters that need no
# quoting in any of them. The unit names the launcher in PREFIX, not the home folder's as data/tokenoia.service does.
# The widget and the extension go in whatever desktop is there. Every account has to read the files, so their modes
# don't follow the caller's umask or the clone's; a shared folder that is there already, such as PREFIX/bin, keeps its
# own. COMMIT, if set, is what tokenoia --version shows in place of the commit: the package says deb. Nothing is started
# or turned on: each account does that for itself.
install:
	@case "$(PREFIX)" in \
		""|[!/]*|*[!A-Za-z0-9/._+-]*) \
			echo "PREFIX must be a full path with only letters, digits and ._+- in it, not '$(PREFIX)'" >&2; exit 1;; \
	esac
	umask 022; mkdir -p "$(SYSTEM_DIR)/bin" "$(SYSTEM_DIR)/lib/systemd/user" "$(SYSTEM_DIR)/share/applications" \
		"$(SYSTEM_DIR)/share/tokenoia" "$(SYSTEM_WIDGETS_DIR)" "$(SYSTEM_EXTENSIONS_DIR)"
	$(call install_code,$(DESTDIR),$(PREFIX)/share/tokenoia,$(PREFIX)/bin,$(COMMIT))
	sed 's|%h/\.local/bin/|$(PREFIX)/bin/|' data/tokenoia.service > "$(SYSTEM_DIR)/lib/systemd/user/tokenoia.service"
	chmod 644 "$(SYSTEM_DIR)/lib/systemd/user/tokenoia.service"
	$(call install_desktop_entry,$(DESTDIR),$(PREFIX)/share/applications,$(PREFIX)/bin)
	rm -rf "$(SYSTEM_WIDGETS_DIR)/io.github.tokenoia" "$(SYSTEM_EXTENSIONS_DIR)/$(EXTENSION_UUID)"
	cp -RL plasmoid/io.github.tokenoia "$(SYSTEM_WIDGETS_DIR)"
	cp -RL "gnome-extension/$(EXTENSION_UUID)" "$(SYSTEM_EXTENSIONS_DIR)"
	chmod -R u=rwX,go=rX "$(SYSTEM_DIR)/share/tokenoia" "$(SYSTEM_WIDGETS_DIR)/io.github.tokenoia" \
		"$(SYSTEM_EXTENSIONS_DIR)/$(EXTENSION_UUID)"

# The source package that Launchpad builds the PPA's package from: the newest release as it was tagged, never what the
# working copy holds, in a new temporary folder. It is signed with the key of debian/changelog's maintainer. Its version
# has ~ubuntu26.04.1 at the end: to apt it is newer than the release before, and older than the same release's package
# from GitHub, so whoever has that one gets the next release. Launchpad takes each version only once, so another try for
# a release needs PPA_TRY=2. PPA_REF names another commit, to try one before its release. Nothing is uploaded here.
DPKG_BUILDPACKAGE ?= dpkg-buildpackage
PPA_REF ?= $(shell git describe --abbrev=0)
PPA_TRY ?= 1
ppa-source:
	@out=$$(mktemp -d) && git archive --prefix=tokenoia/ --output="$$out/release.tar" "$(PPA_REF)" \
		&& tar -xf "$$out/release.tar" -C "$$out" && cd "$$out/tokenoia" \
		&& sed -i '1s/)/~ubuntu26.04.$(PPA_TRY))/' debian/changelog \
		&& $(DPKG_BUILDPACKAGE) --build=source --no-pre-clean --no-check-builddeps \
		&& printf '\nNothing is uploaded yet. To upload it:\n    dput ppa:ilivius/tokenoia %s\n' "$$out"/*_source.changes
