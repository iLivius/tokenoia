.PHONY: test test-integration install-user uninstall-user

# The user install. Every path is under $(HOME); the tests swap SYSTEMCTL for a stand-in.
SYSTEMCTL ?= systemctl
LIB_DIR = $(HOME)/.local/lib/tokenoia
BIN_DIR = $(HOME)/.local/bin
UNIT_DIR = $(HOME)/.config/systemd/user
APP_DIR = $(HOME)/.local/share/applications

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -t . -v

# The marker is set inside dbus-run-session, on the private bus only: without it the itests package refuses to load.
test-integration:
	PYTHONPATH=src dbus-run-session -- env TOKENOIA_ITEST_BUS=1 python3 -m unittest discover -s itests -t . -v

# The package copy replaces the earlier one, so no removed module lingers, and leaves out the bytecode caches. The
# launcher runs the system Python in isolated mode, which ignores PYTHONPATH and the user's site-packages.
install-user:
	rm -rf "$(LIB_DIR)/tokenoia"
	mkdir -p "$(LIB_DIR)" "$(BIN_DIR)"
	cp -R src/tokenoia "$(LIB_DIR)/tokenoia"
	find "$(LIB_DIR)/tokenoia" -name __pycache__ -prune -exec rm -rf {} +
	printf '%s\n' '#!/usr/bin/python3 -I' 'import sys' 'sys.path.insert(0, "$(LIB_DIR)")' \
		'from tokenoia.cli import main' 'raise SystemExit(main())' > "$(BIN_DIR)/tokenoia"
	chmod 755 "$(BIN_DIR)/tokenoia"
	install -D -m 644 data/tokenoia.service "$(UNIT_DIR)/tokenoia.service"
	install -D -m 644 data/io.github.tokenoia.desktop "$(APP_DIR)/io.github.tokenoia.desktop"
	$(SYSTEMCTL) --user daemon-reload

# The service stops before its files go, and it may not be installed or enabled at all. The data in
# ~/.local/state/tokenoia and the settings in ~/.config/tokenoia stay.
uninstall-user:
	-$(SYSTEMCTL) --user disable --now tokenoia.service
	rm -rf "$(LIB_DIR)"
	rm -f "$(BIN_DIR)/tokenoia" "$(UNIT_DIR)/tokenoia.service" "$(APP_DIR)/io.github.tokenoia.desktop"
	$(SYSTEMCTL) --user daemon-reload
