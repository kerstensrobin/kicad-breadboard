"""
Save / load breadboard sessions to / from JSON.

File format (version 1):
{
  "version": 1,
  "netlist": "/absolute/path/to/project.net",
  "terminals": {"GND": "0", "V1": "/Vplus"},
  "placements": [
    {"ref": "R1", "type_id": "R", "flipped": false,
     "pins": [[1, ["tie", 10, "e"]], [2, ["tie", 15, "e"]]]}
  ],
  "wires": [
    {"h1": ["tie", 5, "a"], "h2": ["rail", "top_plus", 3], "color": "#e8c020"}
  ]
}

Prototype boards add, under "board":
  "proto": {"cols": 30, "rows": 20, "strip_dir": "h", "segment": 0, "bus_rows": 0},
  "cuts":  [[12, 4, "hole"], [7, 9, "gap"]]
and grid holes serialise as ["grid", col, row]. Wires may carry
"style": "bare" | "bridge" (absent = "jumper").
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

from .breadboard import (
    Breadboard, PlacedComponent, Wire,
    TieHole, RailHole, Terminal, ModulePin, Hole,
    GridHole, ProtoSpec, StripCut, PROTO_LAYOUTS, WIRE_STYLES,
    TERMINAL_NAMES, PROBE_NAMES,
)

SESSION_VERSION = 1


# ---------------------------------------------------------------------------
# Hole serialisation helpers
# ---------------------------------------------------------------------------

def _hole_to_json(h: Hole) -> list:
    if isinstance(h, TieHole):
        # Omit section when 0 for backward compatibility
        return ['tie', h.col, h.row] if h.section == 0 else ['tie', h.col, h.row, h.section]
    if isinstance(h, RailHole):
        return ['rail', h.rail, h.index] if h.section == 0 else ['rail', h.rail, h.index, h.section]
    if isinstance(h, Terminal):
        return ['terminal', h.name]
    if isinstance(h, ModulePin):
        return ['module', h.ref, h.pin]
    if isinstance(h, GridHole):
        return ['grid', h.col, h.row]
    raise TypeError(f"Unknown hole type: {type(h)}")


def _hole_from_json(data: list) -> Hole:
    kind = data[0]
    if kind == 'tie':
        section = data[3] if len(data) > 3 else 0
        return TieHole(col=data[1], row=data[2], section=section)
    if kind == 'rail':
        section = data[3] if len(data) > 3 else 0
        return RailHole(rail=data[1], index=data[2], section=section)
    if kind == 'terminal':
        return Terminal(name=data[1])
    if kind == 'module':
        return ModulePin(ref=data[1], pin=int(data[2]))
    if kind == 'grid':
        return GridHole(col=int(data[1]), row=int(data[2]))
    raise ValueError(f"Unknown hole kind: {kind!r}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def save_session(board: Breadboard, netlist_path: Optional[str], path: str,
                 annotations: Optional[list] = None, *,
                 layout_options: Optional[dict] = None,
                 voltage_offsets: Optional[dict] = None) -> None:
    """Serialise the current board state to a .kicad_bbrd JSON file."""
    doc: Dict[str, Any] = {
        'version': SESSION_VERSION,
        'netlist': netlist_path or '',
        'board': {'layout': board.layout, 'rail_split': board.rail_split},
        'terminals': {},
        'placements': [],
        'wires': [],
    }

    if layout_options:
        doc['board']['layout_options'] = layout_options
    if voltage_offsets:
        doc['voltage_offsets'] = voltage_offsets

    if board.proto is not None:
        doc['board']['proto'] = board.proto.to_json()
        if board.cuts:
            doc['board']['cuts'] = sorted(c.to_json() for c in board.cuts)

    for name in TERMINAL_NAMES:
        net = board.get_terminal_net(name)
        if net:
            doc['terminals'][name] = net

    for ref, placed in board.placements.items():
        entry: Dict[str, Any] = {
            'ref': ref,
            'type_id': placed.type_id,
            'flipped': placed.flipped,
            'pins': [
                [pin_num, _hole_to_json(hole)]
                for pin_num, hole in sorted(placed.pin_holes.items())
            ],
        }
        if placed.led_color:
            entry['led_color'] = placed.led_color
        doc['placements'].append(entry)

    for wire in board.wires:
        entry = {
            'h1': _hole_to_json(wire.h1),
            'h2': _hole_to_json(wire.h2),
            'color': wire.color,
        }
        if wire.mid_point:
            entry['mid'] = list(wire.mid_point)
        if wire.style != 'jumper':
            entry['style'] = wire.style
        doc['wires'].append(entry)

    probes = {}
    for name in PROBE_NAMES:
        hole   = board.get_probe_hole(name)
        net    = board.get_probe_net(name)
        offset = board.get_probe_label_offset(name)
        if hole is not None or net:
            probes[name] = {
                'hole':   _hole_to_json(hole) if hole is not None else None,
                'net':    net,
                'offset': list(offset),
            }
    if probes:
        doc['probes'] = probes

    if board.module_positions:
        doc['module_positions'] = {
            ref: list(pos) for ref, pos in board.module_positions.items()
        }

    if annotations:
        doc['annotations'] = annotations   # already JSON-serialisable dicts

    Path(path).write_text(json.dumps(doc, indent=2), encoding='utf-8')


def load_session(path: str) -> Dict[str, Any]:
    """
    Load a .kicad_bbrd file and return a dict with:
      'netlist_path': str
      'board': Breadboard  (restored state)

    Raises ValueError on format errors.
    """
    raw = json.loads(Path(path).read_text(encoding='utf-8'))

    version = raw.get('version', 0)
    if version != SESSION_VERSION:
        raise ValueError(f"Unsupported session version {version} (expected {SESSION_VERSION})")

    # Migrate legacy 'A{n}' module refs → 'MCU{n}'
    _MODULE_TYPES = frozenset({'RPi_Pico', 'Arduino_Nano'})
    ref_rename: Dict[str, str] = {}
    for p in raw.get('placements', []):
        m = re.match(r'^A(\d+)$', p.get('ref', ''))
        if m and p.get('type_id') in _MODULE_TYPES:
            ref_rename[p['ref']] = 'MCU' + m.group(1)
    if ref_rename:
        for p in raw.get('placements', []):
            p['ref'] = ref_rename.get(p['ref'], p['ref'])
        raw['module_positions'] = {ref_rename.get(k, k): v
                                   for k, v in raw.get('module_positions', {}).items()}
        for w in raw.get('wires', []):
            for key in ('h1', 'h2'):
                h = w.get(key)
                if isinstance(h, list) and len(h) >= 2 and h[0] == 'module':
                    h[1] = ref_rename.get(h[1], h[1])

    board_cfg = raw.get('board', {})
    layout = board_cfg.get('layout', 'full')
    proto = ProtoSpec.from_json(board_cfg.get('proto')) if layout in PROTO_LAYOUTS else None
    board = Breadboard(layout=layout, proto=proto,
                       rail_split=board_cfg.get('rail_split', True))
    for c in board_cfg.get('cuts', []) if proto is not None else []:
        try:
            board.add_cut(StripCut.from_json(c))
        except (TypeError, ValueError, IndexError):
            pass

    for name, net in raw.get('terminals', {}).items():
        if name in TERMINAL_NAMES and net:
            board.assign_terminal(name, net)

    for p in raw.get('placements', []):
        pin_holes = {int(pin): _hole_from_json(hole) for pin, hole in p['pins']}
        placed = PlacedComponent(
            ref=p['ref'],
            type_id=p['type_id'],
            pin_holes=pin_holes,
            flipped=int(p.get('flipped', 0)),
            led_color=p.get('led_color', ''),
        )
        board.place(placed)

    for w in raw.get('wires', []):
        wire = board.add_wire(_hole_from_json(w['h1']), _hole_from_json(w['h2']), w.get('color', '#e8c020'),
                              style=w.get('style', 'jumper'))
        mid = w.get('mid')
        if mid and len(mid) == 2:
            wire.mid_point = (int(mid[0]), int(mid[1]))

    for name, info in raw.get('probes', {}).items():
        if name in PROBE_NAMES:
            if info.get('hole'):
                board.place_probe(name, _hole_from_json(info['hole']))
            if info.get('net'):
                board.assign_probe_net(name, info['net'])
            off = info.get('offset')
            if off and len(off) == 2:
                board.set_probe_label_offset(name, int(off[0]), int(off[1]))

    for ref, pos in raw.get('module_positions', {}).items():
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            board.set_module_position(ref, int(pos[0]), int(pos[1]))

    options = board_cfg.get('layout_options', {})
    layout_options = {}
    if isinstance(options, dict):
        side = options.get('binding_post_side')
        if side in ('left', 'right', 'top_left', 'top_center', 'top_right',
                    'bottom_left', 'bottom_center', 'bottom_right'):
            layout_options['binding_post_side'] = side
        count = options.get('num_terminals')
        if type(count) is int and count in (2, 3, 4):
            layout_options['num_terminals'] = count
        for key in ('show_binding_posts', 'show_branding'):
            if isinstance(options.get(key), bool):
                layout_options[key] = options[key]
    if board.layout == 'sunny-11':
        layout_options['num_terminals'] = 5

    offsets = raw.get('voltage_offsets', {})
    return {
        'layout_options': layout_options,
        'voltage_offsets': {
            name: tuple(pos) for name, pos in offsets.items()
            if isinstance(pos, list) and len(pos) == 2
            and all(type(v) is int and abs(v) < 1000000 for v in pos)
        } if isinstance(offsets, dict) else {},
        'netlist_path': raw.get('netlist', '') or None,
        'board': board,
        'board_layout': board_cfg.get('layout', 'full'),
        'annotations': raw.get('annotations', []),
    }
