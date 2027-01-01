# KiCad 11 release checklist

Track release work on `OVEN`. The [Linux prototype guide](README.md) covers installation and the current IPC limitations.

## High priority

- [x] Checkpoint the Linux IPC prototype, shared editor changes and regression tests in Git.
- [ ] Verify KiCad 10 compatibility. Launch from the PCB Editor without KiCad 11 dependencies, load an older session, edit it, save and reopen it. Check validation, simulation and image export.
- [ ] Test KiCad 11 on Windows and macOS. Verify plugin discovery, Python and wxPython setup, CLI discovery, launch from both editors, unsaved schematic edits and the PCB-only fallback.
- [ ] Prepare Plugin and Content Manager (PCM) packaging. Replace the development symlink and local CLI path assumptions, verify dependency installation on a clean machine including systems without pip, and test installation, upgrade and removal.

## Medium priority

- [ ] Update the user guide, screenshots and changelog. Cover schematic launch, manual refresh, board flipping, side-specific wiring, validation markers, text styles and movable voltage labels. Document migration of older binding post settings.
- [ ] Investigate whether KiCad 11 Project Manager can list and open `.kicad_bbrd` files. Document supported options and any upstream work needed.

## Release verification

- [ ] Run the model tests, GUI checks in `tests/gui/` and the [KiCad 11 IPC checks](../tests/check_kicad11.py) against the release candidate. Confirm a fresh install can open and save a project without modifying its schematic.
