# KiCad Breadboard Builder <img src="images/icon.png" height="45">

[![Release](https://img.shields.io/github/v/release/kerstensrobin/kicad-breadboard)](https://github.com/kerstensrobin/kicad-breadboard/releases/latest)
[![License](https://img.shields.io/github/license/kerstensrobin/kicad-breadboard)](LICENSE)
[![Stars](https://img.shields.io/github/stars/kerstensrobin/kicad-breadboard)](https://github.com/kerstensrobin/kicad-breadboard/stargazers)

A KiCad 9 / 10 plugin for introductory analog electronics courses or enthusiasts. Draw your schematic in Eeschema, then wire it up on a virtual breadboard, validate it against the schematic, and run simple SPICE checks from the breadboard view.

<img width="1903" height="1028" alt="Screenshot from 2026-05-12 16-35-15" src="https://github.com/user-attachments/assets/7d0a3ede-aceb-434c-a190-176f87505a63" />
<img width="1903" height="1028" alt="Screenshot from 2026-05-12 16-35-00" src="https://github.com/user-attachments/assets/86789f64-c4c8-4637-9bec-9b7a30d2c88d" />



## v1.2 highlights

- **New board: Sunny-11**: a dual-rail portrait-style layout (two portrait tie-blocks side by side over a landscape block), with its own independent V1–V4 supply rails and 5 binding posts; DIP ICs can straddle any of its three gutters, not just one
- **Rotate the view**: a toolbar button rotates the whole canvas in 90° steps, so you can inspect wiring from any orientation without touching the underlying layout
- **Ratsnest preview**: while placing a component or drawing a wire, dashed hint lines point from each pin to every other pin still waiting on the same schematic net, so the next connection is never a guess
- **Component rotation reworked**: single-bank multi-pin parts (BJTs, JFETs, MOSFETs, sliders, potentiometers) now rotate in proper 4-way 90° steps instead of a single mirror-flip
- **Broader, more reliable component detection**: transistors are recognised even when their KiCad description has no "NPN"/"PNP" wording (e.g. BD140), and pin order is corrected automatically for parts whose schematic numbering isn't the default C-B-E, so nothing silently disappears from the tray or gets wired to the wrong hole
- Net highlighting, validation, and wire/placement interactions received a long list of bug fixes: stale binding-post state on the rotated view, dismissible ratsnest notices, a missing-supply-terminal validator check, and more
- Cross-platform rendering fixes for Windows: a GDI+ hairline-pen bug that distorted diode/LED cathode markings under rotation, and a `wx.Image.Rotate90()` edge bug in the rotated view, both replaced with GraphicsContext-based rendering

## v1.1 highlights

- Graphical overhaul with refreshed toolbar/menu icons, improved component rendering, and clearer side panels
- Drawing annotations: add lines, rectangles, circles, text, and text boxes directly on the breadboard
- SPICE simulation from the breadboard view, including DC operating point checks and KiScope transient waveforms
- Instrument probes for function generator, oscilloscope channels, and PSU connections
- Net highlighting from board holes or the net list overlay, plus improved validation markers for opens and shorts
- Bendable jumper wires with selectable or auto-cycled wire colours
- More configurable boards: split rails, binding-post placement/count, baseboard branding, and saved preferences
- Broader component support, including generic DIP ICs, switches, LEDs with selectable colours, Teensy 4.1, and Raspberry Pi-style 40-pin headers

**In the press:**
- [Hackaday — *This KiCad Plugin Enables Breadboarding*](https://hackaday.com/2026/04/23/this-kicad-plugin-enables-breadboarding/)
- [Adafruit Blog — *KiCad Breadboard Builder*](https://blog.adafruit.com/2026/04/24/kicad-breadboard-builder/)

---

## Installation

> Built on [CachyOS](https://cachyos.org) — tested on CachyOS, Ubuntu, and Windows.

Note: This tool can also be downloaded using KiCad's built-in [Plugin and Content Manager](https://docs.kicad.org/10.0/en/kicad/kicad.html#plugin-content-manager). For a manual install of the latest GitHub version, follow the steps below:

**1. Clone the repository**
```bash
git clone https://github.com/kerstensrobin/kicad-breadboard.git
```

**2. Run the install script**

Linux / macOS:
```bash
cd kicad-breadboard
bash install.sh
```
Windows: double-click `install.bat`.

The script detects your KiCad version and creates the plugin link automatically. If something goes wrong, see [Manual installation](#manual-installation) below.

**3. Refresh plugins in KiCad**

Open any project in the **PCB Editor** → **Tools → External Plugins → Refresh Plugins**. A breadboard icon appears in the right-hand toolbar.

> The plugin only appears inside the PCB Editor, not the schematic editor — this is a KiCad limitation.

**4. Open your project**

Click the toolbar button. The plugin finds the netlist (`.net`) automatically. If you have not exported one yet, use **"Update from schematic"** in the toolbar — this calls `kicad-cli` to export it without leaving the window.

---

## Workflow

Draw your schematic in Eeschema:

![schematic](images/schematic.png)

Switch to the PCB Editor — a breadboard icon appears in the toolbar:

![icon](images/pcbeditor.png)

Place components and draw jumper wires on the virtual breadboard:

![breadboard](images/breadboard.png)

Click **Validate** to check your build against the schematic. Open nets and short circuits are highlighted:

![shortcircuit](images/shortcircuit.png)

Use **Simulate** for DC operating point analysis, or open **KiScope** for transient waveforms when the schematic contains a VSIN source.

---

## Features

- Perfboards and stripboards of any size, with cuttable strips, solder bridges and bare-wire links (see [Perfboard & stripboard](#perfboard--stripboard))
- Renders a breadboard in seven configurable sizes: mini (170 holes), half (400), full (830), double (2× full stacked), triple (3× full with vertical power rails), double rails (2× full with vertical power rails on both sides), or Sunny-11 (two portrait tie-blocks side by side over a landscape tie-block, with independent V1–V4 supply rails and 5 binding posts)
- Parses a KiCad netlist and shows all placeable components in a side tray — **any U-prefix IC with an even pin count is supported automatically**, even if it is not in the built-in list (555 timers, 74xx logic gates, CD4xxx, counters, shift registers, …)
- Two-step placement for 2-pin components: click pin 1, then click pin 2; diagonal placement and power-rail connections are preserved when the component is moved later
- Single-click placement for DIP ICs and 3-pin components (BJT, POT); DIP bodies show the reference and value (e.g. U1 / RC4558) for quick identification
- **Pin functions toggle** (toolbar): shows the KiCad pin function name (e.g. TRIG, THRESH, GND) on every placed DIP IC instead of pin numbers; short labels stay vertical, long labels angle automatically to avoid overlap
- TO-92 transistors (BJT, JFET, MOSFET) show the current pinout order (e.g. C-B-E or G-S-D) on their card; click `>` to cycle variants before placing
- Film capacitors render as flat rectangles with the value printed on the body (e.g. C5 100nF); electrolytic capacitors render as top-down circles with a polarity stripe
- Diodes and Zener diodes render as compact axial bodies with a cathode band; long pin spacing extends the leads rather than stretching the body
- LEDs can be cycled through red, green, yellow, and blue before or after placement
- Draw bendable jumper wires between any two holes (tie strip, rail, or binding post); wire colour can auto-cycle or be fixed from the toolbar
- Validate the board against the schematic: highlights open nets (?) and shorts (⚡)
- Highlight schematic nets from the board or from the net list overlay; in highlight mode the overlay includes a **MARK** column with a radio-style target for each net
- **Ratsnest preview** (toolbar toggle): while placing a component or drawing a wire, dashed lines point to every other pin still waiting on the same schematic net
- **Rotate view** (toolbar): rotate the whole canvas in 90° steps to inspect wiring from any orientation — the underlying layout is unchanged
- Add drawing annotations directly on the breadboard: lines, rectangles, circles, text, and text boxes; annotations can be selected, moved, resized, edited, deleted, saved, and loaded
- Export the board as a PNG or SVG image
- "Update from schematic" re-exports the netlist via `kicad-cli` without leaving the window
- Save and load board sessions (`.kicad_bbrd`)
- Instrument probes: place function-generator, oscilloscope (1–4 channels), and PSU connection points on the board; drag their labels freely for better visibility
- SPICE DC operating point simulation (`.op`) from the breadboard view; assigned source terminals are pre-filled from schematic voltage sources where possible
- Transient simulation for VSIN-based schematics, with waveform thumbnails on the board and a dedicated **KiScope** oscilloscope window
- Preferences dialog (`File → Preferences…`) controls instruments, display, board layout, binding posts, split rails, and export format; settings can be saved as defaults

---

## Perfboard & stripboard

Besides breadboards, the board can be a **perfboard** or a **stripboard (Veroboard)**. Pick it under **File → Preferences → Board → Size / layout**. Validation, ratsnest, simulation, instruments, export and sessions work the same as on a breadboard.

<img src="images/perfboard.png" alt="Perfboard with bus strips, solder bridges, bare wire and jumpers" width="634">
<img src="images/stripboard.png" alt="Stripboard with strips cut under an op-amp" width="670">

- **Perfboard**: a 2-layer grid of isolated plated-through pads, optionally with 1–2 continuous bus strips along the top and bottom edges.
- **Stripboard**: parallel copper strips across the hole grid. They run horizontally or vertically, either continuous or split every 2–5 holes (3 gives TriPad-style boards).

The **Prototype board** column in Preferences sets:

| Setting | Description |
|---|---|
| Columns × rows | 4×4 to 120×120 holes (0.1" pitch); presets Mini 24×10, Small 30×20, Euro-half 39×31, Eurocard 63×39, Large 50×70 |
| Strip direction / pattern | Stripboard: horizontal or vertical strips; continuous or N-hole segments |
| Bus strips | Perfboard: 0–2 bus rows along the top and bottom edges, labelled red/blue |
| Pad shape, copper finish, board colour | Round or square pads; tin, copper or gold; any laminate colour |
| Labels, mounting holes | Row letters / column numbers (holes are named like `C12`), corner mounting holes |

You can change the board size or strip direction with parts placed. Parts that still fit carry over. If a change would remove components, wires, track cuts or probe connections, you can review the counts and cancel. Applying a new grid clears undo history.

**Flipping the board.** Use **Flip Board** on the toolbar, **Board → Flip Board**, or **F** to switch between the component side and the mirrored solder side. Both views share the same holes, solder connections and cuts. Column numbers run in reverse on the underside. Dashed outlines, reference designators and pin numbers identify the parts above the solder joints. Pin 1 is highlighted in brown.

Jumper wires appear only on the component side. Bare wires and solder bridges appear only on the solder side. Choosing a wire style switches to its side automatically. Picking a component or starting a drawing returns to the component side. Image exports use the current side. Binding posts remain fixed outside the grid.

**Placing parts.** Parts snap to the grid with their real pin spacing. DIP row spacing comes from the footprint (`_W7.62mm` / `_W15.24mm`). **R** and right-click rotate in 90° steps and skip rotations that would leave the board. On a horizontal stripboard, multi-pin parts start rotated so that their pins land on different strips.

**Connections.** The wire-style drop-down next to the Wire tool offers:

| Style | Meaning | Rule |
|---|---|---|
| Jumper | Insulated wire on the component side | Any two holes |
| Bare wire | Tinned wire on the solder side | Any two holes |
| Solder bridge | Blob joining neighbouring pads | Adjacent holes only (diagonals allowed) |

**Cutting tracks.** The **Cut** tool (**X**) works on stripboard strips and perfboard bus strips:

- Click a hole to spot-face it, which isolates the hole and breaks the strip on both sides.
- Click between two holes for a knife cut, which breaks the strip only there.
- Click a cut again to remove it.

**Cut strips under ICs** (toolbar / **Board** menu) cuts every strip between the pin rows of each placed DIP, and **Board → Remove all track cuts** clears them. Cuts are covered by undo/redo, sessions and validation: a missing cut shows up as a short and an extra one as an open.

---

## Simulation and KiScope

The **Simulate** button opens a small simulation pane over the breadboard.

### DC operating point

In **Select / Move** mode, drag a voltage label to reposition it. A line connects it to the measured pin. The session remembers manual positions by net name. Run the simulation again after reopening to display fresh values.

For `.op` analysis, assign the breadboard binding posts to schematic nets first. `GND` must be assigned. The plugin creates GND-referenced DC sources for assigned supply terminals and runs ngspice.

Where the schematic netlist contains voltage sources, the voltage fields are pre-filled from the netlist instead of always starting at `5.0 V`. This includes common KiCad SPICE DC voltage sources and the DC offset of VSIN sources. The values remain editable before running.

Simulation is blocked when validation finds open nets or shorts, because the SPICE result would no longer represent the breadboard wiring.

### Transient analysis

When the schematic contains one or more VSIN sources, the simulation pane shows **Open KiScope**. KiScope is a CRT-style oscilloscope view with:

- 1–4 channels, depending on Preferences
- per-channel probe buttons for selecting breadboard nets
- TIME/DIV, POSITION, VOLTS/DIV, FOCUS, and INTEN controls
- MEAS and CURSORS overlays
- AUTO SET scaling
- CLEAR / RESET to disconnect all scope probes
- waveform thumbnails next to placed CH probes on the board

---

## Supported components

If your schematic uses the standard KiCad libraries, the plugin picks up your components automatically — no manual configuration needed.

**Passives & discretes** — resistors (with colour bands), capacitors (film and electrolytic), inductors, diodes, Zener diodes, LEDs, potentiometers, and common SPST/SPDT/SP3T switches are recognised.

**Transistors** — every BJT, JFET, and MOSFET in the standard `Device:`, `Transistor_BJT:`, and `Transistor_FET:` libraries is supported, whether you use a generic symbol (`Device:NPN`) or a specific part number (`Transistor_BJT:BC547`, `Transistor_BJT:BD140`, …). Detection checks the symbol name, KiCad's `Sim.Device` SPICE field, and the component description, so a part is recognised even if its description has no "NPN"/"PNP" wording. Parts whose schematic pin numbering isn't the default C-B-E (KiCad's `Sim.Pins` field says otherwise) are wired to the correct physical holes automatically instead of being placed with swapped pins.

**ICs** — any U-prefix component with an even pin count is placed as a DIP IC. The following op-amps additionally show named pin labels: TL081 (DIP-8), RC4558 (DIP-8), TL084 (DIP-14), and OPAMP / KiCad Simulation_SPICE (DIP-6, labelled "SIM").

**Modules** — Arduino Nano (+ Every, ESP32, RP2040 Connect, …), Arduino Uno R3, Teensy 4.1, Raspberry Pi Pico, and Raspberry Pi-style 40-pin GPIO headers.

<details>
<summary>Pinout selection for TO-92 transistors</summary>

The tray card for each transistor shows its current pinout (e.g. **C-B-E** or **E-B-C** for a BJT, **G-S-D**, **G-D-S**, or **S-G-D** for a FET). Click **`>`** to cycle through variants before placing.

**Always verify the pinout against your component's datasheet.**

| Type | Default (plugin) | Example parts that need a different variant |
|---|---|---|
| NPN BJT | C-B-E | 2N3904, 2N2222 → E-B-C |
| PNP BJT | C-B-E | 2N3906 → E-B-C |
| N-ch JFET | S-G-D | 2N5457 → D-G-S; other parts may need G-S-D or G-D-S |
| N-ch MOSFET | G-S-D | Parts where pin 1 = Drain (e.g. BS108) → D-G-S; other parts may need G-D-S |
| P-ch MOSFET | G-S-D | Check datasheet for your specific part |
| BS170 | S-G-D | — (fixed, single pinout) |

</details>

---

## Reference

<details>
<summary>Toolbar buttons</summary>

| Button | Action |
|---|---|
| Open netlist | Load a `.net` file manually |
| Save session | Save placements, wires, binding post layout and label positions to `.kicad_bbrd` |
| Update from schematic | Re-export netlist from `.kicad_sch` via `kicad-cli` and reload *(requires KiCad project; not available in standalone mode)* |
| Schematic | Open the schematic in Eeschema |
| Export image | Save the current board view as a PNG or SVG (format set in Preferences) |
| Preferences | Open the Preferences dialog |
| Undo / Redo | Undo or redo board edits |
| Zoom | Zoom in, zoom out, or fit the board in view |
| Rotate view | Rotate the whole canvas 90° for inspecting wiring from another orientation |
| Select | Select, move, resize, or edit placed items |
| Net highlight | Highlight a schematic net by clicking a hole or the MARK column in the net list |
| Ratsnest | Toggle dashed hint lines to matching schematic-net pins while placing a component or wire |
| Wire | Draw a jumper wire; use the colour picker to auto-cycle or fix wire colour |
| Wire style | *Perf/stripboard:* jumper, bare wire (solder side) or solder bridge (adjacent holes) |
| Cut track | *Stripboard / perfboard bus strips:* click a hole or the gap between holes to cut the copper |
| Cut under ICs | *Stripboard:* cut every strip between the pin rows of each placed DIP |
| Delete | Delete components, wires, probes, or annotations |
| Drawing tools | Add line, rectangle, circle, text, or text-box annotations |
| Validate | Check if the breadboard matches the schematic |
| Simulate | Open the SPICE simulation pane |
| Clear warnings | Dismiss `?` / `⚡` validation markers |
| Clear board | Remove all placed components and wires |

</details>

<details>
<summary>Hotkeys</summary>

| Key | Action |
|---|---|
| W | Wire mode |
| D | Delete mode |
| X | Cut-track mode (perf/stripboard) |
| R | Rotate / flip component (during placement or when selected) |
| Esc | Back to Select / Move mode |
| Del / Backspace | Delete selected component, wire, probe, or annotation |
| Right-click on DIP | Rotate 180° (breadboard) / 90° (perf/stripboard) |
| Right-click on binding post | Assign to schematic net |
| Ctrl+O | Open netlist |
| Ctrl+S | Save session |
| Ctrl+L | Load session |
| Ctrl+Z | Undo |
| Ctrl+Y / Ctrl+Shift+Z | Redo |
| Scroll | Zoom in / out |
| Shift+Scroll | Pan vertical |
| Ctrl+Scroll | Pan horizontal |
| Middle drag | Pan |
| Ctrl+Home | Fit view |

</details>

<details>
<summary>Preferences</summary>

Open **File → Preferences…** to configure the plugin. Settings take effect immediately when you click OK. Use **Save as default** to persist them to `~/.config/kicad_bbrd/prefs.json` and restore them automatically on next launch.

### Instruments

| Setting | Description |
|---|---|
| Enable instruments panel | Show or hide the Function generator / Oscilloscope / PSU section in the side panel |
| Auto-assign schematic ground | Automatically assign net `0` or `GND` to instrument grounds when a netlist is loaded |
| Oscilloscope channels | Number of oscilloscope channel rows shown (1–4) |
| PSU channels | Number of PSU channel pairs shown (1–3) |

### Display

| Setting | Description |
|---|---|
| Show signal labels | Draw net names next to holes on the board |
| Show hotkey reference | Show or hide the hotkey reference panel at the bottom of the right side panel |

### Export

| Setting | Description |
|---|---|
| Format | PNG (default) or SVG |

### Board

| Setting | Description |
|---|---|
| Size / layout | `Perfboard` · `Stripboard` (set up in the *Prototype board* column, see [Perfboard & stripboard](#perfboard--stripboard)) · `Mini` (170 holes, no rails) · `Half` (400 holes) · `Full` (830 holes) · `Double` (2× full stacked) · `Triple` (3× full + vertical rails) · `Double Rails` (2× full + side rails) · `Sunny-11` (dual-rail portrait style, fixed 5 binding posts) |
| Split power rails | Electrically disconnect each power rail in the middle |
| Binding posts side | Position of the binding posts: `Left`, `Right`, top left/centre/right, or bottom left/centre/right |
| Number of binding posts | Show 2, 3, or 4 posts, where the layout has room |
| Show baseboard | Draw a coloured panel behind the breadboard(s) |
| Baseboard colour | Fill colour of the baseboard |
| Include branding | Display a logo image alongside the binding posts (on the outer side, away from the board) |
| Branding image | Path to a custom PNG/SVG/JPG image; leave blank to use the built-in default |
| Show binding posts on board | Toggle the circular binding-post terminals on the canvas |

</details>

<details>
<summary>Side panel — binding posts & instruments</summary>

### Binding posts

Binding posts (GND, V1, V2, and optionally V3) can be assigned to schematic nets via the dropdowns or by right-clicking the post. GND is automatically assigned to net `0` (SPICE-style) or `GND` when a netlist is loaded. The validator treats an assigned binding post as an electrical endpoint on that net.

### Instruments

The **Function generator**, **Oscilloscope**, and **Power supply (PSU)** sections let you place optional probe markers on any hole. Each probe can be assigned to a schematic net independently of the binding posts. The instruments panel and the number of channels shown are configurable in **Preferences**.

| Probe | Instrument |
|---|---|
| FG+ | Function generator signal |
| FG⏚ | Function generator ground |
| CH1–CH4 | Oscilloscope channels (1–4 shown, set in Preferences) |
| SC⏚ | Oscilloscope ground |
| PSU1+ / PSU1− | PSU channel 1 positive / negative |
| PSU2+ / PSU2− | PSU channel 2 positive / negative |
| PSU3+ / PSU3− | PSU channel 3 positive / negative |

- Click **Place** to enter placement mode, then click any hole on the board.
- Click **Remove** (same button once placed) to remove the probe.
- In **Delete mode** (D), hover over a probe flag and click to remove it.
- In **Select mode**, drag a probe flag to reposition the label. A leaderline connects the label back to its hole. The label position is saved in the session file.

</details>

<details>
<summary>Drawing annotations</summary>

The right-side drawing toolbar can add:

| Tool | Action |
|---|---|
| Line | Click start, click end |
| Rectangle | Click one corner, click the opposite corner |
| Circle | Click centre, click radius |
| Text | Click position, then enter text |
| Text box | Click two opposite corners, then enter wrapped text |

In Select mode, right-click text or a text box to rotate the text 90° counterclockwise, or select it and press **R**. Double-click to enter an exact angle (0–359°), change text and border colors, or enable a background. Set border width to 0 for no border. A plain label rotates with its background and border. A text box keeps its original bounds while the text rotates inside.

Annotations are saved in `.kicad_bbrd` session files. In Select mode, click an annotation to select it, drag it to move it, drag handles to resize it, double-click to edit properties, and press Delete or Backspace to remove it.

</details>

<details>
<summary>Manual installation</summary>

If the install script doesn't work, you can link or copy the plugin folder manually.

The scripting plugin directory depends on your KiCad version and OS:

| Platform | KiCad 9 | KiCad 10 |
|---|---|---|
| Linux | `~/.local/share/kicad/9.0/scripting/plugins/` | `~/.config/kicad/10.0/scripting/plugins/` |
| macOS | `~/Library/Preferences/kicad/9.0/scripting/plugins/` | `~/Library/Preferences/kicad/10.0/scripting/plugins/` |
| Windows | `%APPDATA%\kicad\9.0\scripting\plugins\` | `%APPDATA%\kicad\10.0\scripting\plugins\` |

> If you are unsure of the exact path, open KiCad and go to **Preferences → Configure Paths…**.

**Linux / macOS:**
```bash
# KiCad 9
ln -s /path/to/kicad-breadboard/plugins/breadboard \
      ~/.local/share/kicad/9.0/scripting/plugins/breadboard

# KiCad 10
ln -s /path/to/kicad-breadboard/plugins/breadboard \
      ~/.config/kicad/10.0/scripting/plugins/breadboard
```

**Windows** (PowerShell, adjust version number):
```powershell
New-Item -ItemType Junction `
  -Path  "$env:APPDATA\kicad\10.0\scripting\plugins\breadboard" `
  -Target "C:\path\to\kicad-breadboard\plugins\breadboard"
```

Or simply **copy** the `plugins/breadboard/` folder into the scripting plugins directory.

</details>

<details>
<summary>Standalone mode</summary>

> Standalone mode is intended for UI development only. For the full workflow use the plugin inside KiCad as described above.

```bash
pip install wxPython
cd /path/to/kicad-breadboard
python -m plugins.breadboard.standalone path/to/circuit.net
```

</details>

<details>
<summary>Tests</summary>

```bash
python3 tests/test_protoboard.py          # perf/stripboard model: grid, strips, cuts, placement, sessions (no wx needed)

# GUI checks run off-screen through the real canvas/window code (needs wxPython,
# e.g. KiCad's bundled one); renders go to tests/gui/out/
cd tests/gui
python3 -B harness.py perf strip bb       # render perfboard, stripboard, vertical strips, breadboard
python3 -B harness.py interact            # drive the mouse/key handlers: place, rotate, drag, wire styles, cuts, undo, sessions
python3 -B cache_check.py                 # cached vs uncached board paint, 1x and 2x scale
python3 -B perf_check.py                  # repaint timings on large boards
```

</details>

---

## Troubleshooting

<details>
<summary>macOS: "Update from schematic" says kicad-cli not found</summary>

When KiCad is launched from Finder, the Dock, or Spotlight, macOS does not pass your shell `PATH` to the application. The plugin handles this automatically by falling back to the standard KiCad install location (`/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli`).

If you installed KiCad somewhere other than `/Applications` the fallback will not find it either. In that case, launch KiCad from Terminal instead:

```bash
open -a KiCad
```

This passes your shell environment (including `PATH`) to KiCad and the plugin will find `kicad-cli` normally.

</details>

---

Made with ♥ by [nacho.works](https://nacho.works) and [University of Antwerp](https://www.uantwerpen.be/en/about-uantwerp/faculties/faculty-of-applied-engineering/), Belgium.
