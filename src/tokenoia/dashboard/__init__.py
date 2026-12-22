"""The dashboard window (`tokenoia dashboard`), a PySide6 Qt Quick app: its names on the session bus.

One window at a time: while it is open, the window's process owns BUS_NAME and serves INTERFACE at OBJECT_PATH. A
second start, and the service, call Activate with their activation token ("" for none) instead of opening another
window. BUS_NAME is the window's own; the service owns io.github.tokenoia.

This module imports neither gi nor PySide6, so the service, the tray and the CLI read these names without loading Qt,
and the check for a missing PySide6 runs before anything needs it.
"""

BUS_NAME = "io.github.tokenoia.Dashboard"
OBJECT_PATH = "/io/github/tokenoia/Dashboard"
INTERFACE = "io.github.tokenoia.Dashboard1"

INTROSPECTION_XML = f"""<node>
  <interface name="{INTERFACE}">
    <method name="Activate">
      <arg name="activation_token" type="s" direction="in"/>
    </method>
  </interface>
</node>
"""
