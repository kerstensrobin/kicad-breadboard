# KiCad 11 local prototype

See the [release checklist](TODO.md) for remaining compatibility and packaging work.

This Linux development install targets the KiCad 11 nightly alongside KiCad 10.
It uses the system Python 3 with wxPython, a pinned nightly IPC package, and
`~/.local/bin/kicad-cli11` for the PCB-only fallback. The installer uses a
Python with pip supporting `--python` to install dependencies if missing.

Run `bash kicad11/install-local.sh` from the repository root. Enable the IPC
API in KiCad 11 preferences, then restart KiCad 11. The installer links the
shared plugin code back to this checkout. Rerun it after editing the launcher,
adapter or manifest. Nothing is published through PCM.

## Try it

1. Open a copy of an annotated schematic in KiCad 11.
2. Choose **Tools → External Plugins → Breadboard Builder** or its toolbar icon.
3. Check for **live schematic** in the status bar. Change a resistor value in
   the editor without saving, finish the edit and click **Update** in Breadboard
   Builder. The tray should show the new value. The plugin does not edit the schematic.
4. Save the placement session as usual. To reopen it, start Breadboard Builder
   from the same project and load the session. A live session has no exported netlist.
5. Opening a netlist manually switches to file mode. Relaunch from KiCad to reconnect.

With only the PCB open, the plugin uses a temporary export of the same-named
saved schematic. Open the schematic and click **Update** for live data.
Refresh is manual. Use the same KiCad instance and one project at a time.
The prototype uses the default symbol attributes and does not resolve assembly
variant overrides. As with the existing importer, named pins lack numeric mappings.

Run `/usr/bin/python3 -B tests/check_kicad11.py` with the KiCad demo files
installed to compare two temporary projects against KiCad CLI output.
