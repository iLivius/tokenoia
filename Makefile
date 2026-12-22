.PHONY: test test-qml test-integration install-user uninstall-user docs docs-check docs-images

# The user install. Every path is under $(HOME); the tests swap SYSTEMCTL and KPACKAGETOOL for stand-ins.
SYSTEMCTL ?= systemctl
KPACKAGETOOL ?= kpackagetool6
LIB_DIR = $(HOME)/.local/lib/tokenoia
BIN_DIR = $(HOME)/.local/bin
UNIT_DIR = $(HOME)/.config/systemd/user
APP_DIR = $(HOME)/.local/share/applications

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

# The package copy replaces the earlier one, so no removed module lingers, and leaves out the bytecode caches. It
# holds the files the dashboard's shared QML links to, not the links, and gets the commit it comes from, when git can
# tell, for tokenoia --version and the service's start line. The launcher runs the system Python in isolated mode,
# which ignores PYTHONPATH and the user's site-packages. The desktop entry names the launcher by its full path
# (tools/desktop_entry.py), as GNOME skips an entry whose program it can't find and ~/.local/bin joins PATH only from
# the next login. The same isolated Python renders it, never the python3 first on PATH. It is written beside the old
# entry and renamed over it once complete, so a failed render leaves the old entry as it was and nothing beside it.
install-user:
	rm -rf "$(LIB_DIR)/tokenoia"
	mkdir -p "$(LIB_DIR)" "$(BIN_DIR)"
	cp -RL src/tokenoia "$(LIB_DIR)/tokenoia"
	find "$(LIB_DIR)/tokenoia" -name __pycache__ -prune -exec rm -rf {} +
	@commit=$$(git describe --always --dirty 2>/dev/null | tr -cd 'A-Za-z0-9._+-'); \
	if [ -n "$$commit" ]; then printf 'COMMIT = "%s"\n' "$$commit" > "$(LIB_DIR)/tokenoia/_build.py"; fi
	printf '%s\n' '#!/usr/bin/python3 -I' 'import sys' 'sys.path.insert(0, "$(LIB_DIR)")' \
		'from tokenoia.cli import main' 'raise SystemExit(main())' > "$(BIN_DIR)/tokenoia"
	chmod 755 "$(BIN_DIR)/tokenoia"
	install -D -m 644 data/tokenoia.service "$(UNIT_DIR)/tokenoia.service"
	mkdir -p "$(APP_DIR)"
	new="$(APP_DIR)/.io.github.tokenoia.desktop.new"; \
	/usr/bin/python3 -I tools/desktop_entry.py data/io.github.tokenoia.desktop "$(BIN_DIR)/tokenoia" > "$$new" \
		&& chmod 644 "$$new" && mv -f "$$new" "$(APP_DIR)/io.github.tokenoia.desktop" \
		|| { rm -f "$$new"; exit 1; }
	@if command -v $(KPACKAGETOOL) >/dev/null 2>&1; then \
		$(KPACKAGETOOL) -t Plasma/Applet -u plasmoid/io.github.tokenoia \
			|| $(KPACKAGETOOL) -t Plasma/Applet -i plasmoid/io.github.tokenoia; \
	else \
		echo "Plasma widget skipped: $(KPACKAGETOOL) not found"; \
	fi
	$(SYSTEMCTL) --user daemon-reload
	@case ":$$PATH:" in *":$(BIN_DIR):"*|*":$(BIN_DIR)/:"*) ;; \
		*) echo "$(BIN_DIR) isn't on your PATH yet: Ubuntu adds it at your next login. Until then, run" \
			"$(BIN_DIR)/tokenoia";; \
	esac

# The service stops before its files go, and it may not be installed or enabled at all. The data in
# ~/.local/state/tokenoia and the settings in ~/.config/tokenoia stay. The widget may not be installed either, nor
# kpackagetool6, as on GNOME.
uninstall-user:
	@if command -v $(KPACKAGETOOL) >/dev/null 2>&1; then \
		$(KPACKAGETOOL) -t Plasma/Applet -r io.github.tokenoia || true; \
	fi
	-$(SYSTEMCTL) --user disable --now tokenoia.service
	rm -rf "$(LIB_DIR)"
	rm -f "$(BIN_DIR)/tokenoia" "$(UNIT_DIR)/tokenoia.service" "$(APP_DIR)/io.github.tokenoia.desktop"
	$(SYSTEMCTL) --user daemon-reload
