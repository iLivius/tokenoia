.PHONY: test test-integration

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -t . -v

test-integration:
	PYTHONPATH=src dbus-run-session -- python3 -m unittest discover -s itests -t . -v
