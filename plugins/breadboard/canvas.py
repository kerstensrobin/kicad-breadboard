"""
Breadboard canvas — wxPython panel that renders the breadboard and handles
all student interaction: drag-drop component placement, wire drawing, deletion.

Coordinate system
-----------------
Canvas pixels are computed from breadboard addresses by CanvasLayout.
  x  increases rightward  (column direction)
  y  increases downward

Layout (top to bottom):
  MARGIN
  Top power rails  (top_plus = red, top_minus = blue)
  RAIL_GAP
  Top tie-strip bank (rows a–e)
  CENTER_GAP   (the physical gap between the two banks)
  Bottom tie-strip bank (rows f–j)
  RAIL_GAP
  Bottom power rails (bot_plus = red, bot_minus = blue)
  MARGIN

Terminals (GND, V1, V2) are drawn as labelled boxes on the left side.

Interaction modes
-----------------
  MODE_SELECT  : left-click selects / moves placed components
  MODE_WIRE    : first click = wire start, second click = wire end
  MODE_DELETE  : left-click on a component or wire removes it

Placement flow (replaces drag-drop)
------------------------------------
  Click a card in the tray → canvas.begin_place(comp_def, ref) is called.
  A ghost preview follows the mouse.  Left-click on a valid hole places the
  component.  Right-click or Escape cancels.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

import wx

_HERE = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_BRAND_IMAGE = os.path.join(_HERE, 'resources', 'kicad_bbrd.png')


def _make_gc(dc: 'wx.DC') -> 'wx.GraphicsContext | None':
    """Return a GraphicsContext for dc, or None if dc doesn't support it (e.g. SVGFileDC)."""
    try:
        return wx.GraphicsContext.Create(dc)
    except Exception:
        return None


def _transparent_brush() -> 'wx.Brush':
    return wx.Brush(wx.Colour(0, 0, 0, 0), wx.BRUSHSTYLE_TRANSPARENT)


_TO92_BASE_TYPES = frozenset({'NPN', 'PNP', 'JFET_N', 'JFET_P', 'BS170', 'NMOS', 'PMOS'})


def _is_to92_type(type_id: str) -> bool:
    """True for TO-92-style 3-pin parts, including per-symbol pin-order
    variants dynamically registered by guess_type_id's _pin_order_type_id
    (e.g. 'PNP_ECB' for a BJT, or 'JFET_N_DGS' for a JFET whose schematic
    pin numbering doesn't match the base ComponentDef's assumed order) —
    those still render as the same TO-92 body as their base type."""
    return type_id in _TO92_BASE_TYPES or type_id.startswith(
        ('NPN_', 'PNP_', 'JFET_N_', 'JFET_P_', 'NMOS_', 'PMOS_'))


def _parse_svg_size(path: str):
    """Return (width, height) from SVG viewBox attribute, or (100.0, 100.0) as fallback."""
    import re
    try:
        with open(path) as _f:
            _data = _f.read(1024)
        _m = re.search(r'viewBox=["\'][\d.eE+\- ]+ ([\d.eE+\-]+) ([\d.eE+\-]+)["\']', _data)
        if _m:
            return float(_m.group(1)), float(_m.group(2))
    except Exception:
        pass
    return 100.0, 100.0

from .model import (
    Breadboard, PlacedComponent, Wire,
    TieHole, RailHole, Terminal, ModulePin, Hole,
    GridHole, ProtoSpec, StripCut, PROTO_LAYOUTS, grid_row_label,
    grid_place, grid_anchor_pin, default_turns, dip_row_span, auto_dip_cuts,
    rotate_offset,
    COLUMNS, HALF_COLUMNS, MINI_COLUMNS, TOP_ROWS, BOT_ROWS, ALL_ROWS,
    RAIL_NAMES, VERT_RAIL_NAMES, RAIL_LEN, VERT_RAIL_LEN_PER_SECTION, RAIL_SPLIT, TERMINAL_NAMES,
    RAILLESS_LAYOUTS,
    SUNNY11_UPPER_COLS, SUNNY11_UPPER_RAIL_LEN, SUNNY11_LOWER_COLS,
    SUNNY11_LOWER_RAIL_LEN, SUNNY11_LOWER_ROWS,
    PROBE_NAMES, PROBE_META,
    ComponentDef, ALL_DEFS,
    Netlist, guess_type_id,
    validate, IssueKind,
    RPi_PIN_NAMES_LONG,
    ARDUINO_UNO_FN_NAMES,
)

from .model.validator import schematic_pin_holes
from .model.text_geometry import rotate_point
from .model.annotation_geometry import textbox_layout

# ---------------------------------------------------------------------------
# Layout constants (pixels)
# ---------------------------------------------------------------------------
PITCH = 18          # distance between adjacent holes
HOLE_R = 3          # hole dot radius

# Free-floating PCB module geometry (Arduino Nano, RPi Pico, …)
# Modules are drawn HORIZONTALLY: pins run along the top and bottom edges,
# the long axis is left-right, and the USB connector protrudes from the left.
#
#    [USB] ┌─────────────────────────────────────────┐
#          │ ▪ ▪ ▪ ▪ ▪  top pins (labels above)  ▪ ▪ │
#          │        Board Name / Ref               │
#          │ ▪ ▪ ▪ ▪ ▪  bot pins (labels below)  ▪ ▪ │
#          └─────────────────────────────────────────┘
#
MODULE_PIN_PITCH = 18   # horizontal pitch between adjacent header pins
MODULE_BODY_H    = 38   # default body height between the two pin-row centres
MODULE_BODY_PAD  = 5    # body extends this many px beyond the outermost pin
MODULE_PIN_R     = 4    # header pad circle radius
MODULE_LABEL_GAP = 4    # gap between pad edge and label text
MODULE_HEADER_H  = 10   # height of the black header strip along each long edge

_RPi_BOARD_H         = 140  # total RPi board height for landscape orientation
_RPi_PORTRAIT_PITCH  = 10  # pin pitch for portrait orientations (smaller than 18 to keep board compact)

# Per-module connector specs reserved for future use; Nano USB is drawn inline.
_MODULE_CONNECTORS: Dict[str, tuple] = {}
RAIL_H = 18         # height of each power rail colour strip
RAIL_GAP = 18       # gap between rail area and tie-strip area
CENTER_GAP = 28     # gap between top and bottom tie-strip banks
MARGIN = 20         # outer margin
SECTION_GAP = 0     # stacked board sections touch — no gap between them
VERT_STRIP_X = 54   # x-width allocated for the two vertical rails (triple layout)
BRAND_STRIP = 80    # extra space (px) added on the binding-post side for the brand image

# Per-type inner body height (px between top and bottom pin-row centres).
_MODULE_BODY_H: Dict[str, int] = {
    'Arduino_Nano': 3 * PITCH,  # rows three grid-steps apart — aligns to hole grid in any rotation
    'Arduino_Uno':  4 * PITCH,  # rows four grid-steps apart — aligns to hole grid in any rotation
    'RPi_Pico':     5 * PITCH + CENTER_GAP,  # rows five grid-steps apart, spanning the centre gap — aligns to hole grid in any rotation
    'Raspberry_Pi_4':   PITCH,  # rows one grid-step apart — aligns to hole grid in any rotation
}

# sunny-11: the two upper tie-blocks are rendered transposed relative to every
# other layout (columns run vertically, bank-rows run horizontally) and sit
# side by side, portrait-oriented.
SUNNY11_GAP = CENTER_GAP        # horizontal gap between the a-e/f-j banks
SUNNY11_BLOCK_GAP_X = SUNNY11_GAP  # gap between the V1 and V2 blocks — the same
                                    # width as the internal a-e/f-j dividers, not
                                    # a wider seam, matching the real board
SUNNY11_BLOCK_GAP_Y = 36        # gap between the upper blocks and the lower block

# Prototype boards (perfboard / stripboard): margin of bare board between
# the outermost hole centres and the board edge — room for the row/column
# labels and the corner mounting holes.
PROTO_EDGE = 40
PROTO_PAD_R = 6         # copper pad radius (≈1.7 mm pad at 0.1" pitch)
PROTO_DRILL_R = 2       # drilled hole radius
PROTO_STRIP_W = 14      # stripboard copper strip width
PROTO_MOUNT_R = 7       # corner mounting hole radius

# Visual presets for the prototype boards (keys used in prefs / the dialog).
PROTO_BOARD_COLORS = {
    'perfboard':  '#2f6b3f',   # green solder-masked FR-4
    'stripboard': '#c8a165',   # SRBP / phenolic, the classic Veroboard tan
}
PROTO_FINISHES = {
    # name: (pad / strip colour, darker edge colour)
    'tin':    ('#c9cdd1', '#8e9399'),
    'copper': ('#d08a4e', '#9a5a2a'),
    'gold':   ('#d9b44a', '#9c7c24'),
}

# Binding posts (circular)
TERM_R = 30         # radius of binding-post circle
TERM_CX = TERM_R + 8   # x-centre of all binding posts (from canvas left edge)
TERM_COLORS = {
    'GND': ('#3a3a3a', '#707070'),   # (body colour, highlight ring colour)
    'V1':  ('#bb2020', '#ee7070'),
    'V2':  ('#1a7a30', '#55bb66'),
    'V3':  ('#1a5a8a', '#4499cc'),
    'V4':  ('#7a3a9a', '#b070d0'),
}

WIRE_COLORS = [
    '#e8c020',  # yellow
    '#991111',  # red
    '#1133aa',  # blue
    '#20c040',  # green
    '#e08020',  # orange
    '#c020c0',  # purple
    '#20c0c0',  # cyan
    '#808080',  # grey
    '#111111',  # black
]

MODE_SELECT        = 'select'
MODE_WIRE          = 'wire'
MODE_DELETE        = 'delete'
MODE_PROBE         = 'probe'
MODE_NET_HIGHLIGHT = 'net_highlight'
MODE_NET_PROBE     = 'net_probe'
MODE_DRAW_LINE     = 'draw_line'
MODE_DRAW_RECT     = 'draw_rect'
MODE_DRAW_TEXT     = 'draw_text'
MODE_DRAW_CIRCLE   = 'draw_circle'
MODE_DRAW_TEXTBOX  = 'draw_textbox'
MODE_CUT           = 'cut'          # stripboard: toggle track cuts

_DRAW_MODES = frozenset({MODE_DRAW_LINE, MODE_DRAW_RECT, MODE_DRAW_TEXT,
                         MODE_DRAW_CIRCLE, MODE_DRAW_TEXTBOX})


@dataclass
class DrawLine:
    x1: float; y1: float; x2: float; y2: float
    color: str = '#333333'; width: int = 2

@dataclass
class DrawRect:
    x1: float; y1: float; x2: float; y2: float
    color: str = '#333333'; width: int = 2
    fill: bool = False; fill_color: str = '#dddddd'

@dataclass
class DrawText:
    x: float; y: float; text: str
    color: str = '#222222'; font_size: int = 11
    bold: bool = False; italic: bool = False
    angle: int = 0
    fill: bool = False
    fill_color: str = '#fffbe6'
    border_color: str = '#333333'
    width: int = 0

    @property
    def padding(self):
        return 4 + self.width / 2 if self.fill or self.width else 0


@dataclass
class DrawCircle:
    cx: float; cy: float; r: float
    color: str = '#333333'; width: int = 2
    fill: bool = False; fill_color: str = '#dddddd'

@dataclass
class DrawTextBox:
    x1: float; y1: float; x2: float; y2: float
    text: str = ''
    color: str = '#333333'; width: int = 1
    fill: bool = True; fill_color: str = '#fffbe6'
    font_size: int = 10; bold: bool = False; italic: bool = False
    text_color: str = '#222222'
    angle: int = 0


# ---------------------------------------------------------------------------
# Resistor colour-band helpers
# ---------------------------------------------------------------------------

_BAND_COLORS = [
    '#111111',  # 0  Black
    '#8B3A0F',  # 1  Brown
    '#CC2200',  # 2  Red
    '#FF7700',  # 3  Orange
    '#CCAA00',  # 4  Yellow
    '#226600',  # 5  Green
    '#2244AA',  # 6  Blue
    '#882288',  # 7  Violet
    '#777777',  # 8  Grey
    '#F8F8F8',  # 9  White
]
_GOLD   = '#D4AA00'
_SILVER = '#C8C8C8'


def _parse_ohms(value_str: str) -> Optional[float]:
    """Parse a KiCad resistance value string to ohms, or None if unparseable."""
    import re
    s = value_str.strip()
    # Strip trailing Ω / ohm / R (unit indicator)
    s = re.sub(r'[ΩΩ]$', '', s).strip()
    s = re.sub(r'(?i)ohm$', '', s).strip()

    # "4k7" / "4K7" style (multiplier in middle, e.g. 4.7 kΩ)
    m = re.match(r'^(\d+(?:\.\d+)?)[kK](\d*)$', s)
    if m:
        major = float(m.group(1))
        minor = float('0.' + m.group(2)) if m.group(2) else 0
        return (major + minor) * 1e3

    m = re.match(r'^(\d+(?:\.\d+)?)[mM](\d*)$', s)
    if m:
        major = float(m.group(1))
        minor = float('0.' + m.group(2)) if m.group(2) else 0
        return (major + minor) * 1e6

    # "4R7" decimal-separator style (4.7 Ω)
    m = re.match(r'^(\d+)[Rr](\d+)$', s)
    if m:
        return float(m.group(1)) + float(m.group(2)) / (10 ** len(m.group(2)))

    # Plain numeric with optional trailing multiplier letter
    for suffix, mult in (('K', 1e3), ('k', 1e3), ('M', 1e6), ('G', 1e9)):
        if s.endswith(suffix):
            try:
                return float(s[:-1]) * mult
            except ValueError:
                pass

    # Trailing R is just the ohm unit
    s = re.sub(r'[Rr]$', '', s)
    try:
        return float(s)
    except ValueError:
        return None


def _resistor_bands(ohms: float) -> Optional[Tuple[str, str, str, str]]:
    """Return (band1, band2, band3_multiplier, band4_tolerance) as hex colours."""
    if ohms <= 0:
        return None
    exp = int(math.floor(math.log10(ohms)))
    d1  = int(ohms / 10 ** exp)
    d2  = int(round(ohms / 10 ** (exp - 1))) % 10
    d1  = max(0, min(9, d1))
    d2  = max(0, min(9, d2))
    mult = exp - 1

    if mult < -2 or mult > 9:
        return None
    c3 = _SILVER if mult == -2 else (_GOLD if mult == -1 else _BAND_COLORS[mult])
    return _BAND_COLORS[d1], _BAND_COLORS[d2], c3, _GOLD   # gold = ±5 %


_R_END_HH = 6.5   # end-cap half-height (13 px full)
_R_CAP_W  = 9.0   # end-cap width (each side inward from body edge)
_R_MID_HH = 4.5   # middle bar half-height (9 px full)
_R_CAP_R  = 4.0   # end-cap corner radius (must be < _R_CAP_W/2 = 4.5)


def _res_body_half_height(x: float, body_half: float) -> float:
    """Half-height of the dumbbell resistor body at local x (origin at centre)."""
    return _R_END_HH if abs(x) > body_half - _R_CAP_W else _R_MID_HH


def _make_res_path(gc, body_half: float):
    """Outer contour of the dumbbell resistor shape as a single closed GraphicsPath."""
    r, bh, cw, eh, mh = _R_CAP_R, body_half, _R_CAP_W, _R_END_HH, _R_MID_HH
    # S-curve width at each cap↔bar junction — capped so it fits between the end-cap
    # corner arc and the far edge of the middle bar.
    S = max(0.0, min((eh - mh) * 2.0, bh - cw - r))
    p = gc.CreatePath()
    p.MoveToPoint(-bh + r, -eh)
    p.AddArc(-bh + r, -eh + r, r, -math.pi / 2, -math.pi, False)   # TL
    p.AddLineToPoint(-bh, eh - r)
    p.AddArc(-bh + r,  eh - r, r,  math.pi,      math.pi / 2, False)  # BL
    # Bottom: cap → S-curve → bar → S-curve → cap
    p.AddLineToPoint(-bh + cw - S, eh)
    p.AddCurveToPoint(-bh + cw, eh,  -bh + cw, mh,  -bh + cw + S, mh)
    p.AddLineToPoint( bh - cw - S, mh)
    p.AddCurveToPoint( bh - cw, mh,   bh - cw, eh,   bh - cw + S, eh)
    p.AddLineToPoint( bh - r,  eh)
    p.AddArc( bh - r,  eh - r, r,  math.pi / 2,  0,           False)  # BR
    p.AddLineToPoint( bh, -eh + r)
    p.AddArc( bh - r, -eh + r, r,  0,            -math.pi / 2, False)  # TR
    # Top: cap → S-curve → bar → S-curve → cap
    p.AddLineToPoint( bh - cw + S, -eh)
    p.AddCurveToPoint( bh - cw, -eh,   bh - cw, -mh,   bh - cw - S, -mh)
    p.AddLineToPoint(-bh + cw + S, -mh)
    p.AddCurveToPoint(-bh + cw, -mh,  -bh + cw, -eh,  -bh + cw - S, -eh)
    p.CloseSubpath()
    return p


# ---------------------------------------------------------------------------
# Layout helper
# ---------------------------------------------------------------------------

class CanvasLayout:
    """
    Maps breadboard addresses to canvas pixel coordinates.

    Supports all four board layouts (half / full / double / triple) and
    all four binding-post positions (left / right / top / bottom).
    """

    def __init__(self, board_layout: str = 'full', binding_post_side: str = 'left',
                 show_branding: bool = False, rail_split: bool = True,
                 num_terminals: int = 3, proto: Optional[ProtoSpec] = None):
        self.solder_side = False
        # Normalize legacy 'top'/'bottom' → 'top_right'/'bottom_right'
        if binding_post_side == 'top':    binding_post_side = 'top_right'
        if binding_post_side == 'bottom': binding_post_side = 'bottom_right'
        _is_top    = binding_post_side.startswith('top_')
        _is_bottom = binding_post_side.startswith('bottom_')
        _is_left   = binding_post_side == 'left'
        _is_right  = binding_post_side == 'right'
        _is_horiz  = _is_left or _is_right
        _h_align   = binding_post_side.rsplit('_', 1)[-1] if (_is_top or _is_bottom) else ''
        self.board_layout      = board_layout
        self.binding_post_side = binding_post_side
        self.rail_split        = rail_split
        self.show_branding     = show_branding
        self.num_terminals     = num_terminals
        self.proto: Optional[ProtoSpec] = None
        if board_layout in PROTO_LAYOUTS:
            self._init_proto(proto if proto is not None else ProtoSpec(),
                             binding_post_side, show_branding, num_terminals)
            return
        if board_layout == 'sunny-11':
            self._init_sunny11()
            return
        _col_map = {'mini': MINI_COLUMNS, 'half': HALF_COLUMNS}
        self.columns  = _col_map.get(board_layout, COLUMNS)
        self.sections = {'half': 1, 'full': 1, 'double': 2, 'triple': 3, 'double_rails': 2}.get(board_layout, 1)
        self.has_rails = board_layout not in RAILLESS_LAYOUTS
        _rail_len_map = {'half': 24}   # 24 holes/rail: cols 2–29, 1-col padding each end
        self.rail_len  = _rail_len_map.get(board_layout, min(RAIL_LEN, self.columns)) if self.has_rails else 0

        # --- Relative y layout for one section (relative to section top = 0) ---
        self._row_rel: Dict[str, int] = {}
        self._rail_rel: Dict[str, int] = {}

        if self.has_rails:
            top_minus_rel = MARGIN // 2   # built-in top padding — same spacing in every section
            top_plus_rel  = top_minus_rel + RAIL_H + 2
            tie_top_rel   = top_plus_rel  + RAIL_H + RAIL_GAP
            for i, row in enumerate(TOP_ROWS):
                self._row_rel[row] = tie_top_rel + i * PITCH
            tie_bot_rel = self._row_rel['e'] + PITCH + CENTER_GAP
            for i, row in enumerate(BOT_ROWS):
                self._row_rel[row] = tie_bot_rel + i * PITCH
            bot_plus_rel  = self._row_rel['j'] + RAIL_GAP
            bot_minus_rel = bot_plus_rel + RAIL_H + 2
            self._rail_rel = {
                'top_plus':  top_plus_rel  + RAIL_H // 2,
                'top_minus': top_minus_rel + RAIL_H // 2,
                'bot_plus':  bot_plus_rel  + RAIL_H // 2,
                'bot_minus': bot_minus_rel + RAIL_H // 2,
            }
            self._section_body_h = bot_minus_rel + RAIL_H + MARGIN
        else:
            # Mini: no rails — just tie strips with equal top and bottom margins
            tie_top_rel = MARGIN // 2
            for i, row in enumerate(TOP_ROWS):
                self._row_rel[row] = tie_top_rel + i * PITCH
            tie_bot_rel = self._row_rel['e'] + PITCH + CENTER_GAP
            for i, row in enumerate(BOT_ROWS):
                self._row_rel[row] = tie_bot_rel + i * PITCH
            self._section_body_h = self._row_rel['j'] + MARGIN // 2 + 4

        # --- Section vertical offsets ---
        # Extra space reserved above/below when binding posts are on top/bottom
        # Extra MARGIN added so terminals have breathing room before the board body
        _post_extra = TERM_R * 2 + MARGIN * 2
        top_extra = _post_extra if _is_top    else 0
        bot_extra = _post_extra if _is_bottom else 0
        self._section_top = [
            MARGIN + top_extra + s * (self._section_body_h + SECTION_GAP)
            for s in range(self.sections)
        ]
        self.total_height = self._section_top[-1] + self._section_body_h + MARGIN + bot_extra

        # Backward-compat aliases (section 0)
        self._row_y  = {row:  self._section_top[0] + off for row, off in self._row_rel.items()}
        self._rail_y = {rail: self._section_top[0] + off for rail, off in self._rail_rel.items()}

        # --- x layout ---
        vert_space = VERT_STRIP_X if board_layout in ('triple', 'double_rails') else 0
        _brand = BRAND_STRIP if show_branding else 0
        _brand_gap = 8   # gap between branding strip and the nearest post edge
        _POST_BOARD_GAP = 40  # gap between post edge and nearest board body edge

        # Binding-post x-centre — computed before board_left so the left-side
        # case can push the board right by the correct amount.
        # Layout for left:  [MARGIN] [brand?+gap?] [post] [gap] [board…]
        # Layout for right: [board…] [gap] [post] [gap?+brand?] [MARGIN]
        if _is_left:
            term_cx = MARGIN + (_brand + _brand_gap if _brand else 0) + TERM_R
            self.board_left = term_cx + TERM_R + _POST_BOARD_GAP + vert_space
        else:
            # board rect is drawn from (board_left − PITCH − MARGIN//2); keep
            # that left edge at least MARGIN from the canvas edge (x = 0).
            self.board_left = MARGIN + PITCH + MARGIN // 2 + vert_space

        board_right = self.board_left + (self.columns - 1) * PITCH

        if _is_right:
            term_cx = board_right + TERM_R + _POST_BOARD_GAP

        # --- Binding post positions ---
        _large_board = board_layout in ('double', 'triple', 'double_rails')
        _max_terms = 4 if (not _is_horiz or _large_board) else 3
        _active_terminals = TERMINAL_NAMES[:max(2, min(num_terminals, _max_terms))]
        n = len(_active_terminals)
        if _is_horiz:
            v_margin = int(self.total_height * 0.18)
            spacing  = (self.total_height - 2 * v_margin) // max(1, n - 1)
            self._term_pos = {
                name: (term_cx, v_margin + i * spacing)
                for i, name in enumerate(_active_terminals)
            }
        else:
            h_spacing = TERM_R * 3 + 12
            if _h_align == 'left':
                start_x = self.board_left + TERM_R
            elif _h_align == 'center':
                start_x = (self.board_left + board_right) // 2 - (n - 1) * h_spacing // 2
            else:  # 'right'
                start_x = board_right - (n - 1) * h_spacing - TERM_R
            term_y = (MARGIN // 2 + TERM_R + 4) if _is_top \
                     else (self.total_height - bot_extra + MARGIN // 2 + TERM_R + 4)
            self._term_pos = {
                name: (start_x + i * h_spacing, term_y)
                for i, name in enumerate(_active_terminals)
            }

        # Legacy _term_y for any code still using it
        self._term_y = {name: pos[1] for name, pos in self._term_pos.items()}

        # --- Vertical rails (triple and double_rails layouts) ---
        if board_layout in ('triple', 'double_rails'):
            vert_rail_len = self.sections * VERT_RAIL_LEN_PER_SECTION
            # Left rails: between binding posts (left side) and board, or at left margin
            if _is_left:
                vrl = term_cx + TERM_R + 8
            else:
                vrl = MARGIN
            self._vert_rail_cx: Dict[str, int] = {
                'vert_plus':  vrl + PITCH,
                'vert_minus': vrl + PITCH * 2,
            }
            # Right rails (double_rails only): mirror the left-side gap exactly.
            # Compute the actual gap between the left rail background panel and the
            # board body, then apply the same gap on the right.
            if board_layout == 'double_rails':
                _sw2 = (PITCH - 4) // 2
                _board_vis_left  = self.board_left - PITCH - MARGIN // 2
                _left_gap = _board_vis_left - (vrl + 2 * PITCH + _sw2 + 4)
                _board_vis_right = board_right + PITCH + MARGIN // 2
                vrr = _board_vis_right + _left_gap - PITCH + _sw2 + 4
                self._vert_rail_cx['vert_right_plus']  = vrr + PITCH
                self._vert_rail_cx['vert_right_minus'] = vrr + PITCH * 2
            # Distribute holes across the stacked-board height (not full canvas height),
            # with an inset of MARGIN so the top/bottom holes clear the +/− symbols.
            boards_top    = self._section_top[0] - MARGIN // 2
            boards_bottom = self._section_top[-1] + self._section_body_h
            hole_pad = MARGIN
            span = (boards_bottom - hole_pad) - (boards_top + hole_pad)
            step = span // max(1, vert_rail_len - 1)
            self._vert_hole_y: List[int] = [boards_top + hole_pad + i * step for i in range(vert_rail_len)]
        else:
            self._vert_rail_cx = {}
            self._vert_hole_y  = []

        # Module pin pixel positions (populated by BreadboardCanvas after placement)
        self._module_pin_xy: Dict[Tuple[str, int], Tuple[int, int]] = {}

        # --- Total width ---
        right_edge = board_right + PITCH + MARGIN // 2
        if board_layout == 'double_rails':
            right_edge = self._vert_rail_cx['vert_right_minus'] + PITCH // 2
        if _is_right:
            # posts sit right of board; brand (if any) sits right of posts
            right_edge = term_cx + TERM_R + (_brand_gap + _brand if _brand else 0)
        self._total_width = right_edge + MARGIN

        # --- Branding rect (only when show_branding=True) ---
        # Always placed on the outer side of the binding posts:
        #   left  → brand is left of posts  (between left canvas edge and post)
        #   right → brand is right of posts (between post and right canvas edge)
        #   top/bottom → brand is left of posts within the same margin strip
        _max_brand = TERM_R * 12
        if show_branding:
            if _is_left:
                bx = MARGIN
                bw = term_cx - TERM_R - _brand_gap - MARGIN
                bh = min(_max_brand, self.total_height - 2 * MARGIN)
                by = (self.total_height - bh) // 2
                self.branding_rect = wx.Rect(bx, by, max(4, bw), bh)
                self.branding_rotated = True
            elif _is_right:
                bx = term_cx + TERM_R + _brand_gap
                bw = _brand - _brand_gap
                bh = min(_max_brand, self.total_height - 2 * MARGIN)
                by = (self.total_height - bh) // 2
                self.branding_rect = wx.Rect(bx, by, max(4, bw), bh)
                self.branding_rotated = True
            elif _is_top:
                bh = top_extra - MARGIN // 2 - 4
                by = MARGIN // 2 + 2
                board_vis_right = board_right + PITCH // 2
                board_vis_left  = self.board_left - PITCH // 2
                if _h_align == 'right':
                    # Posts at right: branding sits between board left edge and posts
                    posts_left = min(pos[0] for pos in self._term_pos.values()) - TERM_R
                    bx = board_vis_left
                    bw = min(_max_brand, posts_left - bx - 8)
                else:
                    # Posts at left or center: branding sits between posts and board right edge
                    posts_right = max(pos[0] for pos in self._term_pos.values()) + TERM_R
                    bx = posts_right + 8
                    bw = min(_max_brand, board_vis_right - bx)
                self.branding_rect = wx.Rect(bx, by, max(4, bw), max(4, bh))
                self.branding_rotated = False
            else:  # bottom_*
                bh = bot_extra - MARGIN // 2 - 4
                by = self.total_height - bot_extra + MARGIN // 2 + 2
                board_vis_right = board_right + PITCH // 2
                board_vis_left  = self.board_left - PITCH // 2
                if _h_align == 'right':
                    posts_left = min(pos[0] for pos in self._term_pos.values()) - TERM_R
                    bx = board_vis_left
                    bw = min(_max_brand, posts_left - bx - 8)
                else:
                    posts_right = max(pos[0] for pos in self._term_pos.values()) + TERM_R
                    bx = posts_right + 8
                    bw = min(_max_brand, board_vis_right - bx)
                self.branding_rect = wx.Rect(bx, by, max(4, bw), max(4, bh))
                self.branding_rotated = False
        else:
            self.branding_rect: Optional[wx.Rect] = None
            self.branding_rotated = False

    # ------------------------------------------------------------------
    # Prototype boards: perfboard / stripboard (plain cols x rows grid)
    # ------------------------------------------------------------------

    def _init_proto(self, proto: ProtoSpec, binding_post_side: str,
                    show_branding: bool, num_terminals: int) -> None:
        self.proto = proto
        self.columns = proto.cols
        self.sections = 1
        self.has_rails = False
        self.rail_len = 0
        self._vert_rail_cx: Dict[str, int] = {}
        self._vert_hole_y: List[int] = []
        self._module_pin_xy: Dict[Tuple[str, int], Tuple[int, int]] = {}

        _is_top    = binding_post_side.startswith('top_')
        _is_bottom = binding_post_side.startswith('bottom_')
        _is_left   = binding_post_side == 'left'
        _is_right  = binding_post_side == 'right'
        _is_horiz  = _is_left or _is_right
        _h_align   = binding_post_side.rsplit('_', 1)[-1] if (_is_top or _is_bottom) else ''
        _brand = BRAND_STRIP if show_branding else 0
        _brand_gap = 8
        _POST_BOARD_GAP = 40
        _post_extra = TERM_R * 2 + MARGIN * 2

        grid_w = (proto.cols - 1) * PITCH
        grid_h = (proto.rows - 1) * PITCH
        body_w = grid_w + 2 * PROTO_EDGE
        body_h = grid_h + 2 * PROTO_EDGE

        _max_terms = 4 if (not _is_horiz or proto.rows >= 16) else 3
        _active = TERMINAL_NAMES[:max(2, min(num_terminals, _max_terms))]
        n = len(_active)

        top_extra = _post_extra if _is_top else 0
        bot_extra = _post_extra if _is_bottom else 0
        body_top = MARGIN + top_extra

        if _is_left:
            term_cx = MARGIN + (_brand + _brand_gap if _brand else 0) + TERM_R
            body_left = term_cx + TERM_R + _POST_BOARD_GAP
        else:
            term_cx = 0
            body_left = MARGIN
        body_right = body_left + body_w
        if _is_right:
            term_cx = body_right + _POST_BOARD_GAP + TERM_R

        self.body_rect = wx.Rect(body_left, body_top, body_w, body_h)
        self.grid_left = body_left + PROTO_EDGE
        self.grid_top = body_top + PROTO_EDGE
        self.board_left = self.grid_left            # col_x() compatibility

        self.total_height = body_top + body_h + MARGIN + bot_extra
        if _is_horiz:
            # make sure the binding posts never overlap on a short board
            self.total_height = max(self.total_height, n * (2 * TERM_R + 14) + 2 * MARGIN)
        right_edge = body_right
        if _is_right:
            right_edge = term_cx + TERM_R + (_brand_gap + _brand if _brand else 0)
        self._total_width = right_edge + MARGIN

        if _is_horiz:
            v_margin = int(self.total_height * 0.18)
            spacing = (self.total_height - 2 * v_margin) // max(1, n - 1)
            self._term_pos = {name: (term_cx, v_margin + i * spacing)
                              for i, name in enumerate(_active)}
        else:
            h_spacing = TERM_R * 3 + 12
            if _h_align == 'left':
                start_x = body_left + TERM_R
            elif _h_align == 'center':
                start_x = (body_left + body_right) // 2 - (n - 1) * h_spacing // 2
            else:
                start_x = body_right - (n - 1) * h_spacing - TERM_R
            term_y = (MARGIN // 2 + TERM_R + 4) if _is_top \
                else (body_top + body_h + MARGIN // 2 + TERM_R + 4)
            self._term_pos = {name: (start_x + i * h_spacing, term_y)
                              for i, name in enumerate(_active)}
            # posts wider than the board: widen the canvas rather than clip
            far = max(x for x, _ in self._term_pos.values()) + TERM_R + MARGIN
            self._total_width = max(self._total_width, far)
        self._term_y = {name: pos[1] for name, pos in self._term_pos.items()}

        self.branding_rect: Optional[wx.Rect] = None
        self.branding_rotated = False
        if show_branding:
            _max_brand = TERM_R * 12
            if _is_left or _is_right:
                bx = MARGIN if _is_left else term_cx + TERM_R + _brand_gap
                bw = (term_cx - TERM_R - _brand_gap - MARGIN) if _is_left else _brand - _brand_gap
                bh = min(_max_brand, self.total_height - 2 * MARGIN)
                by = (self.total_height - bh) // 2
                self.branding_rect = wx.Rect(bx, by, max(4, bw), bh)
                self.branding_rotated = True
            else:
                strip_extra = top_extra if _is_top else bot_extra
                bh = strip_extra - MARGIN // 2 - 4
                by = (MARGIN // 2 + 2) if _is_top else (body_top + body_h + MARGIN // 2 + 2)
                if _h_align == 'right':
                    posts_left = min(p[0] for p in self._term_pos.values()) - TERM_R
                    bx = body_left
                    bw = min(_max_brand, posts_left - bx - 8)
                else:
                    posts_right = max(p[0] for p in self._term_pos.values()) + TERM_R
                    bx = posts_right + 8
                    bw = min(_max_brand, body_right - bx)
                self.branding_rect = wx.Rect(bx, by, max(4, bw), max(4, bh))

    def board_x(self, x):
        """Reflect about the grid centre. The same transform maps clicks back."""
        if self.solder_side:
            return 2 * self.grid_left + (self.proto.cols - 1) * PITCH - x
        return x

    def grid_xy(self, col: int, row: int) -> Tuple[int, int]:
        return self.board_x(self.grid_left + (col - 1) * PITCH), self.grid_top + (row - 1) * PITCH

    def _proto_nearest(self, px: float, py: float, include_extra: bool = True) -> Optional[Hole]:
        spec = self.proto
        best: Optional[Hole] = None
        best_d = PITCH
        col = int(round((self.board_x(px) - self.grid_left) / PITCH)) + 1
        row = int(round((py - self.grid_top) / PITCH)) + 1
        col = max(1, min(spec.cols, col))
        row = max(1, min(spec.rows, row))
        hx, hy = self.grid_xy(col, row)
        d = math.hypot(hx - px, hy - py)
        if d < best_d:
            best_d, best = d, GridHole(col, row)
        if include_extra:
            for t_name, xy in self._term_pos.items():
                d = math.hypot(xy[0] - px, xy[1] - py)
                if d < best_d:
                    best_d, best = d, Terminal(t_name)
            for (ref, pin), (mx, my) in self._module_pin_xy.items():
                d = math.hypot(mx - px, my - py)
                if d < best_d:
                    best_d, best = d, ModulePin(ref=ref, pin=pin)
        return best

    def nearest_cut(self, px: float, py: float, axis: str) -> Optional[StripCut]:
        """Track-cut target under (px, py): a hole cut when the pointer is on
        a hole, a knife cut when it is on the strip between two holes."""
        spec = self.proto
        if spec is None:
            return None
        fx = (self.board_x(px) - self.grid_left) / PITCH + 1
        fy = (py - self.grid_top) / PITCH + 1
        along, across = (fx, fy) if axis == 'h' else (fy, fx)
        n_along = spec.cols if axis == 'h' else spec.rows
        n_across = spec.rows if axis == 'h' else spec.cols
        strip = int(round(across))
        if not (1 <= strip <= n_across) or abs(across - strip) > 0.45:
            return None
        if along < 0.6 or along > n_along + 0.4:
            return None
        nearest = int(round(along))
        if abs(along - nearest) <= 0.25 and 1 <= nearest <= n_along:
            pos, at_hole = nearest, True
        else:
            pos, at_hole = int(math.floor(along)), False
            if not (1 <= pos < n_along):
                return None
        col, row = (pos, strip) if axis == 'h' else (strip, pos)
        return StripCut(col, row, at_hole)

    def cut_xy(self, cut: StripCut, axis: str) -> Tuple[float, float]:
        """Canvas centre of a cut (the hole, or midway to the next hole)."""
        x, y = self.grid_xy(cut.col, cut.row)
        if cut.at_hole:
            return float(x), float(y)
        if axis == 'h':
            return x + (-PITCH if self.solder_side else PITCH) / 2.0, float(y)
        return float(x), y + PITCH / 2.0

    # ------------------------------------------------------------------
    # sunny-11: bespoke geometry (transposed portrait blocks + a landscape block)
    # ------------------------------------------------------------------

    def _init_sunny11(self) -> None:
        self.columns = SUNNY11_UPPER_COLS
        self.sections = 3
        self.has_rails = True
        self.rail_len = 0
        self._vert_rail_cx: Dict[str, int] = {}
        self._vert_hole_y: List[int] = []
        self.branding_rect: Optional[wx.Rect] = None
        self.branding_rotated = False
        self._module_pin_xy: Dict[Tuple[str, int], Tuple[int, int]] = {}

        # --- Portrait blocks: row-letter axis -> x, column-number axis -> y ---
        # Pitch is the same PITCH used everywhere else on the board (upper and
        # lower, both axes) — SUNNY11_LOWER_COLS is chosen so the lower
        # block's natural width already lands close to the upper pair's,
        # rather than stretching one section's hole spacing to force a match.
        self._s11_row_pitch = PITCH
        bank_w = (len(TOP_ROWS) - 1) * PITCH
        self._s11_row_x: Dict[str, int] = {}
        for i, row in enumerate(TOP_ROWS):
            self._s11_row_x[row] = i * PITCH
        for i, row in enumerate(BOT_ROWS):
            self._s11_row_x[row] = bank_w + SUNNY11_GAP + i * PITCH
        block_w = bank_w + SUNNY11_GAP + bank_w
        self._s11_gap_upper = SUNNY11_GAP
        self._s11_gap_block_x = SUNNY11_BLOCK_GAP_X

        post_area_h = TERM_R * 2 + MARGIN * 4  # extra MARGIN so the post's net-assignment
                                                 # label has clearance above the board body
        minus_y = post_area_h + MARGIN // 2
        plus_y  = minus_y + RAIL_H + 2
        tie_top_y = plus_y + RAIL_H + RAIL_GAP
        self._s11_col_y: Dict[int, int] = {
            col: tie_top_y + (col - 1) * PITCH for col in range(1, SUNNY11_UPPER_COLS + 1)
        }
        self._s11_plus_y  = plus_y
        self._s11_minus_y = minus_y
        self._s11_block_w = block_w
        self._s11_block_top = minus_y - RAIL_H
        upper_block_bottom = self._s11_col_y[SUNNY11_UPPER_COLS] + MARGIN // 2
        self._s11_block_bottom = upper_block_bottom

        # The lower block and the upper pair now land close in natural width
        # (see SUNNY11_LOWER_COLS), so centre whichever is wider and shift the
        # other to share that centre, rather than assuming which way round.
        lower_w = (SUNNY11_LOWER_COLS - 1) * PITCH
        lower_left = MARGIN
        lower_center = lower_left + lower_w // 2
        block0_left = max(MARGIN, lower_center - (block_w + SUNNY11_BLOCK_GAP_X // 2))
        self._s11_block_left: Dict[int, int] = {
            0: block0_left,
            1: block0_left + block_w + SUNNY11_BLOCK_GAP_X,
        }
        _row_order = list(ALL_ROWS)   # matches SUNNY11_UPPER_RAIL_LEN order
        self._s11_plus_rail_x: Dict[int, List[int]] = {
            section: [left + self._s11_row_x[r] for r in _row_order]
            for section, left in self._s11_block_left.items()
        }
        self._s11_minus_top_x: List[int] = self._s11_plus_rail_x[0] + self._s11_plus_rail_x[1]

        upper_total_w = self._s11_block_left[1] + block_w + MARGIN

        # --- Landscape lower block: standard orientation ---
        # Unlike the upper blocks (minus on top, plus nearer the tie rows),
        # the real board prints the lower block's rails the other way round:
        # plus (V3/V4) on top, minus nearer the tie rows.
        lower_top    = upper_block_bottom + SUNNY11_BLOCK_GAP_Y
        lower_plus_y  = lower_top
        lower_minus_y = lower_plus_y + RAIL_H + 2
        lower_tie_top = lower_minus_y + RAIL_H + RAIL_GAP
        self._s11_lower_col_x: Dict[int, int] = {
            col: lower_left + (col - 1) * PITCH for col in range(1, SUNNY11_LOWER_COLS + 1)
        }
        self._s11_lower_row_y: Dict[str, int] = {
            row: lower_tie_top + i * PITCH for i, row in enumerate(SUNNY11_LOWER_ROWS)
        }
        self._s11_lower_plus_y  = lower_plus_y
        self._s11_lower_minus_y = lower_minus_y

        # Same construction as the V1/V2 rails above (a 5-hole bank, gap,
        # 5-hole bank per half, and the same-size gap between halves),
        # mirrored horizontally — rather than a different scheme for the
        # bottom rails. Centred within the lower block's own width so the
        # V3/V4 gap still lines up with the groove between the V1/V2 blocks.
        def _half(start: int) -> List[int]:
            return ([start + i * PITCH for i in range(len(TOP_ROWS))]
                    + [start + bank_w + SUNNY11_GAP + i * PITCH for i in range(len(TOP_ROWS))])

        rail_half_w = block_w
        rail_total_w = 2 * rail_half_w + SUNNY11_BLOCK_GAP_X
        rail_start = lower_left + (lower_w - rail_total_w) // 2
        self._s11_lower_plus_x: Dict[str, List[int]] = {
            'lower_plus_left':  _half(rail_start),
            'lower_plus_right': _half(rail_start + rail_half_w + SUNNY11_BLOCK_GAP_X),
        }
        self._s11_lower_minus_x: List[int] = (
            self._s11_lower_plus_x['lower_plus_left'] + self._s11_lower_plus_x['lower_plus_right']
        )

        self._s11_lower_top = lower_top - RAIL_H
        lower_bottom  = self._s11_lower_row_y[SUNNY11_LOWER_ROWS[-1]] + MARGIN
        self._s11_lower_bottom = lower_bottom
        self._s11_lower_w = lower_w

        # --- Baseboard protrusion & consistent margins on every side ---
        # The formulas above only reserve trailing margin on the right and
        # bottom edges; the left edge lands only a hole's pitch away from the
        # canvas edge. Recompute the true content bounds and shift
        # everything so the board sits with a uniform, slightly generous
        # margin on all four sides instead.
        post_y_local = MARGIN + TERM_R
        content_left   = min(self._s11_block_left[0], self._s11_lower_col_x[1]) - PITCH
        content_right  = max(self._s11_block_left[1] + block_w,
                              self._s11_lower_col_x[SUNNY11_LOWER_COLS]) + PITCH
        content_top    = min(self._s11_block_top, post_y_local - TERM_R)
        content_bottom = lower_bottom

        outer_pad = MARGIN + 6    # more generous than the plain MARGIN other
                                  # layouts use, so the baseboard clearly
                                  # protrudes beyond the board on every side
        dx = outer_pad - content_left
        dy = outer_pad - content_top

        for col in self._s11_col_y:
            self._s11_col_y[col] += dy
        self._s11_plus_y  += dy
        self._s11_minus_y += dy
        self._s11_block_top    += dy
        self._s11_block_bottom += dy
        for section in self._s11_block_left:
            self._s11_block_left[section] += dx
        for section in self._s11_plus_rail_x:
            self._s11_plus_rail_x[section] = [x + dx for x in self._s11_plus_rail_x[section]]
        self._s11_minus_top_x = [x + dx for x in self._s11_minus_top_x]
        for col in self._s11_lower_col_x:
            self._s11_lower_col_x[col] += dx
        for row in self._s11_lower_row_y:
            self._s11_lower_row_y[row] += dy
        self._s11_lower_plus_y  += dy
        self._s11_lower_minus_y += dy
        for name in self._s11_lower_plus_x:
            self._s11_lower_plus_x[name] = [x + dx for x in self._s11_lower_plus_x[name]]
        self._s11_lower_minus_x = [x + dx for x in self._s11_lower_minus_x]
        self._s11_lower_top    += dy
        self._s11_lower_bottom += dy

        self._total_width = (content_right - content_left) + 2 * outer_pad
        self.total_height = (content_bottom - content_top) + 2 * outer_pad

        # --- 5 binding posts along the top edge (fixed; not user-configurable) ---
        # Evenly spaced left-to-right in GND/V1/V2/V3/V4 order, matching the
        # real hardware — the posts don't line up above their rail, since each
        # one wires down to it internally regardless of where it sits on top.
        n = len(TERMINAL_NAMES)
        v_margin = TERM_R + MARGIN
        spacing = (self._total_width - 2 * v_margin) // max(1, n - 1)
        post_y = post_y_local + dy
        self._term_pos: Dict[str, Tuple[int, int]] = {
            name: (v_margin + i * spacing, post_y) for i, name in enumerate(TERMINAL_NAMES)
        }
        self._term_y = {name: pos[1] for name, pos in self._term_pos.items()}

    def _sunny11_hole_xy(self, hole: Hole) -> Optional[Tuple[int, int]]:
        if isinstance(hole, TieHole):
            if hole.section in (0, 1):
                if hole.col not in self._s11_col_y or hole.row not in self._s11_row_x:
                    return None
                return (self._s11_block_left[hole.section] + self._s11_row_x[hole.row],
                        self._s11_col_y[hole.col])
            if hole.section == 2:
                if hole.col not in self._s11_lower_col_x or hole.row not in self._s11_lower_row_y:
                    return None
                return self._s11_lower_col_x[hole.col], self._s11_lower_row_y[hole.row]
            return None
        if isinstance(hole, RailHole):
            if hole.rail == 'top_plus':
                xs = self._s11_plus_rail_x.get(hole.section)
                if not xs or not (1 <= hole.index <= len(xs)):
                    return None
                return xs[hole.index - 1], self._s11_plus_y
            if hole.rail == 'sunny_top_minus':
                if not (1 <= hole.index <= len(self._s11_minus_top_x)):
                    return None
                return self._s11_minus_top_x[hole.index - 1], self._s11_minus_y
            if hole.rail in ('lower_plus_left', 'lower_plus_right'):
                xs = self._s11_lower_plus_x.get(hole.rail)
                if not xs or not (1 <= hole.index <= len(xs)):
                    return None
                return xs[hole.index - 1], self._s11_lower_plus_y
            if hole.rail == 'sunny_bot_minus':
                if not (1 <= hole.index <= len(self._s11_lower_minus_x)):
                    return None
                return self._s11_lower_minus_x[hole.index - 1], self._s11_lower_minus_y
            return None
        if isinstance(hole, Terminal):
            return self._term_pos.get(hole.name)
        if isinstance(hole, ModulePin):
            return self._module_pin_xy.get((hole.ref, hole.pin))
        return None

    def _sunny11_nearest(self, px: int, py: int, include_extra: bool = True) -> Optional[Hole]:
        """include_extra=False mirrors nearest_probe_hole: ties/rails only."""
        best: Optional[Hole] = None
        best_d = PITCH

        for section in (0, 1):
            left = self._s11_block_left[section]
            for row, rx_off in self._s11_row_x.items():
                rx = left + rx_off
                if abs(rx - px) > best_d:
                    continue
                for col, ry in self._s11_col_y.items():
                    d = math.hypot(rx - px, ry - py)
                    if d < best_d:
                        best_d = d
                        best = TieHole(col, row, section)

        for row, ry in self._s11_lower_row_y.items():
            if abs(ry - py) > best_d:
                continue
            for col, cx in self._s11_lower_col_x.items():
                d = math.hypot(cx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = TieHole(col, row, 2)

        for section, xs in self._s11_plus_rail_x.items():
            ry = self._s11_plus_y
            if abs(ry - py) > best_d:
                continue
            for idx, rx in enumerate(xs, 1):
                d = math.hypot(rx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = RailHole('top_plus', idx, section)

        ry = self._s11_minus_y
        if abs(ry - py) <= best_d:
            for idx, rx in enumerate(self._s11_minus_top_x, 1):
                d = math.hypot(rx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = RailHole('sunny_top_minus', idx)

        for name, xs in self._s11_lower_plus_x.items():
            ry = self._s11_lower_plus_y
            if abs(ry - py) > best_d:
                continue
            for idx, rx in enumerate(xs, 1):
                d = math.hypot(rx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = RailHole(name, idx, 2)

        ry = self._s11_lower_minus_y
        if abs(ry - py) <= best_d:
            for idx, rx in enumerate(self._s11_lower_minus_x, 1):
                d = math.hypot(rx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = RailHole('sunny_bot_minus', idx)

        if include_extra:
            for t_name in TERMINAL_NAMES:
                xy = self._term_pos.get(t_name)
                if xy:
                    d = math.hypot(xy[0] - px, xy[1] - py)
                    if d < best_d:
                        best_d = d
                        best = Terminal(t_name)
            for (ref, pin), (hx, hy) in self._module_pin_xy.items():
                d = math.hypot(hx - px, hy - py)
                if d < best_d:
                    best_d = d
                    best = ModulePin(ref=ref, pin=pin)

        return best

    # ------------------------------------------------------------------
    # Coordinate helpers
    # ------------------------------------------------------------------

    def section_row_y(self, row: str, section: int) -> int:
        return self._section_top[section] + self._row_rel[row]

    def section_rail_y(self, rail: str, section: int) -> int:
        return self._section_top[section] + self._rail_rel[rail]

    def col_x(self, col: int) -> int:
        """x pixel of tie-strip column col (1-based)."""
        return self.board_left + (col - 1) * PITCH

    def rail_x(self, index: int) -> int:
        """x pixel of rail hole index (1-based).

        Holes sit on the column grid starting at col 2 (1-col inset each end), in
        groups of 5 with every 6th column left empty as a visual divider.  An extra
        2-column gap at RAIL_SPLIT gives a 3-column gap at the electrical mid-rail
        disconnect vs the normal 1-column inter-group gap.
        """
        col = ((index - 1) // 5) * 6 + (index - 1) % 5 + 2
        if self.rail_split and index > RAIL_SPLIT:
            col += 2
        return self.board_left + (col - 1) * PITCH

    def hole_xy(self, hole: Hole) -> Optional[Tuple[int, int]]:
        """Return (x, y) centre of a hole, or None if not renderable."""
        if self.proto is not None:
            if isinstance(hole, GridHole):
                if not self.proto.contains(hole):
                    return None
                return self.grid_xy(hole.col, hole.row)
            if isinstance(hole, Terminal):
                return self._term_pos.get(hole.name)
            if isinstance(hole, ModulePin):
                return self._module_pin_xy.get((hole.ref, hole.pin))
            return None
        if self.board_layout == 'sunny-11':
            return self._sunny11_hole_xy(hole)
        if isinstance(hole, TieHole):
            s = hole.section
            if s >= self.sections or not 1 <= hole.col <= self.columns:
                return None
            return self.col_x(hole.col), self.section_row_y(hole.row, s)
        if isinstance(hole, RailHole):
            if hole.rail in self._vert_rail_cx:
                cx = self._vert_rail_cx[hole.rail]
                if hole.index < 1 or hole.index > len(self._vert_hole_y):
                    return None
                return cx, self._vert_hole_y[hole.index - 1]
            if not self.has_rails:
                return None
            s = hole.section
            if s >= self.sections:
                return None
            return self.rail_x(hole.index), self.section_rail_y(hole.rail, s)
        if isinstance(hole, Terminal):
            return self._term_pos.get(hole.name)
        if isinstance(hole, ModulePin):
            return self._module_pin_xy.get((hole.ref, hole.pin))
        return None

    def total_width(self) -> int:
        return self._total_width

    # ------------------------------------------------------------------
    # Module pin coordinate management
    # ------------------------------------------------------------------

    def set_module_pin_xy(self, data: Dict[Tuple[str, int], Tuple[int, int]]) -> None:
        self._module_pin_xy.update(data)

    def clear_module_ref(self, ref: str) -> None:
        for k in [k for k in self._module_pin_xy if k[0] == ref]:
            del self._module_pin_xy[k]

    def nearest_hole(self, px: int, py: int) -> Optional[Hole]:
        """Return the hole closest to canvas pixel (px, py), within snap radius."""
        if self.proto is not None:
            return self._proto_nearest(px, py, include_extra=True)
        if self.board_layout == 'sunny-11':
            return self._sunny11_nearest(px, py, include_extra=True)
        best: Optional[Hole] = None
        best_d = PITCH

        # Tie strip holes — all sections
        for section in range(self.sections):
            for col in range(1, self.columns + 1):
                cx = self.col_x(col)
                if abs(cx - px) > best_d:
                    continue
                for row in ALL_ROWS:
                    ry = self.section_row_y(row, section)
                    d = math.hypot(cx - px, ry - py)
                    if d < best_d:
                        best_d = d
                        best = TieHole(col, row, section)

        # Rail holes — all sections (not present on mini)
        if self.has_rails:
            for section in range(self.sections):
                for rail in RAIL_NAMES:
                    ry = self.section_rail_y(rail, section)
                    if abs(ry - py) > best_d:
                        continue
                    for idx in range(1, RAIL_LEN + 1):
                        rx = self.rail_x(idx)
                        d = math.hypot(rx - px, ry - py)
                        if d < best_d:
                            best_d = d
                            best = RailHole(rail, idx, section)

        # Vertical rails (triple only)
        for rail, cx in self._vert_rail_cx.items():
            if abs(cx - px) > best_d:
                continue
            for idx, ry in enumerate(self._vert_hole_y, 1):
                d = math.hypot(cx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = RailHole(rail, idx)

        # Terminals
        for t_name in TERMINAL_NAMES:
            t = Terminal(t_name)
            xy = self.hole_xy(t)
            if xy:
                d = math.hypot(xy[0] - px, xy[1] - py)
                if d < best_d:
                    best_d = d
                    best = t

        # Module pins
        for (ref, pin), (hx, hy) in self._module_pin_xy.items():
            d = math.hypot(hx - px, hy - py)
            if d < best_d:
                best_d = d
                best = ModulePin(ref=ref, pin=pin)

        return best

    def nearest_probe_hole(self, px: int, py: int) -> Optional[Hole]:
        """Return the nearest TieHole or RailHole (no terminals), within snap radius."""
        if self.proto is not None:
            return self._proto_nearest(px, py, include_extra=False)
        if self.board_layout == 'sunny-11':
            return self._sunny11_nearest(px, py, include_extra=False)
        best: Optional[Hole] = None
        best_d = PITCH

        for section in range(self.sections):
            for col in range(1, self.columns + 1):
                cx = self.col_x(col)
                if abs(cx - px) > best_d:
                    continue
                for row in ALL_ROWS:
                    ry = self.section_row_y(row, section)
                    d = math.hypot(cx - px, ry - py)
                    if d < best_d:
                        best_d = d
                        best = TieHole(col, row, section)

        if self.has_rails:
            for section in range(self.sections):
                for rail in RAIL_NAMES:
                    ry = self.section_rail_y(rail, section)
                    if abs(ry - py) > best_d:
                        continue
                    for idx in range(1, RAIL_LEN + 1):
                        rx = self.rail_x(idx)
                        d = math.hypot(rx - px, ry - py)
                        if d < best_d:
                            best_d = d
                            best = RailHole(rail, idx, section)

        for rail, cx in self._vert_rail_cx.items():
            if abs(cx - px) > best_d:
                continue
            for idx, ry in enumerate(self._vert_hole_y, 1):
                d = math.hypot(cx - px, ry - py)
                if d < best_d:
                    best_d = d
                    best = RailHole(rail, idx)

        return best

    def all_holes(self):
        """Yield every renderable hole on the current layout (ties, rails,
        terminals, module pins). Used to search a whole electrical group
        (via UnionFind) for the geometrically nearest point, rather than a
        single fixed anchor — e.g. so a ratsnest line can end at the nearest
        rail hole instead of always at a terminal binding post."""
        if self.proto is not None:
            for row in range(1, self.proto.rows + 1):
                for col in range(1, self.proto.cols + 1):
                    yield GridHole(col, row)
            for t_name in self._term_pos:
                yield Terminal(t_name)
            for ref, pin in self._module_pin_xy:
                yield ModulePin(ref=ref, pin=pin)
            return
        if self.board_layout == 'sunny-11':
            yield from self._sunny11_all_holes()
            return
        for section in range(self.sections):
            for col in range(1, self.columns + 1):
                for row in ALL_ROWS:
                    yield TieHole(col, row, section)
        if self.has_rails:
            for section in range(self.sections):
                for rail in RAIL_NAMES:
                    for idx in range(1, RAIL_LEN + 1):
                        yield RailHole(rail, idx, section)
        for rail in self._vert_rail_cx:
            for idx in range(1, len(self._vert_hole_y) + 1):
                yield RailHole(rail, idx)
        for t_name in TERMINAL_NAMES:
            yield Terminal(t_name)
        for ref, pin in self._module_pin_xy:
            yield ModulePin(ref=ref, pin=pin)

    def _sunny11_all_holes(self):
        for section in (0, 1):
            for row in self._s11_row_x:
                for col in self._s11_col_y:
                    yield TieHole(col, row, section)
        for row in self._s11_lower_row_y:
            for col in self._s11_lower_col_x:
                yield TieHole(col, row, 2)
        for section, xs in self._s11_plus_rail_x.items():
            for idx in range(1, len(xs) + 1):
                yield RailHole('top_plus', idx, section)
        for idx in range(1, len(self._s11_minus_top_x) + 1):
            yield RailHole('sunny_top_minus', idx)
        for name, xs in self._s11_lower_plus_x.items():
            for idx in range(1, len(xs) + 1):
                yield RailHole(name, idx, 2)
        for idx in range(1, len(self._s11_lower_minus_x) + 1):
            yield RailHole('sunny_bot_minus', idx)
        for t_name in TERMINAL_NAMES:
            yield Terminal(t_name)
        for ref, pin in self._module_pin_xy:
            yield ModulePin(ref=ref, pin=pin)


# ---------------------------------------------------------------------------
# Ghost: preview of a component being dragged onto the canvas
# ---------------------------------------------------------------------------

@dataclass
class DragGhost:
    comp_def: ComponentDef
    ref: str
    anchor: Optional[TieHole] = None   # snapped hole for pin 1
    flipped: int = 0                   # DIP: 0/1; RPi modules: 0-3 (CW rotation)


# ---------------------------------------------------------------------------
# Annotation property dialogs
# ---------------------------------------------------------------------------

_ANNOTATION_SPIN_SIZE = (110, -1)


class _ShapePropsDialog(wx.Dialog):
    """Properties dialog for line, rectangle, and circle annotations."""

    def __init__(self, parent, title, *, has_fill=False,
                 color='#333333', width=2, fill=False, fill_color='#dddddd'):
        super().__init__(parent, title=title,
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        gs = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
        gs.AddGrowableCol(1)

        gs.Add(wx.StaticText(self, label='Line width:'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._width = wx.SpinCtrl(self, value=str(width), min=1, max=10,
                                  size=_ANNOTATION_SPIN_SIZE)
        gs.Add(self._width, flag=wx.ALIGN_LEFT | wx.ALIGN_CENTER_VERTICAL)

        gs.Add(wx.StaticText(self, label='Color:'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._color = wx.ColourPickerCtrl(self, colour=wx.Colour(color))
        gs.Add(self._color)

        self._fill_cb = None
        self._fill_color = None
        if has_fill:
            self._fill_cb = wx.CheckBox(self, label='Fill')
            self._fill_cb.SetValue(fill)
            gs.Add(self._fill_cb, flag=wx.ALIGN_CENTER_VERTICAL)
            self._fill_color = wx.ColourPickerCtrl(self, colour=wx.Colour(fill_color))
            gs.Add(self._fill_color)
            self._fill_cb.Bind(wx.EVT_CHECKBOX, self._on_fill_toggle)
            self._fill_color.Enable(fill)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(gs, 1, wx.EXPAND | wx.ALL, 10)
        sizer.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), flag=wx.EXPAND | wx.ALL, border=8)
        self.SetSizerAndFit(sizer)
        self.CentreOnParent()

    def _on_fill_toggle(self, _evt):
        if self._fill_color:
            self._fill_color.Enable(self._fill_cb.GetValue())

    @property
    def line_width(self) -> int:
        return self._width.GetValue()

    @property
    def color(self) -> str:
        return self._color.GetColour().GetAsString(wx.C2S_HTML_SYNTAX)

    @property
    def fill(self) -> bool:
        return bool(self._fill_cb and self._fill_cb.GetValue())

    @property
    def fill_color(self) -> str:
        if self._fill_color:
            return self._fill_color.GetColour().GetAsString(wx.C2S_HTML_SYNTAX)
        return '#dddddd'


class _TextPropsDialog(wx.Dialog):
    """Shared style controls for single-line labels and wrapped text boxes."""

    def __init__(self, parent, *, multiline=False, text='', color='#333333', width=0,
                 fill=False, fill_color='#fffbe6',
                 font_size=11, bold=False, italic=False, text_color='#222222', angle=0):
        super().__init__(parent, title='Text box' if multiline else 'Text annotation',
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        gs = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
        gs.AddGrowableCol(1)

        gs.Add(wx.StaticText(self, label='Text:'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._text = wx.TextCtrl(self, value=text, size=(240, 60 if multiline else -1),
                                 style=wx.TE_MULTILINE if multiline else 0)
        gs.Add(self._text, flag=wx.EXPAND)

        gs.Add(wx.StaticText(self, label='Rotation (degrees):'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._angle = wx.SpinCtrl(self, value=str(int(angle) % 360), min=0, max=359,
                                  size=_ANNOTATION_SPIN_SIZE)
        gs.Add(self._angle, flag=wx.ALIGN_LEFT | wx.ALIGN_CENTER_VERTICAL)

        gs.Add(wx.StaticText(self, label='Font size:'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._size = wx.SpinCtrl(self, value=str(font_size), min=6, max=72,
                                 size=_ANNOTATION_SPIN_SIZE)
        gs.Add(self._size, flag=wx.ALIGN_LEFT | wx.ALIGN_CENTER_VERTICAL)

        gs.Add(wx.StaticText(self, label='Text color:'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._text_color = wx.ColourPickerCtrl(self, colour=wx.Colour(text_color))
        gs.Add(self._text_color)

        gs.Add(wx.StaticText(self, label='Style:'), flag=wx.ALIGN_CENTER_VERTICAL)
        style_row = wx.BoxSizer(wx.HORIZONTAL)
        self._bold   = wx.CheckBox(self, label='Bold')
        self._italic = wx.CheckBox(self, label='Italic')
        self._bold.SetValue(bold)
        self._italic.SetValue(italic)
        style_row.Add(self._bold)
        style_row.AddSpacer(10)
        style_row.Add(self._italic)
        gs.Add(style_row)

        gs.Add(wx.StaticLine(self, style=wx.LI_HORIZONTAL), 0,
               wx.EXPAND | wx.TOP | wx.BOTTOM, 4)
        gs.Add(wx.StaticLine(self, style=wx.LI_HORIZONTAL), 0,
               wx.EXPAND | wx.TOP | wx.BOTTOM, 4)

        gs.Add(wx.StaticText(self, label='Border width:'), flag=wx.ALIGN_CENTER_VERTICAL)
        border_row = wx.BoxSizer(wx.HORIZONTAL)
        self._width = wx.SpinCtrl(self, value=str(width), min=0, max=10,
                                  size=_ANNOTATION_SPIN_SIZE)
        border_row.Add(self._width)
        border_row.AddSpacer(8)
        border_row.Add(wx.StaticText(self, label='0 = no border'), 0, wx.ALIGN_CENTER_VERTICAL)
        gs.Add(border_row)
        gs.Add(wx.StaticText(self, label='Border color:'), flag=wx.ALIGN_CENTER_VERTICAL)
        self._color = wx.ColourPickerCtrl(self, colour=wx.Colour(color))
        gs.Add(self._color)
        self._color.Bind(wx.EVT_COLOURPICKER_CHANGED, self._on_border_color)

        self._fill_cb = wx.CheckBox(self, label='Background')
        self._fill_cb.SetValue(fill)
        gs.Add(self._fill_cb, flag=wx.ALIGN_CENTER_VERTICAL)
        self._fill_color = wx.ColourPickerCtrl(self, colour=wx.Colour(fill_color))
        gs.Add(self._fill_color)
        self._fill_cb.Bind(wx.EVT_CHECKBOX,
                           lambda _: self._fill_color.Enable(self._fill_cb.GetValue()))
        self._fill_color.Enable(fill)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(gs, 1, wx.EXPAND | wx.ALL, 10)
        sizer.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), flag=wx.EXPAND | wx.ALL, border=8)
        self.SetSizerAndFit(sizer)
        self.CentreOnParent()
        self._text.SetFocus()

    def _on_border_color(self, evt):
        if self._width.GetValue() == 0:
            self._width.SetValue(1)
        evt.Skip()

    def text_style(self):
        return dict(text_color=self.text_color, font_size=self.font_size, bold=self.bold,
                    italic=self.italic, angle=self.angle, fill=self.fill,
                    fill_color=self.fill_color, color=self.color, width=self.line_width)

    def label_style(self):
        # Plain labels historically store the foreground in "color".
        style = self.text_style()
        style['border_color'] = style['color']
        style['color'] = style.pop('text_color')
        return style

    @property
    def angle(self) -> int:
        return self._angle.GetValue()

    @property
    def text(self) -> str:        return self._text.GetValue()
    @property
    def font_size(self) -> int:   return self._size.GetValue()
    @property
    def text_color(self) -> str:  return self._text_color.GetColour().GetAsString(wx.C2S_HTML_SYNTAX)
    @property
    def bold(self) -> bool:       return self._bold.GetValue()
    @property
    def italic(self) -> bool:     return self._italic.GetValue()
    @property
    def line_width(self) -> int:  return self._width.GetValue()
    @property
    def color(self) -> str:       return self._color.GetColour().GetAsString(wx.C2S_HTML_SYNTAX)
    @property
    def fill(self) -> bool:       return self._fill_cb.GetValue()
    @property
    def fill_color(self) -> str:  return self._fill_color.GetColour().GetAsString(wx.C2S_HTML_SYNTAX)


# ---------------------------------------------------------------------------
# BreadboardCanvas
# ---------------------------------------------------------------------------

class BreadboardCanvas(wx.Panel):

    def __init__(self, parent, board: Breadboard, netlist: Optional[Netlist] = None):
        super().__init__(parent, style=wx.WANTS_CHARS)
        self.board = board
        self.netlist = netlist
        self.layout = CanvasLayout(board.layout, 'left', proto=board.proto)

        self.mode = MODE_SELECT
        self._wire_start: Optional[Hole] = None
        self._wire_color_idx = 0
        self._wire_color_fixed: Optional[str] = None   # None = cycle through WIRE_COLORS

        self._ghost: Optional[DragGhost] = None      # component pending placement
        self._ghost_pos: Tuple[int, int] = (0, 0)    # current mouse pos
        self._ghost_track_timer = wx.Timer(self)     # keeps ghost/ratsnest following the
                                                       # mouse once it leaves the canvas's
                                                       # own client area (EVT_MOTION stops
                                                       # firing there, so we poll instead)
        self._pointer_over_canvas: bool = True        # see _update_ghost_follow's floating-
                                                       # placeholder fallback: float only when
                                                       # truly off-canvas, not over a hole-less
                                                       # gap *within* the board (e.g. sunny-11's
                                                       # inter-block gutter), where a floating
                                                       # preview would misleadingly suggest a
                                                       # component could actually be dropped there
        self._place_pin1: Optional[Hole] = None       # locked pin-1 hole for 2-pin two-step placement
        self._ratsnest_notice: str = ''              # set by _draw_ratsnest when a net has no board target yet
        self._ratsnest_notice_dismissed: str = ''    # message text the user closed via the 'x' — suppressed until it changes
        self._ratsnest_close_rect: Optional[wx.Rect] = None  # screen-space hit box for the notice's close button

        self._selected_ref: Optional[str] = None     # selected placed component
        self._selected_wire: Optional[Wire] = None   # selected wire
        self._selected_probe: Optional[str] = None   # selected probe label (for Delete key)
        self._hover_ref: Optional[str] = None         # hovered component (delete mode)
        self._hover_wire: Optional[Wire] = None       # hovered wire (delete mode)
        self._drag_comp: Optional[str] = None        # ref being repositioned on board
        self._drag_offset: Tuple[int, int] = (0, 0)  # mouse offset from pin-1 hole

        self._wire_bend_drag: bool = False            # currently dragging a wire bend handle
        self._wire_bend_candidate: Optional[Wire] = None  # wire that may start a bend drag
        self._wire_bend_start_mouse: Tuple[int, int] = (0, 0)
        self._wire_bend_pre_snap: Optional[dict] = None

        self._wire_end_drag_wire: Optional[Wire] = None   # wire whose endpoint is being moved
        self._wire_end_drag_which: Optional[str] = None   # 'h1' or 'h2'
        self._wire_end_drag_hole: Optional[object] = None # current snap target
        self._wire_end_drag_pre_snap: Optional[dict] = None

        self._pin_drag_ref:  Optional[str]  = None   # ref whose pin is being repositioned
        self._pin_drag_num:  Optional[int]  = None   # which pin number is being dragged
        self._pin_drag_hole: Optional[Hole] = None   # current snap target for that pin

        self._highlighted_holes: Dict[Hole, IssueKind] = {}   # from validation, per-hole issue kind
        self._net_hl_holes: Set[Hole] = set()        # from net-highlight / net-probe mode
        self._net_hl_name:  str       = ''           # net name currently highlighted
        self._net_probe_cb: Optional[callable] = None  # callback for MODE_NET_PROBE
        self._scope_probes: Dict[int, tuple] = {}      # ch_idx → (hole, color_hex, label)
        self._net_label_rows: List[Tuple[int, int, int, int, str]] = []  # screen-space hit boxes

        self._annotations: List = []                 # DrawLine / DrawRect / DrawText / DrawCircle
        self._draw_start: Optional[Tuple[float, float]] = None   # in-progress shape first point
        self._draw_preview: Optional[Tuple[float, float]] = None  # live mouse pos
        self._hover_ann_idx: Optional[int] = None    # annotation under cursor in DELETE mode
        self._shape_defaults   = {'color': '#333333', 'width': 2, 'fill': False, 'fill_color': '#dddddd'}
        self._text_defaults = {}
        self._textbox_defaults = {'color': '#333333', 'width': 1, 'fill': True, 'fill_color': '#fffbe6',
                                  'font_size': 10, 'bold': False, 'italic': False, 'text_color': '#222222'}
        self._drag_ann_idx: Optional[int] = None     # annotation being dragged in SELECT mode
        self._drag_ann_orig = None                   # copy of annotation at drag start
        self._drag_ann_start_mouse: Tuple[float, float] = (0.0, 0.0)
        self._drag_ann_pre_snap: Optional[dict] = None
        self._selected_ann_idx: Optional[int] = None # annotation showing resize handles
        self._resize_handle_idx: Optional[int] = None # handle being dragged (None = body drag)
        # Anchor badges to holes so flipping the board also moves the badges.
        self._validation_icons: List[Tuple[Tuple[Hole, ...], IssueKind]] = []

        self.show_net_labels: bool = True    # toggled via preferences
        self.show_ratsnest: bool = False     # toggled via toolbar / preferences
        self.show_voltage_labels: bool = True  # toggled via SimPane checkbox
        self.show_binding_posts: bool = True # toggled via preferences
        self.show_baseboard: bool = False    # toggled via preferences
        self.show_branding: bool = False
        self.baseboard_color: str = '#3d6fa8'
        self.branding_image: str = ''
        self.rail_style: str = 'solid_line'  # toggled via preferences

        # Prototype boards (perfboard / stripboard) — appearance is set from prefs
        self.wire_style: str = 'jumper'       # style for newly drawn wires (see WIRE_STYLES)
        self.proto_pad_shape: str = 'round'   # 'round' | 'square'
        self.proto_board_color: str = ''      # '' = per-board default (PROTO_BOARD_COLORS)
        self.proto_finish: str = ''           # '' = per-board default: tin (perf) / copper (strip)
        self.proto_labels: bool = True        # row letters / column numbers round the grid
        self.proto_mount_holes: bool = True   # corner mounting holes
        self._cut_hover: Optional[StripCut] = None   # cut under the pointer in MODE_CUT
        self.on_status: Optional[callable] = None    # called(text) for short status-bar hints

        self._placing_probe: Optional[str] = None   # probe name pending placement
        self._probe_drag: bool = False              # True = drag-to-place (release to commit)
        self._probe_hover: Optional[Hole] = None    # hovered hole in probe mode
        self._hover_probe_name: Optional[str] = None  # hovered placed probe (delete mode)
        self._dragging_probe_label: Optional[str] = None   # probe whose flag is being dragged
        self._drag_label_start_mouse: Tuple[int, int] = (0, 0)
        self._drag_label_start_offset: Tuple[int, int] = (0, 0)

        self._rpi_long_labels: bool = False   # toggle for RPi alt-function pin names
        self._dip_fn_labels:   bool = False   # toggle for DIP IC pin-function labels

        # Callbacks
        self.on_placed: Optional[callable] = None
        self.on_probe_placed: Optional[callable] = None  # called with probe name
        self.on_history_change: Optional[callable] = None  # called(can_undo, can_redo)
        self.on_restore: Optional[callable] = None  # called after undo/redo for full UI refresh
        self.on_terminal_right_click: Optional[callable] = None  # called(term_name, screen_pos)
        self.on_board_changed: Optional[callable] = None  # called after any edit affecting connectivity

        # Simulation overlay
        self._sim_result = None   # SimResult or None
        self.voltage_offsets = {}  # net -> manual offset from its measured hole
        self._voltage_rects = {}   # net -> (label rect, hole position)
        self._dragging_voltage = None

        # Undo / redo
        self._undo_stack: list = []
        self._redo_stack: list = []
        self._drag_pre_snap: Optional[dict] = None   # snapshot saved at drag start

        # Zoom / pan state
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._pan_initialized: bool = False
        self._view_rotation: int = 0   # 0/90/180/270, clockwise, display-only
        self._user_interacted: bool = False
        self._mid_drag: bool = False
        self._mid_drag_start: Tuple[int, int] = (0, 0)
        self._pan_at_drag_start: Tuple[float, float] = (0.0, 0.0)

        self.SetMinSize((400, 300))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)

        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        self.Bind(wx.EVT_LEFT_DCLICK, self._on_left_dclick)
        self.Bind(wx.EVT_LEFT_UP, self._on_left_up)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_RIGHT_DOWN, self._on_right_down)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.Bind(wx.EVT_MOUSEWHEEL, self._on_mousewheel)
        self.Bind(wx.EVT_MIDDLE_DOWN, self._on_middle_down)
        self.Bind(wx.EVT_MIDDLE_UP, self._on_middle_up)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_TIMER, self._on_ghost_track_timer, self._ghost_track_timer)

    # ------------------------------------------------------------------
    # Public API (called from window / tray)
    # ------------------------------------------------------------------

    def rebuild_layout(self) -> None:
        """Rebuild CanvasLayout from current board.layout and stored prefs."""
        self.layout = CanvasLayout(self.board.layout, self.layout.binding_post_side,
                                   self.show_branding, self.layout.rail_split,
                                   self.layout.num_terminals, proto=self.board.proto)
        self._pan_initialized = False   # trigger re-fit on next paint
        self.Refresh()

    def rotate_view(self) -> None:
        """Rotate the on-screen view 90° clockwise (does not affect the model)."""
        self._view_rotation = (self._view_rotation + 90) % 360
        self._pan_initialized = False   # re-fit to the (possibly transposed) canvas
        self.Refresh()

    def reload_board(self, board: Breadboard) -> None:
        """Replace the active board and resync all derived state (module pins, etc.)."""
        self.board = board
        self.voltage_offsets.clear()
        self._dragging_probe_label = None
        self.clear_all_scope_probes()
        self.clear_simulation()
        self._populate_module_pins()
        self.Refresh()

    # ------------------------------------------------------------------
    # Undo / redo
    # ------------------------------------------------------------------

    @staticmethod
    def _ann_to_json(a) -> dict:
        if isinstance(a, DrawLine):
            return {'kind': 'line', 'x1': a.x1, 'y1': a.y1, 'x2': a.x2, 'y2': a.y2,
                    'color': a.color, 'width': a.width}
        if isinstance(a, DrawRect):
            return {'kind': 'rect', 'x1': a.x1, 'y1': a.y1, 'x2': a.x2, 'y2': a.y2,
                    'color': a.color, 'width': a.width,
                    'fill': a.fill, 'fill_color': a.fill_color}
        if isinstance(a, DrawText):
            return {'kind': 'text', 'x': a.x, 'y': a.y, 'text': a.text,
                    'color': a.color, 'font_size': a.font_size,
                    'bold': a.bold, 'italic': a.italic, 'angle': a.angle,
                    'fill': a.fill, 'fill_color': a.fill_color,
                    'border_color': a.border_color, 'width': a.width}
        if isinstance(a, DrawCircle):
            return {'kind': 'circle', 'cx': a.cx, 'cy': a.cy, 'r': a.r,
                    'color': a.color, 'width': a.width,
                    'fill': a.fill, 'fill_color': a.fill_color}
        if isinstance(a, DrawTextBox):
            return {'kind': 'textbox', 'x1': a.x1, 'y1': a.y1, 'x2': a.x2, 'y2': a.y2,
                    'text': a.text, 'color': a.color, 'width': a.width,
                    'fill': a.fill, 'fill_color': a.fill_color,
                    'font_size': a.font_size, 'bold': a.bold, 'italic': a.italic,
                    'text_color': a.text_color, 'angle': a.angle}
        return {}

    @staticmethod
    def _ann_from_json(d: dict):
        k = d.get('kind')
        if k == 'line':
            return DrawLine(d['x1'], d['y1'], d['x2'], d['y2'],
                            d.get('color', '#333333'), d.get('width', 2))
        if k == 'rect':
            return DrawRect(d['x1'], d['y1'], d['x2'], d['y2'],
                            d.get('color', '#333333'), d.get('width', 2),
                            d.get('fill', False), d.get('fill_color', '#dddddd'))
        if k == 'text':
            return DrawText(d['x'], d['y'], d['text'],
                            d.get('color', '#222222'), d.get('font_size', 11),
                            d.get('bold', False), d.get('italic', False),
                            int(d.get('angle', 0)) % 360,
                            fill=d.get('fill', False), fill_color=d.get('fill_color', '#fffbe6'),
                            border_color=d.get('border_color', '#333333'), width=d.get('width', 0))
        if k == 'circle':
            return DrawCircle(d['cx'], d['cy'], d['r'],
                              d.get('color', '#333333'), d.get('width', 2),
                              d.get('fill', False), d.get('fill_color', '#dddddd'))
        if k == 'textbox':
            return DrawTextBox(d['x1'], d['y1'], d['x2'], d['y2'],
                               text=d.get('text', ''), color=d.get('color', '#333333'),
                               width=d.get('width', 1), fill=d.get('fill', True),
                               fill_color=d.get('fill_color', '#fffbe6'),
                               font_size=d.get('font_size', 10), bold=d.get('bold', False),
                               italic=d.get('italic', False),
                               text_color=d.get('text_color', '#222222'),
                               angle=int(d.get('angle', 0)) % 360)
        return None

    def _board_snapshot(self) -> dict:
        """Capture the full mutable board state as a JSON-serialisable dict."""
        from .model.session import _hole_to_json
        b = self.board
        return {
            'terminals': {n: net for n in TERMINAL_NAMES
                          if (net := b.get_terminal_net(n))},
            'placements': [
                {'ref': ref, 'type_id': p.type_id, 'flipped': p.flipped,
                 'led_color': p.led_color,
                 'pins': [[pn, _hole_to_json(h)] for pn, h in sorted(p.pin_holes.items())]}
                for ref, p in b.placements.items()
            ],
            'wires': [
                {'h1': _hole_to_json(w.h1), 'h2': _hole_to_json(w.h2), 'color': w.color,
                 **({'mid': list(w.mid_point)} if w.mid_point else {}),
                 **({'style': w.style} if w.style != 'jumper' else {})}
                for w in b.wires
            ],
            'cuts': sorted(c.to_json() for c in b.cuts),
            'probes': {
                n: {
                    'hole': _hole_to_json(b.get_probe_hole(n)) if b.get_probe_hole(n) else None,
                    'net': b.get_probe_net(n),
                    'offset': list(b.get_probe_label_offset(n)),
                }
                for n in PROBE_NAMES
                if b.get_probe_hole(n) is not None or b.get_probe_net(n)
            },
            'module_positions': {ref: list(pos)
                                  for ref, pos in b.module_positions.items()},
            'annotations': [self._ann_to_json(a) for a in self._annotations],
            'voltage_offsets': self.voltage_offsets.copy(),
        }

    def _restore_snapshot(self, snap: dict) -> None:
        """Overwrite the current board state with a snapshot dict (in-place)."""
        from .model.session import _hole_from_json
        b = self.board
        b._placements.clear()
        b._wires.clear()
        b._terminal_nets.clear()
        for n in PROBE_NAMES:
            b._probe_holes[n] = None
            b._probe_nets[n] = ''
            b._probe_offsets[n] = (0, 0)
        b._module_positions.clear()
        b.clear_cuts()
        for c in snap.get('cuts', []):
            b.add_cut(StripCut.from_json(c))

        for name, net in snap.get('terminals', {}).items():
            b.assign_terminal(name, net)
        for p in snap.get('placements', []):
            pin_holes = {int(pn): _hole_from_json(h) for pn, h in p['pins']}
            b.place(PlacedComponent(
                ref=p['ref'], type_id=p['type_id'],
                pin_holes=pin_holes, flipped=p['flipped'],
                led_color=p.get('led_color', ''),
            ))
        for w in snap.get('wires', []):
            wire = b.add_wire(_hole_from_json(w['h1']), _hole_from_json(w['h2']), w['color'],
                              style=w.get('style', 'jumper'))
            if 'mid' in w and len(w['mid']) == 2:
                wire.mid_point = (int(w['mid'][0]), int(w['mid'][1]))
        for name, info in snap.get('probes', {}).items():
            if info.get('hole'):
                b.place_probe(name, _hole_from_json(info['hole']))
            if info.get('net'):
                b.assign_probe_net(name, info['net'])
            off = info.get('offset')
            if off and len(off) == 2:
                b.set_probe_label_offset(name, int(off[0]), int(off[1]))
        for ref, pos in snap.get('module_positions', {}).items():
            b.set_module_position(ref, int(pos[0]), int(pos[1]))
        self.voltage_offsets = snap.get('voltage_offsets', {}).copy()
        self._annotations = [a for d in snap.get('annotations', [])
                              if (a := self._ann_from_json(d)) is not None]

        self._populate_module_pins()

    def push_undo(self) -> None:
        """Save current board state to undo stack and clear the redo stack."""
        self._undo_stack.append(self._board_snapshot())
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._notify_history()

    def _notify_history(self) -> None:
        if self.on_history_change:
            self.on_history_change(bool(self._undo_stack), bool(self._redo_stack))

    def clear_history(self) -> None:
        """Discard undo/redo history (call after session load)."""
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._notify_history()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._board_snapshot())
        self._restore_snapshot(self._undo_stack.pop())
        self._post_restore()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._board_snapshot())
        self._restore_snapshot(self._redo_stack.pop())
        self._post_restore()

    def _post_restore(self) -> None:
        """Reset transient UI state after undo/redo and trigger a full refresh."""
        self._selected_ref = None
        self._selected_wire = None
        self._selected_probe = None
        self._selected_ann_idx = None
        self._drag_comp = None
        self._drag_pre_snap = None
        self._ghost = None
        self._wire_start = None
        self._pin_drag_ref = None
        self._pin_drag_num = None
        self._pin_drag_hole = None
        self._notify_history()
        if self.on_placed:
            self.on_placed('')
        if self.on_restore:
            self.on_restore()
        self.Refresh()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._dragging_voltage = None
        self._cut_hover = None
        self._wire_start = None
        self._ghost = None
        self._place_pin1 = None
        self._selected_wire = None
        self._selected_ref = None
        self._selected_probe = None
        self._selected_ann_idx = None
        self._pin_drag_ref  = None
        self._pin_drag_num  = None
        self._pin_drag_hole = None
        self._wire_end_drag_wire = None
        self._wire_end_drag_which = None
        self._wire_end_drag_hole = None
        self._wire_end_drag_pre_snap = None
        if mode != MODE_PROBE:
            self._placing_probe = None
            self._probe_drag = False
            self._probe_hover = None
        if mode != MODE_DELETE:
            self._hover_probe_name = None
        if mode not in (MODE_NET_HIGHLIGHT, MODE_NET_PROBE):
            self._net_hl_holes = set()
            self._net_hl_name  = ''
        if mode != MODE_NET_PROBE:
            self._net_probe_cb = None
        if mode not in _DRAW_MODES:
            self._draw_start = None
            self._draw_preview = None
        if mode != MODE_DELETE:
            self._hover_ann_idx = None
        self.Refresh()

    def begin_probe_place(self, probe_name: str) -> None:
        """Start probe placement mode — next hole click places the probe."""
        self.set_mode(MODE_PROBE)
        self._placing_probe = probe_name
        self._probe_drag = False
        self.SetFocus()

    def set_scope_probe(self, ch_idx: int, color_hex: str, label: str, hole) -> None:
        self._scope_probes[ch_idx] = (hole, color_hex, label)
        self.Refresh()

    def clear_scope_probe(self, ch_idx: int) -> None:
        self._scope_probes.pop(ch_idx, None)
        self.Refresh()

    def clear_all_scope_probes(self) -> None:
        self._scope_probes.clear()
        self.Refresh()

    def begin_net_probe(self, callback) -> None:
        """Enter net-probe mode; callback(net_name, hole) is called on each hole click."""
        self._net_probe_cb = callback
        self.set_mode(MODE_NET_PROBE)
        self.SetCursor(wx.Cursor(wx.CURSOR_CROSS))
        self.SetFocus()

    def end_net_probe(self) -> None:
        if self.mode == MODE_NET_PROBE:
            self.set_mode(MODE_SELECT)
            self._net_hl_holes = set()
            self._net_hl_name = ''
            self.SetCursor(wx.NullCursor)
            self.Refresh()

    def begin_probe_drag(self, probe_name: str) -> None:
        """Start probe placement via drag — release over a hole to place."""
        self.push_undo()
        self.board.remove_probe(probe_name)
        self.board.assign_probe_net(probe_name, '')   # clear so placement re-detects net
        self.set_mode(MODE_PROBE)
        self._placing_probe = probe_name
        self._probe_drag = True
        self.CaptureMouse()
        self.SetFocus()

    def delete_selection(self) -> None:
        """Delete whichever object is currently selected."""
        if self._selected_wire is not None:
            self.push_undo()
            self.board.remove_wire(self._selected_wire)
            self._selected_wire = None
            self._notify_board_changed()
            self.Refresh()
        elif self._selected_ref is not None:
            self.push_undo()
            self.layout.clear_module_ref(self._selected_ref)
            self.board.remove(self._selected_ref)
            if self.on_placed:
                self.on_placed(self._selected_ref)
            self._selected_ref = None
            self.Refresh()
        elif self._selected_probe is not None:
            self.push_undo()
            self.board.remove_probe(self._selected_probe)
            if self.on_probe_placed:
                self.on_probe_placed(self._selected_probe)
            self._selected_probe = None
            self.Refresh()
        elif self._selected_ann_idx is not None:
            if 0 <= self._selected_ann_idx < len(self._annotations):
                self.push_undo()
                self._annotations.pop(self._selected_ann_idx)
            self._selected_ann_idx = None
            self._hover_ann_idx = None
            self._drag_ann_idx = None
            self._drag_ann_orig = None
            self._drag_ann_pre_snap = None
            self._resize_handle_idx = None
            self.Refresh()

    def begin_place(self, comp_def: ComponentDef, ref: str) -> None:
        """Called from the tray when a component card is clicked."""
        self._ghost = DragGhost(comp_def=comp_def, ref=ref)
        if self.board.proto is not None:
            self._ghost.flipped = default_turns(self.board, comp_def)
        self._place_pin1 = None
        self._ratsnest_notice_dismissed = ''   # allow this placement's own notice to show
        self.SetFocus()   # so key events (Escape) reach the canvas
        # The tray card that was just clicked lives outside the canvas, so the
        # mouse starts this placement off-canvas (no EVT_MOTION there yet) —
        # poll its position until it moves over the canvas and EVT_MOTION takes over.
        if not self._ghost_track_timer.IsRunning():
            self._ghost_track_timer.Start(30)
        self.Refresh()

    def _update_ghost_follow(self, px: int, py: int) -> None:
        """Shared by _on_motion and the off-canvas poll timer: move the ghost
        preview to (px, py) and re-snap its anchor hole."""
        self._ghost_pos = (px, py)
        if self._ghost is None:
            return
        comp_def = self._ghost.comp_def
        if comp_def.is_module:
            return   # module ghost always follows mouse; no snap needed
        anchor = self.layout.nearest_hole(px, py)
        if comp_def.pin_count == 2 and not comp_def.is_dip:
            self._ghost.anchor = anchor  # accept tie strip or power rail
        else:
            self._ghost.anchor = anchor if isinstance(anchor, (TieHole, GridHole)) else None

    def _on_ghost_track_timer(self, _evt) -> None:
        if self._ghost is None:
            self._ghost_track_timer.Stop()
            return
        client_pos = self.ScreenToClient(wx.GetMousePosition())
        self._pointer_over_canvas = self.GetClientRect().Contains(client_pos)
        px, py = self._board_pos(client_pos.x, client_pos.y)
        self._update_ghost_follow(px, py)
        self.Refresh()

    def _commit_place(self, px: int, py: int) -> bool:
        """Place the current ghost at canvas position (px, py). Returns True on success."""
        if self._ghost is None:
            return False
        comp_def = self._ghost.comp_def
        ref = self._ghost.ref

        # Free-floating module: place at raw canvas position (no snap needed)
        if comp_def.is_module:
            self.push_undo()
            mx, my = int(px), int(py)
            self.board.set_module_position(ref, mx, my)
            pin_holes = {pin: ModulePin(ref=ref, pin=pin)
                         for pin in comp_def.pin_offsets}
            placed = PlacedComponent(ref=ref, type_id=comp_def.type_id,
                                     pin_holes=pin_holes, flipped=self._ghost.flipped)
            self.board.place(placed)
            self._sync_module_pins(ref)
            self._ghost = None
            if self.on_placed:
                self.on_placed(ref)
            self.Refresh()
            return True

        clicked = self.layout.nearest_hole(px, py)
        if clicked is None:
            return False

        # Two-pin non-DIP components use a two-step click flow.
        # They can land on any hole (tie strip OR power rail).
        if comp_def.pin_count == 2 and not comp_def.is_dip:
            if self._place_pin1 is None:
                # First click: lock pin 1, keep ghost active for pin 2
                self._place_pin1 = clicked
                self.Refresh()
                return True
            else:
                # Second click: place with both pins.
                # For diode-family parts pin 1=K, pin 2=A — first click anchors A (pin 2).
                self.push_undo()
                if comp_def.type_id in ('LED', 'D', 'D_Zener'):
                    pin_holes = {2: self._place_pin1, 1: clicked}
                else:
                    pin_holes = {1: self._place_pin1, 2: clicked}
                led_color = comp_def.color if comp_def.type_id == 'LED' else ''
                placed = PlacedComponent(ref=ref, type_id=comp_def.type_id,
                                         pin_holes=pin_holes, flipped=False,
                                         led_color=led_color)
                self.board.place(placed)
                self._ghost = None
                self._place_pin1 = None
                if self.on_placed:
                    self.on_placed(ref)
                self.Refresh()
                return True

        # Single-click placement (DIP, 3-pin, etc.) — anchor must be a tie / grid hole
        if not isinstance(clicked, (TieHole, GridHole)):
            return False
        flipped = self._ghost.flipped
        try:
            pin_holes = self._resolve_pin_holes(comp_def, clicked, flipped, ref=ref)
        except (AssertionError, IndexError, KeyError):
            return False
        if not self._pin_holes_valid(pin_holes):
            return False
        self.push_undo()
        placed = PlacedComponent(ref=ref, type_id=comp_def.type_id,
                                 pin_holes=pin_holes, flipped=flipped)
        self.board.place(placed)
        self._ghost = None
        if self.on_placed:
            self.on_placed(ref)
        self.Refresh()
        return True

    # ------------------------------------------------------------------
    # Prototype boards: wire styles, track cuts, grid placement helpers
    # ------------------------------------------------------------------

    def _status(self, text: str) -> None:
        if self.on_status:
            self.on_status(text)

    @staticmethod
    def _bridge_ok(h1: Hole, h2: Hole) -> bool:
        """Solder bridges only join neighbouring grid holes (incl. diagonal)."""
        return (isinstance(h1, GridHole) and isinstance(h2, GridHole)
                and max(abs(h1.col - h2.col), abs(h1.row - h2.row)) == 1)

    def _wire_color_for_style(self, style: str) -> str:
        if style == 'bare':
            return '#c4c8cc'
        if style == 'bridge':
            return '#b9bdc2'
        return self.next_wire_color()

    def _cut_target(self, px: float, py: float) -> Optional[StripCut]:
        """The cut a click at (px, py) would toggle, or None if not on a strip."""
        if self.board.proto is None:
            return None
        cut = self.layout.nearest_cut(px, py, self.board.strip_axis())
        if cut is None:
            return None
        h = GridHole(cut.col, cut.row)
        if cut.at_hole:
            if not self.board.is_strip_hole(h) and cut not in self.board.cuts:
                return None
        elif not self.board.has_strip_link(h, self.board.strip_next(h)) \
                and cut not in self.board.cuts:
            return None
        return cut

    def _toggle_cut_at(self, px: float, py: float) -> None:
        cut = self._cut_target(px, py)
        if cut is None:
            if self.board.proto is not None and self.board.layout == 'perfboard' \
                    and not self.board.bus_rows():
                self._status('Plain perfboard pads are already isolated — '
                             'track cuts apply to stripboard strips and bus rows.')
            return
        self.push_undo()
        now = self.board.toggle_cut(cut)
        where = repr(GridHole(cut.col, cut.row))
        if cut.at_hole:
            self._status(f'{"Cut" if now else "Removed cut"} at hole {where}')
        else:
            nxt = self.board.strip_next(GridHole(cut.col, cut.row))
            self._status(f'{"Cut" if now else "Removed cut"} between {where} and {nxt!r}')
        self._notify_board_changed()
        self.Refresh()

    def auto_cut_dips(self) -> int:
        """Stripboard helper: cut every strip that runs between pins of a placed
        DIP IC (the usual 'cut the tracks under the chip' step). Returns the
        number of new cuts."""
        if self.board.proto is None:
            return 0
        new_cuts = []
        for placed in self.board.placements.values():
            comp_def = ALL_DEFS.get(placed.type_id)
            if comp_def is None or not comp_def.is_dip or comp_def.is_module:
                continue
            for cut in auto_dip_cuts(self.board, placed.pin_holes):
                if cut not in self.board.cuts and cut not in new_cuts:
                    new_cuts.append(cut)
        if not new_cuts:
            return 0
        self.push_undo()
        for cut in new_cuts:
            self.board.add_cut(cut)
        self._notify_board_changed()
        self.Refresh()
        return len(new_cuts)

    def clear_cuts(self) -> int:
        n = len(self.board.cuts)
        if n:
            self.push_undo()
            self.board.clear_cuts()
            self._notify_board_changed()
            self.Refresh()
        return n

    def _dip_span(self, ref: Optional[str], comp_def: ComponentDef) -> int:
        fp = ''
        if ref and self.netlist:
            nc = self.netlist.components.get(ref)
            fp = getattr(nc, 'footprint', '') if nc else ''
        return dip_row_span(comp_def, fp)

    def _grid_anchor(self, placed: PlacedComponent, comp_def: ComponentDef) -> Optional[GridHole]:
        pin = grid_anchor_pin(comp_def)
        hole = placed.pin_holes.get(pin) if pin is not None else None
        return hole if isinstance(hole, GridHole) else None

    @staticmethod
    def _dip_pin_side(hole: Hole, xy, dip_horiz: bool, bounds) -> Tuple[bool, bool]:
        """(is_top, is_bot) for a DIP leg: which long edge of the body it sits
        on. 'top' is the lower-coordinate edge along the row-crossing axis."""
        if isinstance(hole, TieHole):
            return hole.row in TOP_ROWS, hole.row in BOT_ROWS
        if isinstance(hole, GridHole) and xy is not None:
            x_min, x_max, y_min, y_max = bounds
            if dip_horiz:
                mid = (y_min + y_max) / 2.0
                return xy[1] < mid, xy[1] > mid
            mid = (x_min + x_max) / 2.0
            return xy[0] < mid, xy[0] > mid
        return False, False

    @staticmethod
    def _dip_is_horiz(pin_holes: Dict[int, Hole], flipped, xs, ys) -> bool:
        """DIP body orientation. Grid boards know it exactly from the rotation
        (narrow DIP-4/6 bodies can be taller than wide); breadboards keep the
        upstream pixel-spread heuristic."""
        if pin_holes and all(isinstance(h, GridHole) for h in pin_holes.values()):
            return int(flipped) % 2 == 0
        return (max(xs) - min(xs)) >= (max(ys) - min(ys))

    def _highlight_net_by_name(self, net_name: str) -> None:
        """Highlight all board holes belonging to the named schematic net."""
        if not self.netlist:
            return
        uf = self.board.build_connectivity()
        pins = schematic_pin_holes(self.board, self.netlist, uf)
        net = self.netlist.net_by_name(net_name)
        roots = {uf.find(pins[p.ref, p.pin]) for p in net.pins
                 if (p.ref, p.pin) in pins} if net else set()
        self._net_hl_holes = {h for h in uf._parent if uf.find(h) in roots}
        self._net_hl_name = net_name

    def _hl_net_name_from_holes(self, uf) -> str:
        """Return the schematic net name for the currently highlighted holes."""
        if not self.netlist or not self._net_hl_holes:
            return ''
        pins = schematic_pin_holes(self.board, self.netlist, uf)
        for net in self.netlist.nets:
            for pn in net.pins:
                if pins.get((pn.ref, pn.pin)) in self._net_hl_holes:
                    return net.name
        return ''

    def set_highlighted(self, holes: Set[Hole], kind: Optional[IssueKind] = None) -> None:
        self._highlighted_holes = {h: kind for h in holes}
        self.Refresh()

    def clear_highlights(self) -> None:
        self._highlighted_holes = {}
        self._validation_icons.clear()
        self.clear_simulation()

    def _notify_board_changed(self) -> None:
        """Tell the owning window connectivity may have changed, so it can re-validate
        and keep any displayed validation markers from going stale."""
        if self.on_board_changed:
            self.on_board_changed()

    def set_validation_result(self, result) -> None:
        """Store validation issues; position icons at the relevant component."""
        hole_kind: Dict[Hole, IssueKind] = {}
        self._validation_icons.clear()
        for issue in result.issues:
            if not issue.holes:
                continue
            hole_set = set(issue.holes)
            # Prefer a component pin, otherwise use the issue's centroid.
            pin = next((h for part in self.board.placements.values()
                        for h in part.pin_holes.values()
                        if h in hole_set and self.layout.hole_xy(h) is not None), None)
            anchors = (pin,) if pin is not None else tuple(issue.holes)
            self._validation_icons.append((anchors, issue.kind))
            for hole in issue.holes:
                hole_kind.setdefault(hole, issue.kind)
        self._highlighted_holes = hole_kind
        self.Refresh()

    def set_simulation_result(self, result) -> None:
        self._voltage_rects.clear()
        self._dragging_voltage = None
        self._sim_result = result
        self.Refresh()

    def clear_simulation(self) -> None:
        self.set_simulation_result(None)

    def _led_forward_voltage(self, ref: str) -> Optional[float]:
        """Return simulated V_anode - V_cathode for a placed LED, or None."""
        if self._sim_result is None or not self._sim_result.net_voltages:
            return None
        if self.netlist is None:
            return None
        nets = self.netlist.nets_for_ref(ref)
        net_k = nets.get(1)   # pin 1 = K
        net_a = nets.get(2)   # pin 2 = A
        if net_k is None or net_a is None:
            return None
        v_k = self._sim_result.net_voltages.get(net_k.name)
        v_a = self._sim_result.net_voltages.get(net_a.name)
        if v_k is None or v_a is None:
            return None
        return v_a - v_k

    def set_rpi_long_labels(self, long: bool) -> None:
        self._rpi_long_labels = long
        self.Refresh()

    def set_dip_fn_labels(self, on: bool) -> None:
        self._dip_fn_labels = on
        self.Refresh()

    def set_wire_color(self, color: Optional[str]) -> None:
        """Set a fixed wire color hex string, or None to cycle automatically."""
        self._wire_color_fixed = color

    def next_wire_color(self) -> str:
        if self._wire_color_fixed is not None:
            return self._wire_color_fixed
        c = WIRE_COLORS[self._wire_color_idx % len(WIRE_COLORS)]
        self._wire_color_idx += 1
        return c

    # The view is rotated for *display only*: the board is drawn normally
    # into an off-screen bitmap, which is then rotated as a whole onto the
    # screen (see _on_paint). All of the helpers below translate between
    # that unrotated "logical" drawing space (where pan/zoom/layout live)
    # and physical window-pixel space (where mouse events arrive).

    def _logical_client_size(self) -> Tuple[int, int]:
        """Client size as seen by the unrotated drawing space."""
        cw, ch = self.GetClientSize()
        if self._view_rotation in (90, 270):
            return ch, cw
        return cw, ch

    def _unrotate_point(self, px: float, py: float) -> Tuple[float, float]:
        """Map a physical window-pixel point to logical drawing-space pixels.

        Exact inverse of wx.Image.Rotate90(clockwise=True), which maps a
        source pixel (x, y) in a w×h image to (h-1-y, x) in the rotated
        h×w image. Omitting the "-1" (as an earlier version of this method
        did) is off by one physical pixel per turn — usually invisible, but
        it nudges hole hit-testing right at a hole/pitch boundary, which can
        make a click snap to the wrong hole in a rotated view.
        """
        turns = self._view_rotation // 90
        if not turns:
            return px, py
        w, h = self.GetClientSize()
        x, y = px, py
        for _ in range(turns):
            x, y = y, w - 1 - x
            w, h = h, w
        return x, y

    def _unrotate_vector(self, dx: float, dy: float) -> Tuple[float, float]:
        """Map a physical-space drag delta to a logical drawing-space delta."""
        for _ in range(self._view_rotation // 90):
            dx, dy = dy, -dx
        return dx, dy

    def _board_pos(self, px: int, py: int) -> Tuple[float, float]:
        """Convert a window-pixel mouse position to board-pixel coordinates."""
        px, py = self._unrotate_point(px, py)
        return (px - self._pan_x) / self._zoom, (py - self._pan_y) / self._zoom

    def _fit_view(self) -> None:
        """Reset zoom and pan so the board fits centred in the window."""
        cw, ch = self._logical_client_size()
        if cw <= 0 or ch <= 0:
            return
        bw = self.layout.total_width()
        bh = self.layout.total_height
        _pad = 12
        self._zoom = min((cw - _pad * 2) / bw, (ch - _pad * 2) / bh)
        self._pan_x = (cw - bw * self._zoom) / 2
        self._pan_y = (ch - bh * self._zoom) / 2
        self.Refresh()

    def zoom_center(self, factor: float) -> None:
        """Zoom in (factor > 1) or out (factor < 1) centred on the canvas."""
        cw, ch = self._logical_client_size()
        cx, cy = cw / 2, ch / 2
        new_zoom = max(0.15, min(5.0, self._zoom * factor))
        scale = new_zoom / self._zoom
        self._pan_x = cx - (cx - self._pan_x) * scale
        self._pan_y = cy - (cy - self._pan_y) * scale
        self._zoom = new_zoom
        self.Refresh()

    def _on_size(self, _evt) -> None:
        if not self._user_interacted:
            self._pan_initialized = False
        self.Refresh()

    # ------------------------------------------------------------------
    # Mouse event handlers
    # ------------------------------------------------------------------

    def _on_key_down(self, evt: wx.KeyEvent) -> None:
        key = evt.GetKeyCode()
        if key == wx.WXK_ESCAPE:
            self._ghost = None
            self._place_pin1 = None
            self._wire_start = None
            self._drag_comp = None
            self._selected_wire = None
            self._draw_start = None
            self._draw_preview = None
            self.Refresh()
        elif key in (ord('R'), ord('r')):
            # Rotate during placement, or rotate selected component.
            # 2-pin: only before pin1 is locked (flips the step-1 preview direction).
            if self._ghost is not None and (
                    self._ghost.comp_def.pin_count != 2 or self._place_pin1 is None):
                cd = self._ghost.comp_def
                n_rots = 4 if (cd.is_module or (not cd.is_dip and cd.pin_count >= 3)
                               or (self.board.proto is not None and cd.pin_count >= 3)) else 2
                self._ghost.flipped = (self._ghost.flipped + 1) % n_rots
                self.Refresh()
            elif self._selected_ann_idx is not None and self._rotate_text_annotation(self._selected_ann_idx):
                pass
            elif self._selected_ref is not None:
                self._flip_component(self._selected_ref)
        elif key in (wx.WXK_DELETE, wx.WXK_BACK):
            self.delete_selection()
        elif key == wx.WXK_HOME and evt.ControlDown():
            self._fit_view()
        elif key in (ord('+'), ord('='), wx.WXK_NUMPAD_ADD):
            self.zoom_center(1.2)
        elif key in (ord('-'), wx.WXK_NUMPAD_SUBTRACT):
            self.zoom_center(1 / 1.2)
        else:
            evt.Skip()

    def _on_left_down(self, evt: wx.MouseEvent) -> None:
        # Ratsnest notice's close button — screen-space, checked first so it's
        # clickable even while a placement ghost is active.
        if self._ratsnest_close_rect is not None \
                and self._ratsnest_close_rect.Contains(evt.GetPosition()):
            self._dismiss_ratsnest_notice()
            return

        px, py = self._board_pos(*evt.GetPosition())

        # Placement mode: ghost is active — click to place, anywhere to cancel wire
        if self._ghost is not None:
            self._commit_place(px, py)
            return

        if self.mode == MODE_WIRE:
            hole = self.layout.nearest_hole(px, py)
            if hole is not None:
                self.SetFocus()   # grab focus so Escape/hotkeys reach the canvas
                if self._wire_start is None:
                    self._wire_start = hole
                else:
                    if hole != self._wire_start:
                        style = self.wire_style
                        if style == 'bridge' and not self._bridge_ok(self._wire_start, hole):
                            self._status('Solder bridges join two neighbouring holes only '
                                         '— pick a hole next to the first one.')
                            self.Refresh()
                            return
                        if self.board.wire_at(self._wire_start, hole) is None:
                            self.push_undo()
                            self.board.add_wire(self._wire_start, hole,
                                                color=self._wire_color_for_style(style),
                                                style=style)
                            self._notify_board_changed()
                    self._wire_start = None
                    self.Refresh()
            return

        if self.mode == MODE_CUT:
            self._toggle_cut_at(px, py)
            return

        if self.mode == MODE_PROBE and self._placing_probe:
            hole = self.layout.nearest_probe_hole(px, py)
            if hole is not None:
                self.push_undo()
                self.board.place_probe(self._placing_probe, hole)
                name = self._placing_probe
                self._placing_probe = None
                self.set_mode(MODE_SELECT)
                if self.on_probe_placed:
                    self.on_probe_placed(name)
                self.Refresh()
            return

        if self.mode == MODE_DELETE:
            self._try_delete(px, py)
            return

        if self.mode == MODE_NET_HIGHLIGHT:
            # Hit-test the net-labels overlay (screen space) before board coords
            sx, sy = self._unrotate_point(*evt.GetPosition())
            for rx, ry, rw, rh, row_net in self._net_label_rows:
                if rx <= sx <= rx + rw and ry <= sy <= ry + rh:
                    if self._net_hl_name == row_net:
                        # Clicking the already-highlighted net again turns it off.
                        self._net_hl_holes = set()
                        self._net_hl_name  = ''
                    else:
                        self._highlight_net_by_name(row_net)
                    self.Refresh()
                    return
            # Fall back to hole proximity (board space)
            hole = self.layout.nearest_hole(px, py)
            if hole is not None:
                if isinstance(hole, Terminal):
                    # Terminal binding posts are not in the UnionFind — look up
                    # their assigned schematic net and highlight from there.
                    net = self.board.get_terminal_net(hole.name)
                    if net:
                        self._highlight_net_by_name(net)
                        self._net_hl_holes.add(hole)
                    else:
                        self._net_hl_holes = set()
                        self._net_hl_name  = ''
                else:
                    uf = self.board.build_connectivity()
                    root = uf.find(hole)
                    self._net_hl_holes = {h for h in uf._parent if uf.find(h) == root}
                    self._net_hl_name  = self._hl_net_name_from_holes(uf)
            else:
                self._net_hl_holes = set()
                self._net_hl_name  = ''
            self.Refresh()
            return

        if self.mode == MODE_NET_PROBE:
            hole = self.layout.nearest_hole(px, py)
            if hole is not None:
                if isinstance(hole, Terminal):
                    net = self.board.get_terminal_net(hole.name)
                    if net:
                        self._highlight_net_by_name(net)
                        self._net_hl_holes.add(hole)
                        self._net_hl_name = net
                        if self._net_probe_cb:
                            self._net_probe_cb(net, hole)
                else:
                    uf = self.board.build_connectivity()
                    root = uf.find(hole)
                    self._net_hl_holes = {h for h in uf._parent if uf.find(h) == root}
                    self._net_hl_name  = self._hl_net_name_from_holes(uf)
                    if self._net_hl_name and self._net_probe_cb:
                        self._net_probe_cb(self._net_hl_name, hole)
            self.Refresh()
            return

        if self.mode == MODE_DRAW_TEXTBOX:
            if self._draw_start is None:
                self._draw_start = (px, py)
                self._draw_preview = (px, py)
            else:
                x1, y1 = self._draw_start
                if abs(px - x1) > 4 or abs(py - y1) > 4:
                    dlg = _TextPropsDialog(self.GetTopLevelParent(), multiline=True,
                                           **self._textbox_defaults)
                    if dlg.ShowModal() == wx.ID_OK:
                        self._textbox_defaults = dlg.text_style()
                        if dlg.text:
                            self.push_undo()
                            self._annotations.append(DrawTextBox(
                                x1, y1, px, py, text=dlg.text, **self._textbox_defaults))
                    dlg.Destroy()
                self._draw_start = None
                self._draw_preview = None
                if self._annotations:
                    self._selected_ann_idx = len(self._annotations) - 1
                self.set_mode(MODE_SELECT)
            self.Refresh()
            return

        if self.mode in (MODE_DRAW_LINE, MODE_DRAW_RECT, MODE_DRAW_CIRCLE):
            if self._draw_start is None:
                self._draw_start = (px, py)
                self._draw_preview = (px, py)
            else:
                x1, y1 = self._draw_start
                if abs(px - x1) > 2 or abs(py - y1) > 2:
                    if self.mode == MODE_DRAW_CIRCLE:
                        r = ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
                        dlg = _ShapePropsDialog(self.GetTopLevelParent(), 'Circle properties', has_fill=True,
                                                color=self._shape_defaults['color'],
                                                width=self._shape_defaults['width'],
                                                fill=self._shape_defaults['fill'],
                                                fill_color=self._shape_defaults['fill_color'])
                        if dlg.ShowModal() == wx.ID_OK:
                            self._shape_defaults.update({'color': dlg.color, 'width': dlg.line_width,
                                                         'fill': dlg.fill, 'fill_color': dlg.fill_color})
                            self.push_undo()
                            self._annotations.append(DrawCircle(x1, y1, r,
                                color=dlg.color, width=dlg.line_width,
                                fill=dlg.fill, fill_color=dlg.fill_color))
                        dlg.Destroy()
                    elif self.mode == MODE_DRAW_LINE:
                        dlg = _ShapePropsDialog(self.GetTopLevelParent(), 'Line properties',
                                                color=self._shape_defaults['color'],
                                                width=self._shape_defaults['width'])
                        if dlg.ShowModal() == wx.ID_OK:
                            self._shape_defaults.update({'color': dlg.color, 'width': dlg.line_width})
                            self.push_undo()
                            self._annotations.append(DrawLine(x1, y1, px, py,
                                color=dlg.color, width=dlg.line_width))
                        dlg.Destroy()
                    else:  # DRAW_RECT
                        dlg = _ShapePropsDialog(self.GetTopLevelParent(), 'Rectangle properties', has_fill=True,
                                                color=self._shape_defaults['color'],
                                                width=self._shape_defaults['width'],
                                                fill=self._shape_defaults['fill'],
                                                fill_color=self._shape_defaults['fill_color'])
                        if dlg.ShowModal() == wx.ID_OK:
                            self._shape_defaults.update({'color': dlg.color, 'width': dlg.line_width,
                                                         'fill': dlg.fill, 'fill_color': dlg.fill_color})
                            self.push_undo()
                            self._annotations.append(DrawRect(x1, y1, px, py,
                                color=dlg.color, width=dlg.line_width,
                                fill=dlg.fill, fill_color=dlg.fill_color))
                        dlg.Destroy()
                self._draw_start = None
                self._draw_preview = None
                if self._annotations:
                    self._selected_ann_idx = len(self._annotations) - 1
                self.set_mode(MODE_SELECT)
            self.Refresh()
            return

        if self.mode == MODE_DRAW_TEXT:
            dlg = _TextPropsDialog(self.GetTopLevelParent(), **self._text_defaults)
            if dlg.ShowModal() == wx.ID_OK and dlg.text.strip():
                self._text_defaults = dlg.text_style()
                self.push_undo()
                self._annotations.append(DrawText(px, py, dlg.text.strip(), **dlg.label_style()))
                self._selected_ann_idx = len(self._annotations) - 1
                self.set_mode(MODE_SELECT)
            dlg.Destroy()
            self.Refresh()
            return

        if self.mode == MODE_SELECT:
            if self.show_voltage_labels:
                for name, (rect, (cx, cy)) in reversed(self._voltage_rects.items()):
                    if rect.Contains(round(px), round(py)):
                        self._dragging_voltage = (name, rect.x - cx - px, rect.y - cy - py)
                        return
            label_name = self._probe_label_at(px, py)
            if label_name:
                self._dragging_probe_label = label_name
                self._drag_label_start_mouse = (px, py)
                self._drag_label_start_offset = self.board.get_probe_label_offset(label_name)
                self._selected_ref = None
                self._selected_wire = None
                self._selected_probe = label_name
                # Do NOT call CaptureMouse here — on GTK it fires a synthetic
                # motion event at (0,0) which causes a huge coordinate jump.
                self.Refresh()
                return
            pin_hit = self._pin_at(px, py)
            if pin_hit:
                ref, pin_num = pin_hit
                placed = self.board.get_placement(ref)
                self._drag_pre_snap = self._board_snapshot()
                self._pin_drag_ref  = ref
                self._pin_drag_num  = pin_num
                self._pin_drag_hole = placed.pin_holes.get(pin_num) if placed else None
                self._selected_ref  = ref
                self._selected_wire = None
                self._selected_probe = None
                self.SetFocus()
                self.Refresh()
                self.CaptureMouse()
                return
            import copy as _copy
            # Wires render on top of components (see _draw_board), so a click
            # near a wire — including its bend/mid-point — must grab the wire
            # even when it visually overlaps a component's body underneath.
            # Check wire endpoints first — takes priority over body-click/bend.
            end_hit = self._wire_end_at(px, py)
            if end_hit:
                wire, which = end_hit
                self._wire_end_drag_wire = wire
                self._wire_end_drag_which = which
                self._wire_end_drag_hole = getattr(wire, which)
                self._wire_end_drag_pre_snap = self._board_snapshot()
                self._selected_wire = wire
                self._selected_ref = None
                self._selected_probe = None
                self._selected_ann_idx = None
                self.SetFocus()
                if not self.HasCapture():
                    self.CaptureMouse()
                self.Refresh()
                return
            wire = self._wire_at(px, py)
            if wire:
                self._selected_wire = wire
                self._selected_ref = None
                self._selected_probe = None
                self._selected_ann_idx = None
                self.SetFocus()
                # Track for potential bend drag
                self._wire_bend_candidate = wire
                self._wire_bend_start_mouse = (px, py)
                self._wire_bend_pre_snap = self._board_snapshot()
                # Capture at mouse-down so the SplitterWindow sash never
                # receives stray events during the drag.
                if not self.HasCapture():
                    self.CaptureMouse()
                self.Refresh()
                return

            ref = self._comp_at(px, py)
            if ref:
                self._drag_pre_snap = self._board_snapshot()
                self._selected_ref = ref
                self._selected_wire = None
                self._selected_probe = None
                self._drag_comp = ref
                p = self.board.get_placement(ref)
                if p:
                    comp_def = ALL_DEFS.get(p.type_id)
                    if comp_def and comp_def.is_module:
                        mod_pos = self.board.get_module_position(ref)
                        if mod_pos:
                            self._drag_offset = (px - mod_pos[0], py - mod_pos[1])
                    else:
                        pin1_hole = p.pin_holes.get(1)
                        if pin1_hole:
                            xy = self.layout.hole_xy(pin1_hole)
                            if xy:
                                self._drag_offset = (px - xy[0], py - xy[1])
                self.SetFocus()   # grab focus so Delete key reaches the canvas
                self.Refresh()
                self.CaptureMouse()
            else:
                self._selected_wire = None
                self._selected_ref = None
                self._selected_probe = None
                # Check resize handles of currently selected annotation first
                h_idx = None
                if self._selected_ann_idx is not None:
                    h_idx = self._handle_at(self._selected_ann_idx, px, py)
                if h_idx is not None:
                    # Start a resize drag on the selected annotation
                    self._drag_ann_idx = self._selected_ann_idx
                    self._drag_ann_orig = _copy.copy(self._annotations[self._selected_ann_idx])
                    self._drag_ann_start_mouse = (px, py)
                    self._drag_ann_pre_snap = self._board_snapshot()
                    self._resize_handle_idx = h_idx
                    self.SetFocus()
                else:
                    ann_idx = self._ann_at(px, py)
                    if ann_idx is not None:
                        self._selected_ann_idx = ann_idx
                        self._drag_ann_idx = ann_idx
                        self._drag_ann_orig = _copy.copy(self._annotations[ann_idx])
                        self._drag_ann_start_mouse = (px, py)
                        self._drag_ann_pre_snap = self._board_snapshot()
                        self._resize_handle_idx = None
                        self.SetFocus()
                    else:
                        self._selected_ann_idx = None
                self.Refresh()

    def _on_left_dclick(self, evt: wx.MouseEvent) -> None:
        px, py = self._board_pos(*evt.GetPosition())
        if self.mode == MODE_SELECT:
            wire = self._wire_at(px, py)
            if wire and wire.mid_point:
                self.push_undo()
                wire.mid_point = None
                self.Refresh()
                return
            ann_idx = self._ann_at(px, py)
            if ann_idx is not None:
                self._edit_annotation(ann_idx)
                return
        evt.Skip()

    def _edit_annotation(self, idx: int) -> None:
        """Open property dialog to edit an existing annotation in-place."""
        ann = self._annotations[idx]
        if isinstance(ann, DrawLine):
            dlg = _ShapePropsDialog(self.GetTopLevelParent(), 'Line properties',
                                    color=ann.color, width=ann.width)
            if dlg.ShowModal() == wx.ID_OK:
                self.push_undo()
                ann.color = dlg.color
                ann.width = dlg.line_width
            dlg.Destroy()
        elif isinstance(ann, DrawRect):
            dlg = _ShapePropsDialog(self.GetTopLevelParent(), 'Rectangle properties', has_fill=True,
                                    color=ann.color, width=ann.width,
                                    fill=ann.fill, fill_color=ann.fill_color)
            if dlg.ShowModal() == wx.ID_OK:
                self.push_undo()
                ann.color = dlg.color
                ann.width = dlg.line_width
                ann.fill = dlg.fill
                ann.fill_color = dlg.fill_color
            dlg.Destroy()
        elif isinstance(ann, DrawCircle):
            dlg = _ShapePropsDialog(self.GetTopLevelParent(), 'Circle properties', has_fill=True,
                                    color=ann.color, width=ann.width,
                                    fill=ann.fill, fill_color=ann.fill_color)
            if dlg.ShowModal() == wx.ID_OK:
                self.push_undo()
                ann.color = dlg.color
                ann.width = dlg.line_width
                ann.fill = dlg.fill
                ann.fill_color = dlg.fill_color
            dlg.Destroy()
        elif isinstance(ann, DrawText):
            dlg = _TextPropsDialog(self.GetTopLevelParent(), text=ann.text, text_color=ann.color,
                                   color=ann.border_color, width=ann.width,
                                   fill=ann.fill, fill_color=ann.fill_color,
                                   font_size=ann.font_size, bold=ann.bold, italic=ann.italic, angle=ann.angle)
            if dlg.ShowModal() == wx.ID_OK and dlg.text.strip():
                self.push_undo()
                self._annotations[idx] = DrawText(ann.x, ann.y, dlg.text.strip(), **dlg.label_style())
            dlg.Destroy()
        elif isinstance(ann, DrawTextBox):
            dlg = _TextPropsDialog(self.GetTopLevelParent(), multiline=True,
                                      text=ann.text, color=ann.color, width=ann.width,
                                      fill=ann.fill, fill_color=ann.fill_color,
                                      font_size=ann.font_size, bold=ann.bold,
                                      italic=ann.italic, text_color=ann.text_color, angle=ann.angle)
            if dlg.ShowModal() == wx.ID_OK:
                self.push_undo()
                self._annotations[idx] = DrawTextBox(
                    ann.x1, ann.y1, ann.x2, ann.y2, text=dlg.text, **dlg.text_style())
            dlg.Destroy()
        self.Refresh()

    # Sunny-11's upper blocks (sections 0/1) have three straddleable gutters
    # instead of every other layout's one: each block's own internal gap,
    # plus the gap between the two blocks. (row, section) pairs here are
    # what a cross_gap=False / cross_gap=True pin lands on for that gutter.
    _SUNNY11_GUTTERS = (
        (('e', 0), ('f', 0)),   # left block's own internal gap
        (('j', 0), ('a', 1)),   # between the two upper blocks
        (('e', 1), ('f', 1)),   # right block's own internal gap
    )

    @staticmethod
    def _sunny11_chain_pos(row: str, section: int) -> float:
        """Position of (row, section) along the 20-row chain formed by
        treating the two upper blocks as one strip: 0-4/5-9 = block 0's
        top/bottom banks, 10-14/15-19 = block 1's."""
        if row in TOP_ROWS:
            return section * 10 + TOP_ROWS.index(row)
        return section * 10 + 5 + BOT_ROWS.index(row)

    def _sunny11_gutter_index(self, row: str, section: int) -> int:
        """Which of the three gutters (see _SUNNY11_GUTTERS) is nearest
        (row, section) along the chain."""
        pos = self._sunny11_chain_pos(row, section)
        boundaries = (4.5, 9.5, 14.5)
        return min(range(3), key=lambda i: abs(pos - boundaries[i]))

    def _sunny11_place_dip(self, anchor: TieHole, flipped, comp_def: ComponentDef,
                            lenient: bool = False) -> Dict[int, Hole]:
        """Cross-gap pin placement for a DIP anchored on sunny-11's upper
        blocks: straddle whichever of the three gutters is nearest the
        clicked hole, instead of always forcing row 'e' (which can only
        ever reach one of the two blocks' own internal gaps).

        The row->x / col->y axis swap in _init_sunny11 (portrait blocks) is a
        transpose of the normal board's col->x / row->y mapping, and a plain
        transpose is a mirror image, not a 90° rotation — reusing col_delta's
        sign unchanged here would reflect the pin order instead of rotating
        it, so col_delta is negated relative to comp_def.place()'s formula
        to restore proper rotation and correct pin-1 placement."""
        false_side, true_side = self._SUNNY11_GUTTERS[
            self._sunny11_gutter_index(anchor.row, anchor.section)]
        result: Dict[int, Hole] = {}
        for pin, offset in comp_def.pin_offsets.items():
            cross = (not offset.cross_gap) if flipped else offset.cross_gap
            row, section = true_side if cross else false_side
            col = anchor.col + (offset.col_delta if flipped else -offset.col_delta)
            try:
                result[pin] = TieHole(col, row, section)
            except AssertionError:
                if lenient:
                    continue
                raise
        return result

    def _resolve_pin_holes(self, comp_def: ComponentDef, anchor: Hole, flipped,
                            lenient: bool = False, ref: Optional[str] = None) -> Dict[int, Hole]:
        """comp_def.place()/place_lenient(), routed through sunny-11's
        multi-gutter DIP logic (_sunny11_place_dip) when applicable, or the
        prototype-board grid placement for GridHole anchors."""
        if isinstance(anchor, GridHole):
            if self.board.proto is None:
                raise KeyError('grid hole on a non-grid board')
            return grid_place(comp_def, anchor, int(flipped), self.board.proto,
                              span=self._dip_span(ref, comp_def), lenient=lenient)
        if (comp_def.is_dip and self.layout.board_layout == 'sunny-11'
                and anchor.section in (0, 1)):
            return self._sunny11_place_dip(anchor, flipped, comp_def, lenient=lenient)
        return comp_def.place_lenient(anchor, flipped=flipped) if lenient \
            else comp_def.place(anchor, flipped=flipped)

    def _pin_holes_valid(self, pin_holes) -> bool:
        """True only if every pin resolves to a renderable position. Neither
        TieHole nor place() reject a column past the end of the grid (only
        col < 1 raises), so an anchor near the edge can silently produce
        pins that fall off the board — hole_xy returns None for those, and
        without this check the component would render with some pins
        (and their legs) just missing instead of the placement being
        rejected. Most visible on sunny-11's narrow 28-column blocks, where
        dragging a DIP toward the end is easy to hit; harmless on wider
        boards where it rarely comes up, but not layout-specific."""
        return all(self.layout.hole_xy(h) is not None for h in pin_holes.values())

    def _reposition_dragged_component(self, p: PlacedComponent, comp_def: ComponentDef,
                                       px: int, py: int) -> None:
        """Snap a non-module placed component's pin_holes to board position
        (px, py) — shared by the live drag preview (_on_motion) and the
        drop commit (_on_left_up) so both move the component the same way."""
        new_anchor = self.layout.nearest_hole(px, py)
        if self.board.proto is not None and isinstance(new_anchor, GridHole) \
                and all(isinstance(h, GridHole) for h in p.pin_holes.values()):
            # Grid boards: rigid translation of every pin, so any orientation
            # (rotated DIPs, diagonal resistors, …) survives the move.
            ref_hole = p.pin_holes.get(1) or next(iter(p.pin_holes.values()))
            dc_, dr_ = new_anchor.col - ref_hole.col, new_anchor.row - ref_hole.row
            if dc_ or dr_:
                moved = {pin: GridHole(h.col + dc_, h.row + dr_)
                         for pin, h in p.pin_holes.items()
                         if h.col + dc_ >= 1 and h.row + dr_ >= 1}
                if len(moved) == len(p.pin_holes) and self._pin_holes_valid(moved):
                    p.pin_holes = moved
            return
        if comp_def.pin_count == 2 and not comp_def.is_dip:
            # Preserve orientation (diagonal or rail-connected) by keeping the
            # pixel offset between the two pins and snapping pin2 to the nearest
            # hole at that translated position.  Works for TieHole, RailHole, or
            # Terminal on either pin — no assumption about hole types.
            old_p1_xy = self.layout.hole_xy(p.pin_holes.get(1))
            old_p2_xy = self.layout.hole_xy(p.pin_holes.get(2))
            new_p1_xy = self.layout.hole_xy(new_anchor) if new_anchor else None
            if old_p1_xy and old_p2_xy and new_p1_xy:
                dx = old_p2_xy[0] - old_p1_xy[0]
                dy = old_p2_xy[1] - old_p1_xy[1]
                new_p2 = self.layout.nearest_hole(new_p1_xy[0] + dx,
                                                  new_p1_xy[1] + dy)
                if new_p2 is not None:
                    p.pin_holes = {1: new_anchor, 2: new_p2}
            elif isinstance(new_anchor, TieHole):
                try:
                    p.pin_holes = comp_def.place(new_anchor, flipped=p.flipped)
                except (AssertionError, IndexError, KeyError):
                    pass
        elif isinstance(new_anchor, TieHole):
            try:
                new_holes = self._resolve_pin_holes(comp_def, new_anchor, p.flipped, ref=p.ref)
            except (AssertionError, IndexError, KeyError):
                new_holes = None
            if new_holes is not None and self._pin_holes_valid(new_holes):
                p.pin_holes = new_holes

    def _move_voltage_label(self, px, py):
        name, dx, dy = self._dragging_voltage
        self.voltage_offsets[name] = (round(px + dx), round(py + dy))
        self.Refresh()

    def _on_left_up(self, evt: wx.MouseEvent) -> None:
        if self._dragging_voltage:
            self._move_voltage_label(*self._board_pos(*evt.GetPosition()))
            self._dragging_voltage = None
            return
        if self.mode == MODE_PROBE and self._probe_drag and self._placing_probe:
            if self.HasCapture():
                self.ReleaseMouse()
            px, py = self._board_pos(*evt.GetPosition())
            hole = self.layout.nearest_probe_hole(px, py)
            if hole is not None:
                # undo was already pushed by begin_probe_drag (which removed the probe)
                self.board.place_probe(self._placing_probe, hole)
                if self.on_probe_placed:
                    self.on_probe_placed(self._placing_probe)
            self._placing_probe = None
            self._probe_drag = False
            self._probe_hover = None
            self.set_mode(MODE_SELECT)
            self.Refresh()
            return
        if self._dragging_probe_label:
            self._dragging_probe_label = None
            self.Refresh()
            return
        if self._wire_end_drag_wire is not None:
            if self.HasCapture():
                self.ReleaseMouse()
            wire   = self._wire_end_drag_wire
            which  = self._wire_end_drag_which
            target = self._wire_end_drag_hole
            old_hole = getattr(wire, which)
            if target is not None and target != old_hole:
                setattr(wire, which, target)
                if self._wire_end_drag_pre_snap is not None:
                    self._undo_stack.append(self._wire_end_drag_pre_snap)
                    if len(self._undo_stack) > 50:
                        self._undo_stack.pop(0)
                    self._redo_stack.clear()
                    self._notify_history()
                self._notify_board_changed()
            self._wire_end_drag_wire = None
            self._wire_end_drag_which = None
            self._wire_end_drag_hole = None
            self._wire_end_drag_pre_snap = None
            self.Refresh()
            return
        if self._wire_bend_drag:
            if self.HasCapture():
                self.ReleaseMouse()
            self._wire_bend_drag = False
            self._wire_bend_candidate = None
            if self._wire_bend_pre_snap is not None:
                cur = self._board_snapshot()
                if self._wire_bend_pre_snap != cur:
                    self._undo_stack.append(self._wire_bend_pre_snap)
                    if len(self._undo_stack) > 50:
                        self._undo_stack.pop(0)
                    self._redo_stack.clear()
                    self._notify_history()
                    self._notify_board_changed()
                self._wire_bend_pre_snap = None
            self.Refresh()
            return
        # Clear bend candidate on any mouse-up (click without drag)
        if self._wire_bend_candidate and self.HasCapture():
            self.ReleaseMouse()
        self._wire_bend_candidate = None
        self._wire_bend_pre_snap = None
        if self._drag_ann_idx is not None:
            if self._drag_ann_pre_snap is not None:
                cur = self._board_snapshot()
                if self._drag_ann_pre_snap != cur:
                    self._undo_stack.append(self._drag_ann_pre_snap)
                    if len(self._undo_stack) > 50:
                        self._undo_stack.pop(0)
                    self._redo_stack.clear()
                    self._notify_history()
            self._drag_ann_idx = None
            self._drag_ann_orig = None
            self._drag_ann_pre_snap = None
            self._resize_handle_idx = None
            self.Refresh()
            return
        if self._pin_drag_ref is not None:
            if self.HasCapture():
                self.ReleaseMouse()
            self._commit_pin_drag()
            self._pin_drag_ref  = None
            self._pin_drag_num  = None
            self._pin_drag_hole = None
            self.Refresh()
            return
        if self.HasCapture():
            self.ReleaseMouse()
        if self._drag_comp:
            px, py = self._board_pos(*evt.GetPosition())
            px -= self._drag_offset[0]
            py -= self._drag_offset[1]
            p = self.board.get_placement(self._drag_comp)
            comp_def = ALL_DEFS.get(p.type_id) if p else None
            if comp_def and comp_def.is_module:
                mx, my = int(px), int(py)
                self.board.set_module_position(self._drag_comp, mx, my)
                self._sync_module_pins(self._drag_comp)
            elif p and comp_def:
                self._reposition_dragged_component(p, comp_def, px, py)
            # Push undo only if the drag actually moved the component
            if self._drag_pre_snap is not None:
                if self._drag_pre_snap != self._board_snapshot():
                    self._undo_stack.append(self._drag_pre_snap)
                    if len(self._undo_stack) > 50:
                        self._undo_stack.pop(0)
                    self._redo_stack.clear()
                    self._notify_history()
                    self._notify_board_changed()
                self._drag_pre_snap = None
            self._drag_comp = None
            self.Refresh()

    def _on_mousewheel(self, evt: wx.MouseEvent) -> None:
        self._user_interacted = True
        rotation = evt.GetWheelRotation()
        # KiCad-style controls:
        #   Scroll alone      → zoom (cursor-centred)
        #   Shift + scroll    → vertical pan
        #   Ctrl  + scroll    → horizontal pan
        PAN_STEP = 60   # pixels per wheel notch
        if evt.ShiftDown():
            step = PAN_STEP if rotation > 0 else -PAN_STEP
            dx, dy = self._unrotate_vector(0, step)
            self._pan_x += dx
            self._pan_y += dy
        elif evt.ControlDown():
            step = PAN_STEP if rotation > 0 else -PAN_STEP
            dx, dy = self._unrotate_vector(step, 0)
            self._pan_x += dx
            self._pan_y += dy
        else:
            cx, cy = self._unrotate_point(*evt.GetPosition())
            factor = 1.12 if rotation > 0 else (1.0 / 1.12)
            new_zoom = max(0.15, min(5.0, self._zoom * factor))
            scale = new_zoom / self._zoom
            self._pan_x = cx - (cx - self._pan_x) * scale
            self._pan_y = cy - (cy - self._pan_y) * scale
            self._zoom = new_zoom
        self.Refresh()

    def _on_middle_down(self, evt: wx.MouseEvent) -> None:
        self._user_interacted = True
        self._mid_drag = True
        pos = evt.GetPosition()
        self._mid_drag_start = (pos.x, pos.y)
        self._pan_at_drag_start = (self._pan_x, self._pan_y)
        if not self.HasCapture():
            self.CaptureMouse()
        self.SetCursor(wx.Cursor(wx.CURSOR_SIZING))

    def _on_middle_up(self, evt: wx.MouseEvent) -> None:
        if self._mid_drag:
            self._mid_drag = False
            if self.HasCapture():
                self.ReleaseMouse()
            self.SetCursor(wx.Cursor(wx.CURSOR_ARROW))

    def _on_motion(self, evt: wx.MouseEvent) -> None:
        self._pointer_over_canvas = True   # EVT_MOTION only fires while genuinely over the canvas
        if self._mid_drag:
            pos = evt.GetPosition()
            dx = pos.x - self._mid_drag_start[0]
            dy = pos.y - self._mid_drag_start[1]
            dx, dy = self._unrotate_vector(dx, dy)
            self._pan_x = self._pan_at_drag_start[0] + dx
            self._pan_y = self._pan_at_drag_start[1] + dy
            self.Refresh()
            return
        px, py = self._board_pos(*evt.GetPosition())

        if self._dragging_voltage:
            if evt.LeftIsDown():
                self._move_voltage_label(px, py)
            else:
                self._dragging_voltage = None
            return

        if self._dragging_probe_label:
            if not evt.LeftIsDown():
                # Button released without firing LEFT_UP (e.g. focus change)
                self._dragging_probe_label = None
                self.Refresh()
                return
            mx0, my0 = self._drag_label_start_mouse
            ox, oy   = self._drag_label_start_offset
            self.board.set_probe_label_offset(
                self._dragging_probe_label,
                int(round(ox + (px - mx0))),
                int(round(oy + (py - my0))))
            self.Refresh()
            return

        if self._drag_ann_idx is not None:
            if not evt.LeftIsDown():
                self._drag_ann_idx = None
                self._drag_ann_orig = None
                self._drag_ann_pre_snap = None
                self._resize_handle_idx = None
                self.Refresh()
                return
            orig = self._drag_ann_orig
            ann = self._annotations[self._drag_ann_idx]
            if self._resize_handle_idx is not None:
                self._apply_resize(ann, self._resize_handle_idx, px, py)
            else:
                sx, sy = self._drag_ann_start_mouse
                dx, dy = px - sx, py - sy
                if isinstance(ann, DrawLine):
                    ann.x1 = orig.x1 + dx; ann.y1 = orig.y1 + dy
                    ann.x2 = orig.x2 + dx; ann.y2 = orig.y2 + dy
                elif isinstance(ann, DrawRect):
                    ann.x1 = orig.x1 + dx; ann.y1 = orig.y1 + dy
                    ann.x2 = orig.x2 + dx; ann.y2 = orig.y2 + dy
                elif isinstance(ann, DrawCircle):
                    ann.cx = orig.cx + dx; ann.cy = orig.cy + dy
                elif isinstance(ann, DrawText):
                    ann.x = orig.x + dx; ann.y = orig.y + dy
            self.Refresh()
            return

        # Live-move a dragged component
        if self._drag_comp:
            p = self.board.get_placement(self._drag_comp)
            comp_def = ALL_DEFS.get(p.type_id) if p else None
            if comp_def and comp_def.is_module:
                mx = int(px - self._drag_offset[0])
                my = int(py - self._drag_offset[1])
                self.board.set_module_position(self._drag_comp, mx, my)
                self._sync_module_pins(self._drag_comp)
            elif comp_def:
                # Live snap while dragging — was previously only done for
                # TO-92-style (>=3 pin, non-DIP) parts, leaving DIP ICs and
                # 2-pin parts (R/C/L/D/LED) frozen in place with no visual
                # feedback until mouse-up. Reuse the same repositioning logic
                # that _on_left_up uses to commit the final drop, for all
                # non-module component types.
                tpx = px - self._drag_offset[0]
                tpy = py - self._drag_offset[1]
                self._reposition_dragged_component(p, comp_def, tpx, tpy)
            self.Refresh()
            return

        # Wire endpoint drag: snap the dragged end to the nearest hole
        if self._wire_end_drag_wire is not None:
            hole = self.layout.nearest_hole(px, py)
            if hole is not None:
                self._wire_end_drag_hole = hole
            self.Refresh()
            return

        # Wire bend drag: upgrade candidate to active drag once mouse moves enough
        if self._wire_bend_candidate and not self._wire_bend_drag:
            dx = px - self._wire_bend_start_mouse[0]
            dy = py - self._wire_bend_start_mouse[1]
            if dx * dx + dy * dy > 16:
                self._wire_bend_drag = True
        if self._wire_bend_drag and self._selected_wire is not None:
            self._selected_wire.mid_point = (int(self.layout.board_x(px)), int(py))
            self.Refresh()
            return

        # Pin lead drag: update snap target
        if self._pin_drag_ref is not None:
            placed = self.board.get_placement(self._pin_drag_ref)
            comp_def = ALL_DEFS.get(placed.type_id) if placed else None
            if comp_def:
                hole = self.layout.nearest_hole(px, py)
                if hole is not None:
                    self._pin_drag_hole = hole   # any hole type
            self.Refresh()
            return

        self._update_ghost_follow(px, py)
        if self.mode == MODE_CUT:
            self._cut_hover = self._cut_target(px, py)
        if self.mode == MODE_PROBE:
            self._probe_hover = self.layout.nearest_probe_hole(px, py)
        if self.mode == MODE_NET_PROBE:
            hole = self.layout.nearest_hole(px, py)
            if hole is not None:
                uf = self.board.build_connectivity()
                root = uf.find(hole)
                self._net_hl_holes = {h for h in uf._parent if uf.find(h) == root}
                self._net_hl_name  = self._hl_net_name_from_holes(uf)
            else:
                self._net_hl_holes = set()
                self._net_hl_name  = ''
        if self.mode in _DRAW_MODES and self._draw_start is not None:
            self._draw_preview = (px, py)
        if self.mode == MODE_DELETE:
            self._hover_ref = self._comp_at(px, py)
            self._hover_wire = self._wire_at(px, py) if not self._hover_ref else None
            self._hover_probe_name = None
            if not self._hover_ref and not self._hover_wire:
                self._hover_probe_name = self._probe_label_at(px, py)
            self._hover_ann_idx = self._ann_at(px, py) if not self._hover_ref and not self._hover_wire and not self._hover_probe_name else None
        else:
            self._hover_ref = None
            self._hover_wire = None
            self._hover_probe_name = None
            self._hover_ann_idx = None
        self.Refresh()

    def _on_right_down(self, evt: wx.MouseEvent) -> None:
        px, py = self._board_pos(*evt.GetPosition())
        annotation = self._ann_at(px, py)
        if self.mode == MODE_SELECT and annotation is not None and self._rotate_text_annotation(annotation):
            return
        # Right-click on a binding post terminal → net assignment menu
        if self.on_terminal_right_click and self.show_binding_posts:
            for t_name, (tx, ty) in self.layout._term_pos.items():
                if (px - tx) ** 2 + (py - ty) ** 2 <= TERM_R ** 2:
                    self.on_terminal_right_click(t_name, evt.GetPosition())
                    return
        # Right-click on a placed DIP or 3-pin component → flip it
        ref = self._comp_at(px, py)
        if ref:
            placed = self.board.get_placement(ref)
            comp_def = ALL_DEFS.get(placed.type_id) if placed else None
            if comp_def and (comp_def.is_dip or comp_def.is_module or comp_def.pin_count >= 3):
                self._flip_component(ref)
                return
        # Otherwise cancel the current operation
        self._wire_start = None
        self._ghost = None
        self._place_pin1 = None
        self._drag_comp = None
        self._pin_drag_ref  = None
        self._pin_drag_num  = None
        self._pin_drag_hole = None
        if self.HasCapture():
            self.ReleaseMouse()
        self.Refresh()

    def _rotate_text_annotation(self, index):
        ann = self._annotations[index]
        if not isinstance(ann, (DrawText, DrawTextBox)):
            return False
        self.push_undo()
        ann.angle = (ann.angle + 90) % 360
        self._selected_ann_idx = index
        self._notify_board_changed()
        self.Refresh()
        return True

    def _flip_component(self, ref: str) -> None:
        """Flip/rotate a placed component (modules: mirror left/right; DIP: rotate
        180°; single-bank 3+ pin parts — TO-92, sliders, POT: rotate 90° CW)."""
        placed = self.board.get_placement(ref)
        if not placed:
            return
        comp_def = ALL_DEFS.get(placed.type_id)
        if not comp_def:
            return
        self.push_undo()

        if comp_def.is_module:
            placed.flipped = (placed.flipped + 1) % 4
            self._sync_module_pins(ref)
            self._notify_board_changed()
            self.Refresh()
            return

        if self.board.proto is not None and placed.pin_holes and \
                all(isinstance(h, GridHole) for h in placed.pin_holes.values()):
            self._rotate_on_grid(placed, comp_def)
            self.Refresh()
            return

        pin1 = placed.pin_holes.get(1)
        if not isinstance(pin1, TieHole):
            return

        if not comp_def.is_dip and comp_def.pin_count >= 3:
            # 90° CW steps, pivoting on pin 1 (which always resolves to the
            # anchor hole itself, at any rotation). If a step lands a pin
            # outside its row bank, skip it and keep cycling — never gets
            # stuck on a rotation that isn't valid at the current spot.
            for step in range(1, 4):
                new_flipped = (placed.flipped + step) % 4
                try:
                    new_holes = comp_def.place(pin1, flipped=new_flipped)
                except (AssertionError, IndexError, KeyError):
                    continue
                if not self._pin_holes_valid(new_holes):
                    continue
                placed.pin_holes = new_holes
                placed.flipped = new_flipped
                self._notify_board_changed()
                break
            self.Refresh()
            return

        new_flipped = not placed.flipped
        if comp_def.is_dip:
            n = comp_def.footprint_cols() - 1
            is_sunny11_upper = (self.layout.board_layout == 'sunny-11'
                                 and pin1.section in (0, 1))
            if is_sunny11_upper:
                # _sunny11_place_dip negates col_delta's sign relative to
                # comp_def.place() (see its docstring), so the anchor offset
                # that keeps the footprint in place across a flip is also
                # negated here — otherwise the IC jumps to a different span
                # of columns instead of flipping in place.
                new_col = pin1.col + (-n if new_flipped else n)
                # Keep straddling the same gutter pin1 is already on, rather
                # than assuming row 'e' of the same section (only true for
                # the two blocks' own internal gutters, not the middle one).
                false_row, false_section = self._SUNNY11_GUTTERS[
                    self._sunny11_gutter_index(pin1.row, pin1.section)][0]
                new_anchor = TieHole(new_col, false_row, false_section)
            else:
                new_col = pin1.col + (n if new_flipped else -n)
                new_anchor = TieHole(new_col, 'e', pin1.section)
        elif comp_def.pin_count == 2:
            # For 2-pin axial: use pin2 as new anchor and toggle flipped.
            # place(pin2, flipped=True)  → pin1 at pin2.col, pin2 at pin2.col-span
            # place(pin2, flipped=False) → restores original orientation
            pin2 = placed.pin_holes.get(2)
            if not isinstance(pin2, TieHole):
                return
            new_anchor = pin2
            # new_flipped already set to `not placed.flipped` above
        else:
            return
        try:
            new_holes = self._resolve_pin_holes(comp_def, new_anchor, new_flipped)
            if self._pin_holes_valid(new_holes):
                placed.pin_holes = new_holes
                placed.flipped = new_flipped
                self._notify_board_changed()
        except (AssertionError, IndexError, KeyError):
            pass
        self.Refresh()

    def _rotate_on_grid(self, placed: PlacedComponent, comp_def: ComponentDef) -> None:
        """Rotate a placed part 90° CW on a perfboard / stripboard grid,
        pivoting on its anchor pin (2-pin parts: on pin 1). Skips rotations
        that would push a pin off the board."""
        spec = self.board.proto
        if comp_def.pin_count == 2 and not comp_def.is_dip:
            p1, p2 = placed.pin_holes.get(1), placed.pin_holes.get(2)
            if not (isinstance(p1, GridHole) and isinstance(p2, GridHole)):
                return
            dx, dy = p2.col - p1.col, p2.row - p1.row
            for _ in range(3):
                dx, dy = rotate_offset(dx, dy, 1)
                cand = GridHole(p1.col + dx, p1.row + dy) \
                    if p1.col + dx >= 1 and p1.row + dy >= 1 else None
                if cand is not None and spec.contains(cand):
                    placed.pin_holes = {1: p1, 2: cand}
                    self._notify_board_changed()
                    return
            return
        anchor = self._grid_anchor(placed, comp_def)
        if anchor is None:
            return
        for step in range(1, 4):
            turns = (int(placed.flipped) + step) % 4
            try:
                new_holes = grid_place(comp_def, anchor, turns, spec,
                                       span=self._dip_span(placed.ref, comp_def))
            except IndexError:
                continue
            placed.pin_holes = new_holes
            placed.flipped = turns
            self._notify_board_changed()
            return

    # ------------------------------------------------------------------
    # Hit testing helpers
    # ------------------------------------------------------------------

    def _comp_at(self, px: float, py: float) -> Optional[str]:
        """Return ref of the component whose body contains pixel (px, py)."""
        if self.layout.solder_side:
            return None
        for ref, p in self.board.placements.items():
            comp_def = ALL_DEFS.get(p.type_id)
            if comp_def and comp_def.is_to220:
                rect = self._to220_rect(self._to220_points(p.pin_holes, p.flipped))
                # Board coordinates can be fractional after zoom and pan.
                if rect and rect.Contains(math.floor(px), math.floor(py)):
                    return ref
                continue
            holes_xy = [self.layout.hole_xy(h) for h in p.pin_holes.values()]
            holes_xy = [xy for xy in holes_xy if xy is not None]
            if not holes_xy:
                continue
            xs = [xy[0] for xy in holes_xy]
            ys = [xy[1] for xy in holes_xy]
            if comp_def and comp_def.is_module:
                if comp_def.type_id == 'Raspberry_Pi_4':
                    # Massive padding needed for the full-size RPi board
                    pad_x, pad_y = 90, 120
                else:
                    # Pico, Nano, and Uno have pins close to their board edges
                    pad_x, pad_y = 10, 10
            elif comp_def and comp_def.pin_count >= 3 and not comp_def.is_dip:
                # TO-92 dome extends r_body=12px beyond the pin row
                pad_x, pad_y = 6, 14
            else:
                pad_x, pad_y = 6, 10
            if (min(xs) - pad_x <= px <= max(xs) + pad_x and
                    min(ys) - pad_y <= py <= max(ys) + pad_y):
                return ref
        return None

    def _pin_at(self, px: int, py: int) -> Optional[Tuple[str, int]]:
        """Return (ref, pin_num) if (px,py) is within click radius of a draggable pin lead.

        Only considers 2-pin and 3-pin non-DIP, non-module components.
        """
        if self.layout.solder_side:
            return None
        _HIT_R = HOLE_R + 8   # ~11 px
        best_d = _HIT_R
        best: Optional[Tuple[str, int]] = None
        for ref, placed in self.board.placements.items():
            comp_def = ALL_DEFS.get(placed.type_id)
            if comp_def is None or comp_def.is_module or comp_def.is_dip:
                continue
            if comp_def.pin_count != 2:
                continue
            for pin_num, hole in placed.pin_holes.items():
                xy = self.layout.hole_xy(hole)
                if xy is None:
                    continue
                d = math.hypot(px - xy[0], py - xy[1])
                if d < best_d:
                    best_d = d
                    best = (ref, pin_num)
        return best

    def _wire_at(self, px: int, py: int) -> Optional[Wire]:
        """Return the wire closest to pixel (px, py), within click tolerance."""
        TOLERANCE = 6
        best_wire = None
        best_d = float('inf')
        for w in self._visible_wires():
            xy1 = self.layout.hole_xy(w.h1)
            xy2 = self.layout.hole_xy(w.h2)
            if xy1 is None or xy2 is None:
                continue
            if w.mid_point:
                mid = (self.layout.board_x(w.mid_point[0]), w.mid_point[1])
                d = min(_point_to_segment_dist(px, py, xy1[0], xy1[1], mid[0], mid[1]),
                        _point_to_segment_dist(px, py, mid[0], mid[1], xy2[0], xy2[1]))
            else:
                d = _point_to_segment_dist(px, py, xy1[0], xy1[1], xy2[0], xy2[1])
            if d < TOLERANCE and d < best_d:
                best_d = d
                best_wire = w
        return best_wire

    def _wire_end_at(self, px: int, py: int):
        """Return (wire, 'h1'|'h2') if (px,py) is near a wire endpoint, else None."""
        HIT_R = HOLE_R + 8
        best_d = HIT_R
        best = None
        for w in self._visible_wires():
            for attr in ('h1', 'h2'):
                xy = self.layout.hole_xy(getattr(w, attr))
                if xy is None:
                    continue
                d = math.hypot(px - xy[0], py - xy[1])
                if d < best_d:
                    best_d = d
                    best = (w, attr)
        return best

    def _probe_label_at(self, px: int, py: int) -> Optional[str]:
        """Return the name of the placed probe whose icon contains (px, py)."""
        body_w, body_h, tip_h = 28, 12, 5
        for name in PROBE_NAMES:
            hole = self.board.get_probe_hole(name)
            if hole is None:
                continue
            xy = self.layout.hole_xy(hole)
            if xy is None:
                continue
            hx, hy = int(xy[0]), int(xy[1])
            fcx, fcy = self._probe_flag_pos(name, hx, hy)
            body_left = fcx - body_w // 2
            if (body_left <= px <= body_left + body_w and
                    fcy <= py <= fcy + body_h + tip_h):
                return name
        return None

    def _ann_at(self, px: float, py: float, tol: float = 8.0) -> Optional[int]:
        """Return the index of the annotation closest to (px, py), or None."""
        if self.layout.solder_side:
            return None
        for i, ann in enumerate(self._annotations):
            if isinstance(ann, DrawLine):
                if _point_to_segment_dist(px, py, ann.x1, ann.y1, ann.x2, ann.y2) < tol:
                    return i
            elif isinstance(ann, DrawRect):
                x1, y1 = min(ann.x1, ann.x2), min(ann.y1, ann.y2)
                x2, y2 = max(ann.x1, ann.x2), max(ann.y1, ann.y2)
                if ann.fill and x1 <= px <= x2 and y1 <= py <= y2:
                    return i
                edges = [(x1, y1, x2, y1), (x2, y1, x2, y2),
                         (x2, y2, x1, y2), (x1, y2, x1, y1)]
                if any(_point_to_segment_dist(px, py, *e) < tol for e in edges):
                    return i
            elif isinstance(ann, DrawCircle):
                dist = ((px - ann.cx) ** 2 + (py - ann.cy) ** 2) ** 0.5
                if ann.fill and dist <= ann.r + tol:
                    return i
                if abs(dist - ann.r) < tol:
                    return i
            elif isinstance(ann, DrawText):
                dc = wx.ClientDC(self)
                dc.SetFont(wx.Font(ann.font_size, wx.FONTFAMILY_DEFAULT,
                                   wx.FONTSTYLE_ITALIC if ann.italic else wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_BOLD if ann.bold else wx.FONTWEIGHT_NORMAL))
                tw, th = dc.GetTextExtent(ann.text)
                lx, ly = rotate_point(px-ann.x, py-ann.y, -ann.angle)
                margin = tol + ann.padding + ann.width / 2
                if -margin <= lx <= tw+margin and -margin <= ly <= th+margin:
                    return i
            elif isinstance(ann, DrawTextBox):
                x1, y1 = min(ann.x1, ann.x2), min(ann.y1, ann.y2)
                x2, y2 = max(ann.x1, ann.x2), max(ann.y1, ann.y2)
                if x1 <= px <= x2 and y1 <= py <= y2:
                    return i
        return None

    def _try_delete(self, px: int, py: int) -> None:
        ref = self._comp_at(px, py)
        if ref:
            self.push_undo()
            self.layout.clear_module_ref(ref)
            self.board.remove(ref)
            if self._selected_ref == ref:
                self._selected_ref = None
            if self.on_placed:
                self.on_placed(ref)
            self.Refresh()
            return
        # Check for probe markers
        name = self._probe_label_at(px, py)
        if name:
            self.push_undo()
            self.board.remove_probe(name)
            if self.on_probe_placed:
                self.on_probe_placed(name)
            self.Refresh()
            return
        w = self._wire_at(px, py)
        if w:
            self.push_undo()
            self.board.remove_wire(w)
            self.Refresh()
            return
        idx = self._ann_at(px, py)
        if idx is not None:
            self.push_undo()
            self._annotations.pop(idx)
            self._hover_ann_idx = None
            self._selected_ann_idx = None
            self.Refresh()

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------

    def render_to_bitmap(self) -> 'wx.Bitmap':
        """Render the full board to an off-screen bitmap (for PNG export)."""
        w = self.layout.total_width()
        h = self.layout.total_height
        bmp = wx.Bitmap(w, h)
        mdc = wx.MemoryDC(bmp)
        mdc.SetBackground(wx.Brush(wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE)))
        mdc.Clear()
        self._draw_board(mdc)
        mdc.SelectObject(wx.NullBitmap)
        return bmp

    def render_to_svg(self, path: str) -> None:
        """Render the full board to an SVG file."""
        w = self.layout.total_width()
        h = self.layout.total_height
        svg_dc = wx.SVGFileDC(path, w, h)
        self._draw_board(svg_dc)
        del svg_dc   # flushes and closes the file

    def _on_paint(self, _evt) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        self._paint_view(dc)
        if self.layout.proto is not None:
            self._draw_board_side(dc)

    def _draw_board_side(self, dc: wx.DC) -> None:
        """Keep the side label upright in the viewer, outside the exported artwork."""
        back = self.layout.solder_side
        label = 'Solder side (mirrored)' if back else 'Component side'
        dc.SetFont(wx.Font(9, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
        tw, th = dc.GetTextExtent(label)
        margin, pad = self.FromDIP(10), self.FromDIP(5)
        width, height = tw + 4 * pad, th + 2 * pad
        cw, ch = dc.GetSize()
        x, y = max(0, cw - width - margin), max(0, ch - height - margin)
        dc.SetBrush(wx.Brush('#754019' if back else '#15505b'))
        dc.SetPen(wx.Pen('#f0b77d' if back else '#80c6c8', 1))
        dc.DrawRoundedRectangle(x, y, width, height, pad)
        dc.SetBackgroundMode(wx.TRANSPARENT)
        dc.SetTextForeground('#ffffff')
        dc.DrawText(label, x + 2 * pad, y + pad)

    def _paint_view(self, dc: wx.DC) -> None:
        dc.SetBackground(wx.Brush(wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE)))
        dc.Clear()
        if not self._pan_initialized:
            self._fit_view()
            self._pan_initialized = True

        if not self._view_rotation:
            dc.SetUserScale(self._zoom, self._zoom)
            dc.SetDeviceOrigin(int(self._pan_x), int(self._pan_y))
            self._draw_board(dc, cache_ok=True)
            return

        # Rotated view: draw normally into an off-screen bitmap sized to the
        # unrotated ("logical") canvas, then rotate the whole bitmap onto the
        # screen. This keeps every drawing routine in canvas.py untouched —
        # they only ever see the unrotated logical space.
        lw, lh = self._logical_client_size()
        if lw <= 0 or lh <= 0:
            return
        # Plain, non-alpha bitmap: most drawing here goes through plain wx.DC
        # calls (holes, rails, wires, terminals), which on MSW don't reliably
        # write a meaningful alpha byte. An earlier attempt to fix a Windows
        # rendering bug made this bitmap alpha-aware (depth=32 + UseAlpha())
        # on the theory that wx.GraphicsContext-drawn component bodies needed
        # it — instead it made everything drawn via plain DC calls composite
        # as transparent against the alpha-aware GC-drawn bodies, i.e. the
        # opposite failure (everything but components disappearing). Keep
        # this bitmap fully opaque.
        bmp = wx.Bitmap(lw, lh)
        mdc = wx.MemoryDC(bmp)
        mdc.SetBackground(wx.Brush(wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE)))
        mdc.Clear()
        mdc.SetUserScale(self._zoom, self._zoom)
        mdc.SetDeviceOrigin(int(self._pan_x), int(self._pan_y))
        try:
            self._draw_board(mdc, include_net_labels=False, cache_ok=True)
        except Exception:
            # Don't let a failed rotated-frame render silently blank the
            # canvas — log it (visible in the standalone console / KiCad's
            # scripting console) and fall back to an unrotated draw so the
            # board is still usable while this gets diagnosed.
            import traceback
            traceback.print_exc()
            mdc.SelectObject(wx.NullBitmap)
            dc.SetUserScale(self._zoom, self._zoom)
            dc.SetDeviceOrigin(int(self._pan_x), int(self._pan_y))
            self._draw_board(dc)
            return
        mdc.SelectObject(wx.NullBitmap)

        # Rotate the rendered bitmap onto the screen DC via an affine
        # transform rather than wx.Image.Rotate90() (a CPU-side per-pixel
        # copy). Diagnostics confirmed the off-screen bitmap's pixel data is
        # correct at draw time — brush/pen colors read back exactly as set —
        # so a bug surviving into the visible result has to be in this
        # rotate/blit step. Rotate90() implementations have a history of
        # edge/stride bugs on some Windows/wx builds, and the binding posts
        # sit close to the edge of the logical canvas — exactly where such a
        # bug would show up while leaving the much larger central board
        # content untouched, matching what was reported. GraphicsContext's
        # Translate+Rotate+DrawBitmap draws the whole bitmap as one
        # hardware/GDI+-accelerated affine blit instead, with no per-pixel
        # CPU copy to have an edge case in.
        turns = (self._view_rotation // 90) % 4
        gc = _make_gc(dc)
        if gc is not None:
            angle, tx, ty = {
                0: (0.0, 0, 0),
                1: (math.pi / 2, lh - 1, 0),
                2: (math.pi, lw - 1, lh - 1),
                3: (3 * math.pi / 2, 0, lw - 1),
            }[turns]
            gc.PushState()
            gc.Translate(tx, ty)
            gc.Rotate(angle)
            gc.DrawBitmap(bmp, 0, 0, lw, lh)
            gc.PopState()
        else:
            # Fallback for DCs that don't support GraphicsContext.
            image = bmp.ConvertToImage()
            for _ in range(turns):
                image = image.Rotate90(clockwise=True)
            dc.DrawBitmap(wx.Bitmap(image), 0, 0)

        # Legend stays screen-fixed (not baked into the rotated bitmap) so it
        # keeps a constant on-screen position/orientation regardless of view rotation.
        self._draw_net_labels(dc)
        self._draw_ratsnest_notice(dc)

    def _draw_board(self, dc: wx.DC, include_net_labels: bool = True,
                    cache_ok: bool = False) -> None:
        lay = self.layout

        if lay.proto is not None and cache_ok and self._can_cache_static():
            # background + baseboard + bare board come from a cached bitmap
            self._blit_proto_static(dc)
            self._draw_proto_dynamic(dc)
        elif lay.proto is not None:
            if self.show_baseboard:
                self._draw_baseboard(dc)
            self._draw_board_proto(dc)
        elif self.show_baseboard:
            self._draw_baseboard(dc)

        if lay.proto is not None:
            pass   # drawn above
        elif lay.board_layout == 'sunny-11':
            self._draw_board_sunny11(dc)
        else:
            # Per-section board bodies, rails, holes
            for section in range(lay.sections):
                self._draw_section_body(dc, section)
                if lay.has_rails:
                    self._draw_rails(dc, section)
                self._draw_center_gap(dc, section)
                self._draw_holes(dc, section)

            if lay.board_layout in ('triple', 'double_rails'):
                self._draw_vert_rails(dc)

        if lay.solder_side:
            self._draw_solder_side_wires(dc, self._visible_wires())
            self._draw_solder_footprints(dc)
        else:
            self._draw_components(dc)
            if self._pin_drag_ref is not None:
                self._draw_pin_drag_preview(dc)
            self._draw_jumpers(dc)
        if lay.proto is not None:
            self._draw_cut_overlay(dc)
        if self._wire_end_drag_wire is not None:
            self._draw_wire_end_drag_preview(dc)

        if self.show_binding_posts:
            self._draw_terminals(dc)
        self._draw_probes(dc)
        self._draw_scope_probes(dc)

        if self._ghost:
            if self.show_ratsnest:
                self._draw_ratsnest(dc)
            self._draw_ghost(dc)

        if self._wire_start:
            if self.show_ratsnest:
                self._draw_wire_ratsnest(dc)
            self._draw_wire_start_indicator(dc)

        if not lay.solder_side:
            self._draw_annotations(dc)
        if lay.board_layout != 'sunny-11' and lay.proto is None:
            self._draw_column_labels(dc)
        self._draw_validation_icons(dc)
        self._draw_sim_overlay(dc)

        # Legend is drawn in screen coordinates (reset transform first)
        dc.SetUserScale(1.0, 1.0)
        dc.SetDeviceOrigin(0, 0)
        if include_net_labels:
            self._draw_net_labels(dc)
            self._draw_ratsnest_notice(dc)

    def _draw_baseboard(self, dc: wx.DC) -> None:
        lay = self.layout

        # The layout already reserves MARGIN on every side and allocates extra
        # space for top/bottom binding posts, so the full canvas extent is the
        # correct baseboard boundary.
        base_rect = wx.Rect(0, 0, lay.total_width(), lay.total_height)

        color = self.baseboard_color
        try:
            c = wx.Colour(color)
            if not c.IsOk():
                c = wx.Colour('#1a3a6a')
        except Exception:
            c = wx.Colour('#1a3a6a')
        border_c = wx.Colour(
            min(255, c.Red()   + 30),
            min(255, c.Green() + 30),
            min(255, c.Blue()  + 30),
        )
        ring_c = wx.Colour(
            min(255, c.Red()   + 60),
            min(255, c.Green() + 60),
            min(255, c.Blue()  + 60),
        )
        shadow_c = wx.Colour(
            max(0, c.Red()   - 45),
            max(0, c.Green() - 45),
            max(0, c.Blue()  - 45),
        )
        w, h = base_rect.width, base_rect.height

        # Main flat body
        dc.SetBrush(wx.Brush(c))
        dc.SetPen(wx.Pen(border_c, 2))
        dc.DrawRoundedRectangle(base_rect, 12)

        # Drop-shadow strips on bottom and right inner edges (same idea as terminal shadow)
        SH, inset = 4, 10
        dc.SetBrush(wx.Brush(shadow_c))
        dc.SetPen(wx.Pen(shadow_c, 0))
        dc.DrawRoundedRectangle(inset, h - inset - SH, w - 2 * inset, SH, 2)   # bottom
        dc.DrawRoundedRectangle(w - inset - SH, inset, SH, h - 2 * inset, 2)   # right

        # Inner highlight ring on all edges (the line the user confirmed they like)
        dc.SetBrush(wx.Brush(c))
        dc.SetPen(wx.Pen(ring_c, 2))
        dc.DrawRoundedRectangle(4, 4, w - 8, h - 8, 10)

        if self.show_branding and lay.branding_rect is not None:
            self._draw_branding(dc, lay.branding_rect)

    def _draw_branding(self, dc: wx.DC, rect: wx.Rect) -> None:
        """Draw the branding image inside rect.
        For left/right posts the rect is a vertical strip; the image is rotated 90° CCW.

        Images are rasterised at physical-pixel dimensions (logical × DC zoom) so the
        DC's zoom transform never upscales a low-res bitmap, preventing pixelation.

        Intentionally uses dc.DrawBitmap (not a GraphicsContext).  On GTK/Linux,
        creating and destroying a GC mid-paint corrupts the Cairo DC state and causes
        all subsequent direct-DC drawing (the section body, rails, holes, …) to become
        invisible — manifesting as the baseboard hiding the entire breadboard.
        Instead the bitmap is drawn in screen coordinates by temporarily resetting the
        DC transform, then restoring it.
        """
        img_path = self.branding_image or (
            _DEFAULT_BRAND_IMAGE if os.path.isfile(_DEFAULT_BRAND_IMAGE) else '')
        if not img_path:
            return

        # Use known canvas state rather than querying the DC: on GTK,
        # dc.GetDeviceOrigin() unreliably returns (0,0) even after
        # SetDeviceOrigin(pan_x, pan_y), so restoring that value would shift
        # all subsequent drawing to the wrong position.
        zoom = self._zoom
        ox, oy = int(self._pan_x), int(self._pan_y)

        def _blit(bmp: wx.Bitmap, log_w: int, log_h: int) -> None:
            """Blit bmp (rasterised at log_w*zoom × log_h*zoom screen px) centred in
            rect.  Converts the logical centre position to screen coords, resets the
            DC transform, draws 1:1, then restores the transform."""
            sx = int((rect.x + (rect.width  - log_w) // 2) * zoom + ox)
            sy = int((rect.y + (rect.height - log_h) // 2) * zoom + oy)
            dc.SetUserScale(1.0, 1.0)
            dc.SetDeviceOrigin(0, 0)
            try:
                dc.DrawBitmap(bmp, sx, sy, True)
            finally:
                dc.SetUserScale(zoom, zoom)
                dc.SetDeviceOrigin(ox, oy)

        try:
            if img_path.lower().endswith('.svg') and hasattr(wx, 'BitmapBundle'):
                iw, ih = _parse_svg_size(img_path)
                if self.layout.branding_rotated:
                    # SVG is landscape; rasterise pre-rotation then rotate so it fills
                    # the portrait rect.
                    scale = min(rect.height / iw, rect.width / ih) if iw and ih else 1.0
                    nw = max(1, int(iw * scale))
                    nh = max(1, int(ih * scale))
                    rnw, rnh = max(1, int(nw * zoom)), max(1, int(nh * zoom))
                    bundle = wx.BitmapBundle.FromSVGFile(img_path, wx.Size(rnw, rnh))
                    bmp = wx.Bitmap(
                        bundle.GetBitmap(wx.Size(rnw, rnh))
                              .ConvertToImage().Rotate90(clockwise=False)
                    )
                    _blit(bmp, nh, nw)   # logical dims swap after 90° rotation
                else:
                    scale = min(rect.width / iw, rect.height / ih) if iw and ih else 1.0
                    nw = max(1, int(iw * scale))
                    nh = max(1, int(ih * scale))
                    rnw, rnh = max(1, int(nw * zoom)), max(1, int(nh * zoom))
                    bundle = wx.BitmapBundle.FromSVGFile(img_path, wx.Size(rnw, rnh))
                    bmp = bundle.GetBitmap(wx.Size(rnw, rnh))
                    _blit(bmp, nw, nh)
                return
        except Exception:
            pass
        try:
            img = wx.Image(img_path, wx.BITMAP_TYPE_ANY)
            if not img.IsOk():
                return
            if self.layout.branding_rotated:
                img = img.Rotate90(clockwise=False)
            iw, ih = img.GetWidth(), img.GetHeight()
            scale = min(rect.width / iw, rect.height / ih) if iw and ih else 1.0
            nw = max(1, int(iw * scale))
            nh = max(1, int(ih * scale))
            rnw, rnh = max(1, int(nw * zoom)), max(1, int(nh * zoom))
            img = img.Scale(rnw, rnh, wx.IMAGE_QUALITY_HIGH)
            _blit(wx.Bitmap(img), nw, nh)
        except Exception:
            pass

    def _draw_section_body(self, dc: wx.DC, section: int) -> None:
        lay = self.layout
        top = lay._section_top[section]
        board_rect = wx.Rect(
            lay.board_left - PITCH - MARGIN // 2,
            top,
            (lay.columns + 1) * PITCH + MARGIN,   # extra PITCH makes right margin == left margin
            lay._section_body_h,
        )
        dc.SetBrush(wx.Brush('#e8e0c8'))
        dc.SetPen(wx.Pen('#b0a090', 1))
        dc.DrawRoundedRectangle(board_rect, 8)

    def _draw_vert_rails(self, dc: wx.DC) -> None:
        lay = self.layout
        rail_colors = {
            'vert_plus':        '#cc2222',
            'vert_minus':       '#2244cc',
            'vert_right_plus':  '#cc2222',
            'vert_right_minus': '#2244cc',
        }

        if not lay._vert_rail_cx:
            return

        # Rails span only the stacked-board height
        boards_top    = lay._section_top[0] - MARGIN // 2
        boards_bottom = lay._section_top[-1] + lay._section_body_h
        boards_height = boards_bottom - boards_top

        # Draw a cream background panel for each side (left / right) separately
        board_cx = lay.board_left + (lay.columns - 1) * PITCH // 2
        for side_rails in (
            {r: cx for r, cx in lay._vert_rail_cx.items() if cx <= board_cx},
            {r: cx for r, cx in lay._vert_rail_cx.items() if cx >  board_cx},
        ):
            if not side_rails:
                continue
            xs = list(side_rails.values())
            sw2 = (PITCH - 4) // 2   # half the strip width
            bg_x = min(xs) - sw2 - 4
            bg_w = max(xs) - min(xs) + 2 * sw2 + 8
            bg_rect = wx.Rect(bg_x, boards_top, bg_w, boards_height)
            dc.SetBrush(wx.Brush('#e8e0c8'))
            dc.SetPen(wx.Pen('#b0a090', 1))
            dc.DrawRoundedRectangle(bg_rect, 6)

        strip_w = PITCH - 4   # match horizontal rail strip_h (= RAIL_H - 4 = 14 px)
        for rail, cx in lay._vert_rail_cx.items():
            color = rail_colors.get(rail, '#cc2222')
            strip_rect = wx.Rect(cx - strip_w // 2, boards_top + 2,
                                 strip_w, boards_height - 4)
            dc.SetBrush(wx.Brush(color))
            dc.SetPen(wx.Pen(color, 0))
            dc.DrawRoundedRectangle(strip_rect, 4)
            # Holes
            for idx, ry in enumerate(lay._vert_hole_y, 1):
                self._draw_hole_dot(dc, cx, ry, RailHole(rail, idx))
            # + / − symbols at top and bottom
            symbol = '+' if 'plus' in rail else '−'
            dc.SetFont(wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD))
            dc.SetTextForeground('#ffffff')
            tw, th = dc.GetTextExtent(symbol)
            dc.DrawText(symbol, cx - tw // 2, boards_top + 2)
            dc.DrawText(symbol, cx - tw // 2, boards_bottom - th - 2)

    def _draw_rails(self, dc: wx.DC, section: int = 0) -> None:
        lay = self.layout
        rail_colors = {
            'top_plus': '#cc2222', 'top_minus': '#2244cc',
            'bot_plus': '#cc2222', 'bot_minus': '#2244cc',
        }
        strip_h = RAIL_H - 4   # coloured stripe height

        rl = lay.rail_len
        for rail in RAIL_NAMES:
            ry = lay.section_rail_y(rail, section)
            color = rail_colors[rail]

            # Connected segments (respects electrical split)
            if lay.rail_split and rl > RAIL_SPLIT:
                segments = [(1, RAIL_SPLIT), (RAIL_SPLIT + 1, rl)]
            else:
                segments = [(1, rl)]

            if self.rail_style == 'bbrd_classic':
                # One rounded rect per group of 5 holes
                n_groups = (rl + 4) // 5
                for group in range(n_groups):
                    first = group * 5 + 1
                    last  = min(group * 5 + 5, rl)
                    x_left  = lay.rail_x(first) - PITCH // 2
                    x_right = lay.rail_x(last)  + PITCH // 2
                    stripe = wx.Rect(x_left, ry - strip_h // 2, x_right - x_left, strip_h)
                    dc.SetBrush(wx.Brush(color))
                    dc.SetPen(wx.Pen(color, 0))
                    dc.DrawRoundedRectangle(stripe, 3)

            elif self.rail_style == 'bbrd_modern':
                # One large outline-only rounded rect per connected segment
                modern_h = RAIL_H
                for first, last in segments:
                    x_left  = lay.rail_x(first) - PITCH // 2
                    x_right = lay.rail_x(last)  + PITCH // 2
                    stripe = wx.Rect(x_left, ry - modern_h // 2, x_right - x_left, modern_h)
                    dc.SetBrush(wx.TRANSPARENT_BRUSH)
                    dc.SetPen(wx.Pen(color, 2))
                    dc.DrawRoundedRectangle(stripe, 5)

            elif self.rail_style == 'solid_line':
                # Thin line on the playing-field side of each rail (no line between rails)
                # plus rails: line faces the tie strips; minus rails: line faces outward
                line_h = 3
                if rail in ('top_minus', 'bot_plus'):
                    line_y = ry - RAIL_H // 2
                else:
                    line_y = ry + RAIL_H // 2 - line_h
                for first, last in segments:
                    x_left  = lay.rail_x(first) - PITCH // 2
                    x_right = lay.rail_x(last)  + PITCH // 2
                    stripe = wx.Rect(x_left, line_y, x_right - x_left, line_h)
                    dc.SetBrush(wx.Brush(color))
                    dc.SetPen(wx.Pen(color, 0))
                    dc.DrawRectangle(stripe)

            # Holes
            for idx in range(1, rl + 1):
                rx = lay.rail_x(idx)
                self._draw_hole_dot(dc, rx, ry, RailHole(rail, idx, section))

            # + / − symbol at both ends
            symbol = '+' if 'plus' in rail else '−'
            dc.SetFont(wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD))
            dc.SetTextForeground('#444444')
            dc.DrawText(symbol, lay.rail_x(1) - PITCH + 1, ry - 7)
            dc.DrawText(symbol, lay.rail_x(rl) + 4, ry - 7)

    def _draw_center_gap(self, dc: wx.DC, section: int = 0) -> None:
        lay = self.layout
        gap_y_top = lay.section_row_y('e', section) + PITCH // 2
        gap_y_bot = lay.section_row_y('f', section) - PITCH // 2
        gap_rect = wx.Rect(
            lay.board_left - PITCH - MARGIN // 4,
            gap_y_top,
            (lay.columns + 1) * PITCH + MARGIN // 2,   # extra PITCH for equal left/right margin
            gap_y_bot - gap_y_top,
        )
        dc.SetBrush(wx.Brush('#c0b898'))
        dc.SetPen(wx.Pen('#a09080', 1))
        dc.DrawRectangle(gap_rect)

    def _draw_holes(self, dc: wx.DC, section: int = 0) -> None:
        lay = self.layout
        for col in range(1, lay.columns + 1):
            cx = lay.col_x(col)
            for row in ALL_ROWS:
                ry = lay.section_row_y(row, section)
                h = TieHole(col, row, section)
                self._draw_hole_dot(dc, cx, ry, h)

    def _draw_hole_dot(self, dc: wx.DC, cx: int, cy: int, hole: Hole) -> None:
        # Net-highlight ring (outermost — drawn first so others layer on top)
        if hole in self._net_hl_holes:
            dc.SetBrush(wx.Brush('#00ccff'))
            dc.SetPen(wx.Pen('#0099cc', 1))
            dc.DrawCircle(cx, cy, HOLE_R + 4)
        # Validation ring
        if hole in self._highlighted_holes:
            color = '#ff4444' if self._highlighted_holes[hole] == IssueKind.SHORT else '#ffaa00'
            dc.SetBrush(wx.Brush(color))
            dc.SetPen(wx.Pen(color, 1))
            dc.DrawCircle(cx, cy, HOLE_R + 2)
        # Normal hole dot
        if self.board.is_hole_occupied(hole):
            dc.SetBrush(wx.Brush('#888888'))
            dc.SetPen(wx.Pen('#555555', 1))
        else:
            dc.SetBrush(wx.Brush('#444444'))
            dc.SetPen(wx.Pen('#222222', 1))
        dc.DrawCircle(cx, cy, HOLE_R)

    def _draw_s11_rail(self, dc: wx.DC, xs: List[int], y: int, color: str, symbol: str,
                       rail_name: str, section: int = 0, symbol_ends: str = 'both',
                       line_edge: str = 'upper') -> None:
        """symbol_ends restricts the +/- end labels to 'left', 'right', or 'both' —
        used to avoid two labels colliding where a rail is split (e.g. V3 | V4).

        line_edge ('upper'/'lower') picks which side of this rail's own strip
        the solid_line marker sits on. It's the caller's job to pass whichever
        edge is away from this rail's paired rail — the top bank runs minus
        then plus (top-to-bottom) but the bottom bank runs plus then minus
        (see _init_sunny11), so that's not something this method can infer
        from the +/- symbol alone."""
        if not xs:
            return
        strip_h = RAIL_H - 4
        x_left  = min(xs) - PITCH // 2
        x_right = max(xs) + PITCH // 2

        if self.rail_style == 'bbrd_classic':
            # One rounded rect per group of 5 holes, same as the standard boards
            for i in range(0, len(xs), 5):
                group = xs[i:i + 5]
                gx_left  = group[0]  - PITCH // 2
                gx_right = group[-1] + PITCH // 2
                stripe = wx.Rect(gx_left, y - strip_h // 2, gx_right - gx_left, strip_h)
                dc.SetBrush(wx.Brush(color))
                dc.SetPen(wx.Pen(color, 0))
                dc.DrawRoundedRectangle(stripe, 3)

        elif self.rail_style == 'bbrd_modern':
            modern_h = RAIL_H
            stripe = wx.Rect(x_left, y - modern_h // 2, x_right - x_left, modern_h)
            dc.SetBrush(wx.TRANSPARENT_BRUSH)
            dc.SetPen(wx.Pen(color, 2))
            dc.DrawRoundedRectangle(stripe, 5)

        elif self.rail_style == 'solid_line':
            line_h = 3
            line_y = (y - RAIL_H // 2) if line_edge == 'upper' else (y + RAIL_H // 2 - line_h)
            stripe = wx.Rect(x_left, line_y, x_right - x_left, line_h)
            dc.SetBrush(wx.Brush(color))
            dc.SetPen(wx.Pen(color, 0))
            dc.DrawRectangle(stripe)

        # 'none' draws neither stripe nor line — holes and end symbols only.

        for idx, x in enumerate(xs, 1):
            self._draw_hole_dot(dc, x, y, RailHole(rail_name, idx, section))
        dc.SetFont(wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
        dc.SetTextForeground('#444444')
        if symbol_ends in ('left', 'both'):
            dc.DrawText(symbol, x_left - PITCH // 2, y - 7)
        if symbol_ends in ('right', 'both'):
            dc.DrawText(symbol, x_right + 4, y - 7)

    def _draw_board_sunny11(self, dc: wx.DC) -> None:
        """Bespoke paint path for the sunny-11 layout: two portrait tie-blocks
        (V1/V2) side by side over one landscape tie-block (V3/V4)."""
        lay = self.layout

        # One continuous board body (the real hardware is a single moulded
        # piece with three tie-hole "slots" cut into it, not separate boards
        # placed side by side) — internal divisions are drawn as grooves in
        # the same body colour, never as gaps showing the canvas background.
        overall_left  = min(lay._s11_block_left[0], lay._s11_lower_col_x[1]) - PITCH
        overall_right = max(lay._s11_block_left[1] + lay._s11_block_w,
                             lay._s11_lower_col_x[SUNNY11_LOWER_COLS]) + PITCH
        overall_top    = lay._s11_block_top - MARGIN // 2
        overall_bottom = lay._s11_lower_bottom
        board_rect = wx.Rect(overall_left, overall_top,
                             overall_right - overall_left, overall_bottom - overall_top)
        dc.SetBrush(wx.Brush('#e8e0c8'))
        dc.SetPen(wx.Pen('#b0a090', 1))
        dc.DrawRoundedRectangle(board_rect, 8)

        # Groove between the V1 and V2 slots — same vertical extent as the
        # internal a-e/f-j gaps (tie area only, not up through the rails),
        # and inset half a pitch on each side, in between the neighbouring
        # holes rather than spanning hole-centre to hole-centre.
        groove_rect = wx.Rect(
            lay._s11_block_left[0] + lay._s11_block_w + lay._s11_row_pitch // 2,
            lay._s11_col_y[1] - PITCH,
            lay._s11_gap_block_x - lay._s11_row_pitch,
            lay._s11_col_y[SUNNY11_UPPER_COLS] - lay._s11_col_y[1] + 2 * PITCH,
        )
        dc.SetBrush(wx.Brush('#c0b898'))
        dc.SetPen(wx.Pen('#a09080', 1))
        dc.DrawRectangle(groove_rect)

        # Horizontal centre gap (a-e | f-j) in each portrait block
        bank_w = (len(TOP_ROWS) - 1) * lay._s11_row_pitch
        for section in (0, 1):
            left = lay._s11_block_left[section]
            gap_rect = wx.Rect(
                left + bank_w + lay._s11_row_pitch // 2,
                lay._s11_col_y[1] - PITCH,
                lay._s11_gap_upper - lay._s11_row_pitch,
                lay._s11_col_y[SUNNY11_UPPER_COLS] - lay._s11_col_y[1] + 2 * PITCH,
            )
            dc.SetBrush(wx.Brush('#c0b898'))
            dc.SetPen(wx.Pen('#a09080', 1))
            dc.DrawRectangle(gap_rect)

        # No extra marker needed at the V3/V4 split: the two rail stripes
        # (drawn below) are already independent shapes with a real gap
        # between them, same as the V1/V2 rails above — an added notch here
        # only showed up as an odd dip in the plus rail's edge.

        # Rails. line_edge follows each rail's position within its own pair
        # (top bank: minus above plus; bottom bank: plus above minus — see
        # _init_sunny11), not its +/- identity, so the solid_line marker
        # always ends up on the outer edge of the pair on both banks.
        self._draw_s11_rail(dc, lay._s11_minus_top_x, lay._s11_minus_y,
                             '#2244cc', '−', 'sunny_top_minus', line_edge='upper')
        self._draw_s11_rail(dc, lay._s11_plus_rail_x[0], lay._s11_plus_y,
                             '#cc2222', '+', 'top_plus', 0, symbol_ends='left', line_edge='lower')
        self._draw_s11_rail(dc, lay._s11_plus_rail_x[1], lay._s11_plus_y,
                             '#cc2222', '+', 'top_plus', 1, symbol_ends='right', line_edge='lower')
        self._draw_s11_rail(dc, lay._s11_lower_minus_x, lay._s11_lower_minus_y,
                             '#2244cc', '−', 'sunny_bot_minus', line_edge='lower')
        self._draw_s11_rail(dc, lay._s11_lower_plus_x['lower_plus_left'], lay._s11_lower_plus_y,
                             '#cc2222', '+', 'lower_plus_left', 2, symbol_ends='left', line_edge='upper')
        self._draw_s11_rail(dc, lay._s11_lower_plus_x['lower_plus_right'], lay._s11_lower_plus_y,
                             '#cc2222', '+', 'lower_plus_right', 2, symbol_ends='right', line_edge='upper')

        # Tie holes
        for section in (0, 1):
            left = lay._s11_block_left[section]
            for row, rx_off in lay._s11_row_x.items():
                rx = left + rx_off
                for col, ry in lay._s11_col_y.items():
                    self._draw_hole_dot(dc, rx, ry, TieHole(col, row, section))
        for row, ry in lay._s11_lower_row_y.items():
            for col, cx in lay._s11_lower_col_x.items():
                self._draw_hole_dot(dc, cx, ry, TieHole(col, row, 2))

    def _draw_pin_drag_preview(self, dc: wx.DC) -> None:
        """Draw the component being pin-dragged at its current (live) position."""
        ref     = self._pin_drag_ref
        pin_num = self._pin_drag_num
        target  = self._pin_drag_hole
        if ref is None or pin_num is None:
            return
        placed   = self.board.get_placement(ref)
        comp_def = ALL_DEFS.get(placed.type_id) if placed else None
        if not placed or not comp_def:
            return

        preview_holes: Dict[int, Hole] = dict(placed.pin_holes)
        if target is not None:
            preview_holes[pin_num] = target

        import dataclasses as _dc
        preview = _dc.replace(placed, pin_holes=preview_holes)
        self._draw_placed_component(dc, ref, preview, comp_def, selected=True, delete_hover=False)

        # Gold ring on the snap target hole
        if target is not None:
            xy = self.layout.hole_xy(target)
            if xy:
                dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(wx.Colour('#e8c020'), 2))
                dc.DrawCircle(xy[0], xy[1], HOLE_R + 4)

    def _draw_wire_end_drag_preview(self, dc: wx.DC) -> None:
        """Gold ring on the snap target while dragging a wire endpoint."""
        target = self._wire_end_drag_hole
        if target is None:
            return
        xy = self.layout.hole_xy(target)
        if xy:
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen(wx.Colour('#e8c020'), 2))
            dc.DrawCircle(xy[0], xy[1], HOLE_R + 4)

    def _commit_pin_drag(self) -> None:
        """Apply the pin drag result to the placed component."""
        ref     = self._pin_drag_ref
        pin_num = self._pin_drag_num
        target  = self._pin_drag_hole
        if ref is None or pin_num is None or target is None:
            self._drag_pre_snap = None
            return
        placed   = self.board.get_placement(ref)
        comp_def = ALL_DEFS.get(placed.type_id) if placed else None
        if not placed or not comp_def:
            self._drag_pre_snap = None
            return

        old_hole = placed.pin_holes.get(pin_num)
        placed.pin_holes[pin_num] = target

        if self._drag_pre_snap is not None and old_hole != target:
            self._undo_stack.append(self._drag_pre_snap)
            if len(self._undo_stack) > 50:
                self._undo_stack.pop(0)
            self._redo_stack.clear()
            self._notify_history()
        self._drag_pre_snap = None

        if self.on_placed:
            self.on_placed(ref)

    def _ann_handles(self, ann):
        """Return (x, y) positions of resize handles for an annotation."""
        if isinstance(ann, DrawLine):
            return [(ann.x1, ann.y1), (ann.x2, ann.y2)]
        if isinstance(ann, DrawRect):
            return [(ann.x1, ann.y1), (ann.x2, ann.y1), (ann.x2, ann.y2), (ann.x1, ann.y2)]
        if isinstance(ann, DrawCircle):
            return [(ann.cx, ann.cy - ann.r), (ann.cx + ann.r, ann.cy),
                    (ann.cx, ann.cy + ann.r), (ann.cx - ann.r, ann.cy)]
        if isinstance(ann, DrawText):
            return [(ann.x, ann.y)]
        if isinstance(ann, DrawTextBox):
            return [(ann.x1, ann.y1), (ann.x2, ann.y1), (ann.x2, ann.y2), (ann.x1, ann.y2)]
        return []

    def _handle_at(self, ann_idx: int, px: float, py: float, radius: float = 8.0) -> Optional[int]:
        """Return handle index if (px,py) is within radius of any handle, else None."""
        for i, (hx, hy) in enumerate(self._ann_handles(self._annotations[ann_idx])):
            if (px - hx) ** 2 + (py - hy) ** 2 <= radius ** 2:
                return i
        return None

    def _apply_resize(self, ann, h_idx: int, nx: float, ny: float) -> None:
        """Move handle h_idx of ann to (nx, ny)."""
        if isinstance(ann, DrawLine):
            if h_idx == 0:
                ann.x1, ann.y1 = nx, ny
            else:
                ann.x2, ann.y2 = nx, ny
        elif isinstance(ann, DrawRect):
            if h_idx == 0:
                ann.x1, ann.y1 = nx, ny
            elif h_idx == 1:
                ann.x2, ann.y1 = nx, ny
            elif h_idx == 2:
                ann.x2, ann.y2 = nx, ny
            elif h_idx == 3:
                ann.x1, ann.y2 = nx, ny
        elif isinstance(ann, DrawCircle):
            ann.r = max(4.0, ((nx - ann.cx) ** 2 + (ny - ann.cy) ** 2) ** 0.5)
        elif isinstance(ann, DrawText):
            ann.x, ann.y = nx, ny
        elif isinstance(ann, DrawTextBox):
            if h_idx == 0:
                ann.x1, ann.y1 = nx, ny
            elif h_idx == 1:
                ann.x2, ann.y1 = nx, ny
            elif h_idx == 2:
                ann.x2, ann.y2 = nx, ny
            elif h_idx == 3:
                ann.x1, ann.y2 = nx, ny

    def _rail_crossing_segments(self, xy1, xy2):
        """Yield (p1, p2) subsegments of the line that fall inside horizontal rail strips."""
        lay = self.layout
        if not lay.has_rails or lay.board_layout == 'sunny-11':
            # sunny-11's rails don't use section_rail_y()/_section_top (see
            # _init_sunny11) — no white contrast border under crossing wires
            # on this layout, same as it never had one before rails existed.
            return
        x1, y1 = xy1
        x2, y2 = xy2
        for section in range(lay.sections):
            for rail in RAIL_NAMES:
                ry = lay.section_rail_y(rail, section)
                y_lo, y_hi = ry - RAIL_H // 2, ry + RAIL_H // 2
                if y1 == y2:
                    if y_lo <= y1 <= y_hi:
                        yield xy1, xy2
                else:
                    t_lo = (y_lo - y1) / (y2 - y1)
                    t_hi = (y_hi - y1) / (y2 - y1)
                    if t_lo > t_hi:
                        t_lo, t_hi = t_hi, t_lo
                    t0 = max(0.0, t_lo)
                    t1 = min(1.0, t_hi)
                    if t0 < t1:
                        dx, dy = x2 - x1, y2 - y1
                        yield ((int(x1 + t0 * dx), int(y1 + t0 * dy)),
                               (int(x1 + t1 * dx), int(y1 + t1 * dy)))

    def _wire_points(self, wire, xy1, xy2):
        """Return list of (x, y) points for drawing: 2 if straight, 3 if bent."""
        if wire.mid_point and getattr(wire, 'style', 'jumper') != 'bridge':
            return [xy1, (self.layout.board_x(wire.mid_point[0]), wire.mid_point[1]), xy2]
        return [xy1, xy2]

    def _draw_wire_polyline(self, dc: wx.DC, pts, pen: wx.Pen) -> None:
        dc.SetPen(pen)
        if len(pts) == 3:
            self._draw_wire_rounded_corner(dc, pts[0], pts[1], pts[2])
        else:
            for i in range(len(pts) - 1):
                dc.DrawLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])

    _WIRE_CORNER_R = 10  # corner radius in pixels for bent wires

    def _draw_wire_rounded_corner(self, dc: wx.DC, A, B, C) -> None:
        """Draw a 3-point wire path with a smooth quadratic-Bezier corner at B."""
        dx1, dy1 = A[0] - B[0], A[1] - B[1]
        dx2, dy2 = C[0] - B[0], C[1] - B[1]
        len1 = math.hypot(dx1, dy1)
        len2 = math.hypot(dx2, dy2)
        if len1 < 1 or len2 < 1:
            dc.DrawLine(A[0], A[1], B[0], B[1])
            dc.DrawLine(B[0], B[1], C[0], C[1])
            return
        r = min(self._WIRE_CORNER_R, len1 * 0.9, len2 * 0.9)
        t1x = B[0] + r * dx1 / len1
        t1y = B[1] + r * dy1 / len1
        t2x = B[0] + r * dx2 / len2
        t2y = B[1] + r * dy2 / len2
        gc = _make_gc(dc)
        if gc is not None:
            pen = dc.GetPen()
            gc.SetPen(gc.CreatePen(
                wx.GraphicsPenInfo(pen.GetColour()).Width(pen.GetWidth())
                .Cap(wx.CAP_ROUND).Join(wx.JOIN_ROUND)
            ))
            gc.SetBrush(_transparent_brush())
            path = gc.CreatePath()
            path.MoveToPoint(A[0], A[1])
            path.AddLineToPoint(t1x, t1y)
            path.AddQuadCurveToPoint(B[0], B[1], t2x, t2y)
            path.AddLineToPoint(C[0], C[1])
            gc.StrokePath(path)
        else:
            N = 12
            pts = [wx.Point(A[0], A[1])]
            for i in range(N + 1):
                t = i / N
                mt = 1.0 - t
                pts.append(wx.Point(
                    round(mt * mt * t1x + 2.0 * mt * t * B[0] + t * t * t2x),
                    round(mt * mt * t1y + 2.0 * mt * t * B[1] + t * t * t2y),
                ))
            pts.append(wx.Point(C[0], C[1]))
            dc.DrawLines(pts)

    def _visible_wires(self):
        """Use the same side filter for painting, selection and endpoint edits."""
        return [w for w in self.board.wires if (w.style != 'jumper') == self.layout.solder_side]

    def _draw_jumpers(self, dc: wx.DC) -> None:
        lay = self.layout
        wires = self._visible_wires()
        # Net-highlight halo: draw a fat cyan line behind each wire on the highlighted net
        if self._net_hl_holes:
            dc.SetPen(wx.Pen(wx.Colour('#00ccff'), 9))
            for wire in wires:
                if wire.h1 in self._net_hl_holes and wire.h2 in self._net_hl_holes:
                    xy1 = lay.hole_xy(wire.h1)
                    xy2 = lay.hole_xy(wire.h2)
                    if xy1 and xy2:
                        pts = self._wire_points(wire, xy1, xy2)
                        self._draw_wire_polyline(dc, pts, dc.GetPen())
        for wire in wires:
            xy1 = lay.hole_xy(wire.h1)
            xy2 = lay.hole_xy(wire.h2)
            if xy1 is None or xy2 is None:
                continue
            pts = self._wire_points(wire, xy1, xy2)
            selected = (wire is self._selected_wire)
            delete_hover = (wire is self._hover_wire)
            width = 5 if selected else 3
            color = '#ffffff' if selected else wire.color
            # White border only on rail-crossing segments for contrast (straight wires only)
            if not selected and not delete_hover and not wire.mid_point:
                dc.SetPen(wx.Pen(wx.Colour('#ffffff'), 5))
                for s1, s2 in self._rail_crossing_segments(xy1, xy2):
                    dc.DrawLine(s1[0], s1[1], s2[0], s2[1])
            # Selection / delete-hover halo
            if selected:
                self._draw_wire_polyline(dc, pts, wx.Pen(wx.Colour(wire.color), 7))
            elif delete_hover:
                self._draw_wire_polyline(dc, pts, wx.Pen(wx.Colour('#ff4444'), 7))
            self._draw_wire_polyline(dc, pts, wx.Pen(wx.Colour(color), width))
            # End dots
            dc.SetBrush(wx.Brush(color))
            dc.SetPen(wx.Pen(color, 1))
            dc.DrawCircle(xy1[0], xy1[1], 4)
            dc.DrawCircle(xy2[0], xy2[1], 4)
            # Bend handle: show on selected wire
            if selected:
                hx, hy = pts[1] if len(pts) == 3 else (
                    (xy1[0] + xy2[0]) // 2, (xy1[1] + xy2[1]) // 2)
                dc.SetBrush(wx.Brush(wx.Colour('#ffffff')))
                dc.SetPen(wx.Pen(wx.Colour(wire.color), 2))
                dc.DrawCircle(hx, hy, 5)

    def _draw_solder_side_wires(self, dc: wx.DC, wires) -> None:
        """Bare tinned wire (thin silver run) and solder bridges (fat blob
        joining two neighbouring pads)."""
        lay = self.layout
        gc = _make_gc(dc)
        for wire in wires:
            xy1 = lay.hole_xy(wire.h1)
            xy2 = lay.hole_xy(wire.h2)
            if xy1 is None or xy2 is None:
                continue
            pts = self._wire_points(wire, xy1, xy2)
            selected = wire is self._selected_wire
            hover = wire is self._hover_wire
            on_net = bool(self._net_hl_holes) and wire.h1 in self._net_hl_holes \
                and wire.h2 in self._net_hl_holes
            bridge = wire.style == 'bridge'
            halo = '#ff4444' if hover else ('#00ccff' if (selected or on_net) else None)
            if halo:
                self._draw_wire_polyline(dc, pts, wx.Pen(wx.Colour(halo), 14 if bridge else 8))
            if bridge:
                body_w, hi_w = 9, 3
                body_c, edge_c, hi_c = '#aeb3b8', '#7d8288', '#eef1f4'
            else:
                body_w, hi_w = 3, 1
                body_c, edge_c, hi_c = '#c4c8cc', '#6f747a', '#f4f6f8'
            if gc is not None:
                for width, colour in ((body_w + 2, edge_c), (body_w, body_c)):
                    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.Colour(colour)).Width(width)
                                           .Cap(wx.CAP_ROUND).Join(wx.JOIN_ROUND)))
                    path = gc.CreatePath()
                    path.MoveToPoint(*pts[0])
                    if len(pts) == 3:
                        path.AddQuadCurveToPoint(pts[1][0], pts[1][1], pts[2][0], pts[2][1])
                    else:
                        path.AddLineToPoint(*pts[1])
                    gc.StrokePath(path)
                # specular highlight, offset up-left
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.Colour(hi_c)).Width(hi_w)
                                       .Cap(wx.CAP_ROUND)))
                path = gc.CreatePath()
                off = -1.5 if bridge else -0.6
                path.MoveToPoint(pts[0][0] + off, pts[0][1] + off)
                if len(pts) == 3:
                    path.AddQuadCurveToPoint(pts[1][0] + off, pts[1][1] + off,
                                             pts[2][0] + off, pts[2][1] + off)
                else:
                    path.AddLineToPoint(pts[1][0] + off, pts[1][1] + off)
                gc.StrokePath(path)
            else:
                self._draw_wire_polyline(dc, pts, wx.Pen(wx.Colour(edge_c), body_w + 2))
                self._draw_wire_polyline(dc, pts, wx.Pen(wx.Colour(body_c), body_w))
            if not bridge:
                # solder joints at both ends
                dc.SetBrush(wx.Brush(wx.Colour('#b9bdc2')))
                dc.SetPen(wx.Pen(wx.Colour('#7d8288'), 1))
                for x, y in (xy1, xy2):
                    dc.DrawCircle(int(x), int(y), 4)
            if selected and not bridge:
                hx, hy = pts[1] if len(pts) == 3 else (
                    (xy1[0] + xy2[0]) // 2, (xy1[1] + xy2[1]) // 2)
                dc.SetBrush(wx.Brush(wx.Colour('#ffffff')))
                dc.SetPen(wx.Pen(wx.Colour('#6f747a'), 2))
                dc.DrawCircle(int(hx), int(hy), 5)

    # ------------------------------------------------------------------
    # Prototype boards (perfboard / stripboard)
    # ------------------------------------------------------------------

    def _proto_colors(self) -> Tuple[wx.Colour, wx.Colour, wx.Colour]:
        """(board, copper, copper edge) colours for the current board."""
        layout = self.board.layout
        board_hex = self.proto_board_color or PROTO_BOARD_COLORS.get(layout, '#2f6b3f')
        finish = self.proto_finish or ('copper' if layout == 'stripboard' else 'tin')
        pad_hex, edge_hex = PROTO_FINISHES.get(finish, PROTO_FINISHES['tin'])
        board_c = wx.Colour(board_hex)
        if not board_c.IsOk():
            board_c = wx.Colour(PROTO_BOARD_COLORS.get(layout, '#2f6b3f'))
        def copper(colour):
            metal = wx.Colour(colour)
            if self.layout.solder_side:
                return metal
            # Keep only a faint trace of the underside metal. The drill holes
            # retain their full contrast for component placement.
            weight = 0.10 if layout == 'perfboard' else 0.18
            return wx.Colour(*(round(base + weight * (finish - base))
                               for base, finish in zip(board_c.Get()[:3], metal.Get()[:3])))

        return board_c, copper(pad_hex), copper(edge_hex)

    @staticmethod
    def _shade(c: wx.Colour, delta: int) -> wx.Colour:
        clamp = lambda v: max(0, min(255, v))
        return wx.Colour(clamp(c.Red() + delta), clamp(c.Green() + delta), clamp(c.Blue() + delta))

    def _strip_segments(self) -> List[Tuple[GridHole, GridHole]]:
        """(first, last) hole of every piece of factory copper strip, before cuts."""
        b = self.board
        spec = b.proto
        segs: List[Tuple[GridHole, GridHole]] = []
        if b.layout == 'stripboard':
            if b.strip_axis() == 'h':
                lines = [[GridHole(c, r) for c in range(1, spec.cols + 1)]
                         for r in range(1, spec.rows + 1)]
            else:
                lines = [[GridHole(c, r) for r in range(1, spec.rows + 1)]
                         for c in range(1, spec.cols + 1)]
        else:
            lines = [[GridHole(c, r) for c in range(1, spec.cols + 1)] for r in b.bus_rows()]
        for line in lines:
            start = line[0]
            for a, nxt in zip(line, line[1:]):
                if not b.has_strip_link(a, nxt):
                    segs.append((start, a))
                    start = nxt
            segs.append((start, line[-1]))
        return segs

    def _proto_geometry(self) -> dict:
        """Static copper/drill rectangles for the current board, cached until
        the board, its spec, the layout or the pad shape change."""
        lay = self.layout
        b = self.board
        key = (id(b), b.layout, b.proto, lay.solder_side, lay.grid_left, lay.grid_top, self.proto_pad_shape)
        cached = getattr(self, '_proto_geo_cache', None)
        if cached is not None and cached[0] == key:
            return cached[1]
        spec = b.proto
        half = PITCH // 2 - 1
        sw = PROTO_STRIP_W
        strips, strip_holes = [], set()
        for first, last in self._strip_segments():
            x0, y0 = lay.grid_xy(first.col, first.row)
            x1, y1 = lay.grid_xy(last.col, last.row)
            if y0 == y1:
                x0, x1 = sorted((x0, x1))
                strips.append((x0 - half, y0 - sw // 2, x1 - x0 + 2 * half, sw))
            else:
                strips.append((x0 - sw // 2, y0 - half, sw, y1 - y0 + 2 * half))
            for c in range(first.col, last.col + 1):
                for r in range(first.row, last.row + 1):
                    strip_holes.add((c, r))
        pads, drills = [], []
        pr, dr = PROTO_PAD_R, PROTO_DRILL_R
        for row in range(1, spec.rows + 1):
            for col in range(1, spec.cols + 1):
                x, y = lay.grid_xy(col, row)
                drills.append((x - dr, y - dr, 2 * dr + 1, 2 * dr + 1))
                if b.layout == 'perfboard' and (col, row) not in strip_holes:
                    pads.append((x - pr, y - pr, 2 * pr + 1, 2 * pr + 1))
        geo = {'strips': strips, 'pads': pads, 'drills': drills}
        self._proto_geo_cache = (key, geo)
        return geo

    def _can_cache_static(self) -> bool:
        return getattr(self, 'proto_static_cache', True)

    def _proto_static_key(self) -> tuple:
        lay = self.layout
        b = self.board
        return (id(lay), lay.solder_side, lay.grid_left, lay.grid_top, lay.total_width(), lay.total_height,
                lay.num_terminals, b.layout, b.proto, self.proto_pad_shape, self.proto_board_color,
                self.proto_finish, self.proto_labels, self.proto_mount_holes,
                self.show_baseboard, self.baseboard_color, self.show_branding,
                self.branding_image)

    def _blit_proto_static(self, dc: wx.DC) -> None:
        """Draw the background, baseboard and bare prototype board from a
        bitmap cached for the current zoom / pan / target size. Thousands of
        pads and drills cost ~50 ms to stroke with cairo on every mouse move;
        the cache makes a repaint a single blit."""
        w, h = dc.GetSize()
        sx, sy = dc.GetUserScale()
        origin = dc.GetDeviceOrigin()
        ox, oy = origin.x, origin.y
        try:
            scale = float(dc.GetContentScaleFactor()) or 1.0
        except Exception:
            scale = 1.0
        key = (w, h, scale, round(sx, 6), ox, oy, self._proto_static_key())
        cached = getattr(self, '_proto_static_cache', None)
        if cached is None or cached[0] != key:
            # HiDPI (GTK/macOS content scale 2): build the bitmap at the
            # target's backing scale so the blit stays pixel-sharp.
            bmp = wx.Bitmap()
            bmp.CreateWithDIPSize(wx.Size(max(1, w), max(1, h)), scale)
            mdc = wx.MemoryDC(bmp)
            mdc.SetBackground(wx.Brush(wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE)))
            mdc.Clear()
            mdc.SetUserScale(sx, sy)
            mdc.SetDeviceOrigin(ox, oy)
            if self.show_baseboard:
                self._draw_baseboard(mdc)
            self._draw_proto_static(mdc)
            mdc.SelectObject(wx.NullBitmap)
            cached = (key, bmp)
            self._proto_static_cache = cached
        dc.SetUserScale(1.0, 1.0)
        dc.SetDeviceOrigin(0, 0)
        dc.DrawBitmap(cached[1], 0, 0)
        dc.SetUserScale(sx, sy)
        dc.SetDeviceOrigin(ox, oy)

    def _draw_board_proto(self, dc: wx.DC) -> None:
        """Uncached full draw (exports, scaled displays)."""
        self._draw_proto_static(dc)
        self._draw_proto_dynamic(dc)

    def _draw_proto_static(self, dc: wx.DC) -> None:
        """Bare board: body, mounting holes, labels, copper, drills."""
        lay = self.layout
        spec = lay.proto
        b = self.board
        board_c, cu_c, cu_edge = self._proto_colors()
        drill_c = self._shade(board_c, -70)
        lum = 0.299 * board_c.Red() + 0.587 * board_c.Green() + 0.114 * board_c.Blue()
        silk_c = wx.Colour('#f2f2ea') if lum < 140 else wx.Colour('#3a3020')

        # --- Board body ---
        dc.SetBrush(wx.Brush(board_c))
        dc.SetPen(wx.Pen(self._shade(board_c, -45), 2))
        dc.DrawRoundedRectangle(lay.body_rect, 6)
        inner = wx.Rect(lay.body_rect)
        inner.Deflate(3, 3)
        dc.SetBrush(_transparent_brush())
        dc.SetPen(wx.Pen(self._shade(board_c, 18), 1))
        dc.DrawRoundedRectangle(inner, 5)

        # --- Corner mounting holes ---
        if self.proto_mount_holes:
            r = lay.body_rect
            inset = PROTO_EDGE // 2 - 2
            for cx, cy in ((r.GetLeft() + inset, r.GetTop() + inset),
                           (r.GetRight() - inset, r.GetTop() + inset),
                           (r.GetLeft() + inset, r.GetBottom() - inset),
                           (r.GetRight() - inset, r.GetBottom() - inset)):
                dc.SetBrush(wx.Brush(cu_c))
                dc.SetPen(wx.Pen(cu_edge, 1))
                dc.DrawCircle(cx, cy, PROTO_MOUNT_R + 3)
                dc.SetBrush(wx.Brush(drill_c))
                dc.SetPen(wx.Pen(self._shade(drill_c, -20), 1))
                dc.DrawCircle(cx, cy, PROTO_MOUNT_R)

        # --- Row / column labels (silkscreen) ---
        bus = b.bus_rows()
        bus_colour = {}
        for i, row in enumerate(bus):
            # per edge: outermost strip '+' (red), next '-' (blue)
            per_edge = spec.bus_rows
            plus = (i % max(1, per_edge)) == 0
            if lum < 140:   # dark board: lighter tints stay legible
                bus_colour[row] = '#ff8080' if plus else '#8fb8ff'
            else:
                bus_colour[row] = '#c02020' if plus else '#2050c0'
        if self.proto_labels:
            dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
            gx0, gy0 = lay.grid_xy(1, 1)
            gx1, gy1 = lay.grid_xy(spec.cols, spec.rows)
            gx0, gx1 = sorted((gx0, gx1))
            for col in range(1, spec.cols + 1):
                x, _ = lay.grid_xy(col, 1)
                label = str(col)
                tw, th = dc.GetTextExtent(label)
                if spec.cols > 40 and col % 5 and col != 1:
                    continue
                dc.SetTextForeground(silk_c)
                dc.DrawText(label, x - tw // 2, gy0 - PITCH + 1 - th // 2)
                dc.DrawText(label, x - tw // 2, gy1 + PITCH - 1 - th // 2)
            for row in range(1, spec.rows + 1):
                _, y = lay.grid_xy(1, row)
                label = grid_row_label(row)
                tw, th = dc.GetTextExtent(label)
                dc.SetTextForeground(wx.Colour(bus_colour.get(row, silk_c)))
                dc.DrawText(label, gx0 - PITCH - tw // 2 + 2, y - th // 2)
                dc.DrawText(label, gx1 + PITCH - tw // 2 - 2, y - th // 2)

        geo = self._proto_geometry()
        sw = PROTO_STRIP_W

        # --- Copper: strips (stripboard / bus rows) ---
        if geo['strips']:
            dc.SetBrush(wx.Brush(cu_c))
            dc.SetPen(wx.Pen(cu_edge, 1))
            for rect in geo['strips']:
                dc.DrawRoundedRectangle(*rect, 3)

        # --- Copper: isolated pads (perfboard) ---
        pads = geo['pads']
        if b.layout == 'perfboard':
            if pads:
                if self.proto_pad_shape == 'square':
                    dc.DrawRectangleList(pads, wx.Pen(cu_edge, 1), wx.Brush(cu_c))
                else:
                    dc.DrawEllipseList(pads, wx.Pen(cu_edge, 1), wx.Brush(cu_c))

        # --- Drill holes ---
        dc.DrawEllipseList(geo['drills'], wx.Pen(self._shade(drill_c, -25), 1), wx.Brush(drill_c))

    def _draw_proto_dynamic(self, dc: wx.DC) -> None:
        """Per-paint layer over the bare board: highlight rings, track cuts,
        solder joints."""
        lay = self.layout
        spec = lay.proto
        b = self.board
        board_c, cu_c, cu_edge = self._proto_colors()
        drill_c = self._shade(board_c, -70)
        sw = PROTO_STRIP_W

        # --- Net-highlight / validation rings (drawn as halos round the pads) ---
        for hole in self._net_hl_holes:
            if isinstance(hole, GridHole):
                xy = lay.hole_xy(hole)
                if xy:
                    dc.SetBrush(_transparent_brush())
                    dc.SetPen(wx.Pen(wx.Colour('#00ccff'), 3))
                    dc.DrawCircle(xy[0], xy[1], PROTO_PAD_R + 2)
        for hole, kind in self._highlighted_holes.items():
            if isinstance(hole, GridHole):
                xy = lay.hole_xy(hole)
                if xy:
                    colour = '#ff4444' if kind == IssueKind.SHORT else '#ffaa00'
                    dc.SetBrush(_transparent_brush())
                    dc.SetPen(wx.Pen(wx.Colour(colour), 3))
                    dc.DrawCircle(xy[0], xy[1], PROTO_PAD_R + 2)

        # --- Track cuts (copper removed) ---
        axis = b.strip_axis()
        cut_fill = self._shade(board_c, -12)
        for cut in b.cuts:
            cx, cy = lay.cut_xy(cut, axis)
            dc.SetPen(wx.Pen(self._shade(board_c, -40), 1))
            dc.SetBrush(wx.Brush(cut_fill))
            if cut.at_hole:
                dc.DrawCircle(int(cx), int(cy), sw // 2 + 2)
            elif axis == 'h':
                dc.DrawRectangle(int(cx) - 2, int(cy) - sw // 2 - 1, 5, sw + 2)
            else:
                dc.DrawRectangle(int(cx) - sw // 2 - 1, int(cy) - 2, sw + 2, 5)

        # spot-face cuts removed the drill's copper too: redraw the bare drill
        dr = PROTO_DRILL_R
        for cut in b.cuts:
            if cut.at_hole and spec.contains(GridHole(cut.col, cut.row)):
                x, y = lay.grid_xy(cut.col, cut.row)
                dc.SetBrush(wx.Brush(drill_c))
                dc.SetPen(wx.Pen(self._shade(drill_c, -25), 1))
                dc.DrawEllipse(x - dr, y - dr, 2 * dr + 1, 2 * dr + 1)

        # --- Solder joints on occupied holes ---
        if not lay.solder_side:
            return
        occupied = {h for h in b.occupied_holes() if isinstance(h, GridHole)}
        for w in b.wires:
            if w.style == 'jumper':
                occupied.update(h for h in (w.h1, w.h2) if isinstance(h, GridHole))
        cut_holes = {(c.col, c.row) for c in b.cuts if c.at_hole}
        joints = []
        for h in occupied:
            if (h.col, h.row) in cut_holes or not spec.contains(h):
                continue   # no copper left to solder to
            x, y = lay.grid_xy(h.col, h.row)
            joints.append((x - 4, y - 4, 9, 9))
        if joints:
            dc.DrawEllipseList(joints, wx.Pen(wx.Colour('#80858b'), 1), wx.Brush(wx.Colour('#c3c7cc')))
            dots = [(x + 2, y + 2, 5, 5) for x, y, _w, _h in joints]
            dc.DrawEllipseList(dots, wx.Pen(wx.Colour('#6a6e73'), 1), wx.Brush(wx.Colour('#8d9298')))

    def _draw_cut_overlay(self, dc: wx.DC) -> None:
        """Thin red outline over every track cut — drawn above the parts so
        cuts hidden under an IC body stay visible — plus the hover preview in
        Cut mode."""
        lay = self.layout
        axis = self.board.strip_axis()
        sw = PROTO_STRIP_W

        def outline(cut, colour, width):
            cx, cy = lay.cut_xy(cut, axis)
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen(wx.Colour(colour), width))
            if cut.at_hole:
                dc.DrawCircle(int(cx), int(cy), sw // 2 + 3)
            elif axis == 'h':
                dc.DrawRectangle(int(cx) - 3, int(cy) - sw // 2 - 2, 7, sw + 4)
            else:
                dc.DrawRectangle(int(cx) - sw // 2 - 2, int(cy) - 3, sw + 4, 7)

        for cut in self.board.cuts:
            outline(cut, '#e03030', 1)
        if self.mode == MODE_CUT and self._cut_hover is not None:
            exists = self._cut_hover in self.board.cuts
            outline(self._cut_hover, '#ffffff' if exists else '#ff2020', 3)
            outline(self._cut_hover, '#ff2020' if exists else '#ffd000', 1)

    def _draw_solder_footprints(self, dc: wx.DC) -> None:
        """Show the component-side footprints without hiding the solder joints."""
        dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
        dc.SetBackgroundMode(wx.TRANSPARENT)
        for ref, part in self.board.placements.items():
            pins = {num: self.layout.hole_xy(hole) for num, hole in part.pin_holes.items()
                    if isinstance(hole, GridHole) and self.layout.proto.contains(hole)}
            if not pins:
                continue
            dc.SetPen(wx.Pen('#b9c9c4', 1, wx.PENSTYLE_SHORT_DASH))
            dc.SetBrush(_transparent_brush())
            xs, ys = zip(*pins.values())
            if len(pins) == 2 and xs[0] != xs[1] and ys[0] != ys[1]:
                # The displayed pin positions already include the board flip.
                # Extend the outline by 8 px along and across the pin axis.
                dx, dy = xs[1] - xs[0], ys[1] - ys[0]
                scale = 8 / math.hypot(dx, dy)
                ux, uy = dx * scale, dy * scale
                dc.DrawPolygon([
                    (round(xs[i] + end * ux - side * uy),
                     round(ys[i] + end * uy + side * ux))
                    for i, end, side in ((0, -1, -1), (1, 1, -1),
                                         (1, 1, 1), (0, -1, 1))
                ])
                cx, cy = sum(xs) // 2, sum(ys) // 2
            else:
                x, y = min(xs) - 8, min(ys) - 8
                w, h = max(xs) - x + 8, max(ys) - y + 8
                dc.DrawRoundedRectangle(x, y, w, h, 3)
                cx, cy = x + w // 2, y - 1
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.SetBrush(wx.Brush('#253734'))
            dc.SetTextForeground('#f3f8f6')
            tw, th = dc.GetTextExtent(ref)
            tx, ty = cx - tw // 2, cy - th // 2
            dc.DrawRoundedRectangle(tx - 2, ty, tw + 4, th, 2)
            dc.DrawText(ref, tx, ty)
            for num, (px, py) in pins.items():
                text = str(num)
                tw, th = dc.GetTextExtent(text)
                dx, dy = px + 7 - tw // 2, py + 7 - th // 2
                dc.SetBrush(wx.Brush('#8a491a' if num == 1 else '#253734'))
                dc.DrawRoundedRectangle(dx - 1, dy, tw + 2, th, 2)
                dc.DrawText(text, dx, dy)

    def _draw_components(self, dc: wx.DC) -> None:
        for ref, placed in self.board.placements.items():
            if ref == self._pin_drag_ref:
                continue   # drawn live by _draw_pin_drag_preview
            comp_def = ALL_DEFS.get(placed.type_id)
            if comp_def is None:
                continue
            selected = (ref == self._selected_ref)
            delete_hover = (ref == self._hover_ref)
            self._draw_placed_component(dc, ref, placed, comp_def, selected, delete_hover)

    def _draw_placed_component(self, dc: wx.DC, ref: str,
                                placed: PlacedComponent, comp_def: ComponentDef,
                                selected: bool, delete_hover: bool = False) -> None:
        # Free-floating modules are rendered from their stored canvas position,
        # not from hole coordinates — handle them before the hole-based path.
        if comp_def.is_module:
            self._draw_module_component(dc, comp_def, placed, ref, selected)
            return

        if comp_def.is_to220:
            self._draw_to220(dc, comp_def, ref, placed.pin_holes, placed.flipped,
                             selected, delete_hover)
            return

        lay = self.layout
        holes = [lay.hole_xy(h) for h in placed.pin_holes.values() if lay.hole_xy(h)]
        if not holes:
            return

        xs = [xy[0] for xy in holes]
        ys = [xy[1] for xy in holes]

        # Draw selection / delete-hover halo behind the component
        if selected or delete_hover:
            halo_color = '#ff4444' if delete_hover else '#00ccff'
            halo_rect = wx.Rect(min(xs) - 8, min(ys) - 11,
                                max(xs) - min(xs) + 16, max(ys) - min(ys) + 22)
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen(wx.Colour(halo_color), 3))
            dc.DrawRoundedRectangle(halo_rect, 5)

        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)

        body_color = comp_def.color
        border_color = '#333333'

        dc.SetBrush(wx.Brush(body_color))
        dc.SetPen(wx.Pen(border_color, 2 if selected else 1))

        if comp_def.is_dip:
            # Normal boards map column->x, row->y, so the DIP's column span
            # (many columns) dwarfs its row-crossing span (e/f, one row
            # apart) and the body reads as wide/horizontal. sunny-11's upper
            # portrait blocks map row->x, column->y instead (see
            # _init_sunny11), so the same DIP comes out tall/vertical there —
            # detect which from the real resolved pixel spread (as the TO-92
            # ghost/body code already does) rather than assuming column=x.
            dip_horiz = self._dip_is_horiz(placed.pin_holes, placed.flipped, xs, ys)
            if dip_horiz:
                body_rect = wx.Rect(x_min - 4, y_min - 2, x_max - x_min + 8, y_max - y_min + 4)
            else:
                body_rect = wx.Rect(x_min - 2, y_min - 4, x_max - x_min + 4, y_max - y_min + 8)

            # Legs: small grey tabs extending out from the body at each pin,
            # perpendicular to the body's long axis. TOP_ROWS always sit on
            # the lower-coordinate side of the row-crossing axis (y normally,
            # x on sunny-11) and BOT_ROWS on the higher-coordinate side, so
            # this holds regardless of orientation or flip state.
            dc.SetBrush(wx.Brush('#888888'))
            dc.SetPen(wx.Pen('#555555', 1))
            for hole in placed.pin_holes.values():
                xy = lay.hole_xy(hole)
                if xy is None:
                    continue
                hx, hy = xy
                is_top, is_bot = self._dip_pin_side(hole, xy, dip_horiz, (x_min, x_max, y_min, y_max))
                if dip_horiz:
                    if is_top:
                        dc.DrawRectangle(hx - 1, body_rect.GetTop() - 6, 3, 7)
                    elif is_bot:
                        dc.DrawRectangle(hx - 1, body_rect.GetBottom() - 1, 3, 7)
                else:
                    if is_top:
                        dc.DrawRectangle(body_rect.GetLeft() - 6, hy - 1, 7, 3)
                    elif is_bot:
                        dc.DrawRectangle(body_rect.GetRight() - 1, hy - 1, 7, 3)

            # IC body (drawn over the inner part of the legs)
            dc.SetBrush(wx.Brush(body_color))
            dc.SetPen(wx.Pen(border_color, 2 if selected else 1))
            dc.DrawRoundedRectangle(body_rect, 3)

            # Pin labels inside the body — pin numbers normally, rotated function names when toggled
            fn_map = (self.netlist.pinfunction_map(ref)
                      if self._dip_fn_labels and self.netlist else {})

            # Pin-1 dot: small circle on body surface, on the same side as pin 1.
            # Inverted (dark fill, white border) when fn labels are shown so the dot
            # stands out against the light grey label text.
            pin1_hole = placed.pin_holes.get(1)
            if pin1_hole:
                pin1_xy = lay.hole_xy(pin1_hole)
                if pin1_xy:
                    if fn_map:
                        dc.SetBrush(wx.Brush('#888888'))
                        dc.SetPen(wx.Pen('#000000', 1))
                    else:
                        dc.SetBrush(wx.Brush('#ffffff'))
                        dc.SetPen(wx.Pen('#333333', 1))
                    p1_is_top = self._dip_pin_side(pin1_hole, pin1_xy, dip_horiz, (x_min, x_max, y_min, y_max))[0]
                    if dip_horiz:
                        dot_x = pin1_xy[0]
                        dot_y = body_rect.GetY() + 12 if p1_is_top else body_rect.GetBottom() - 12
                    else:
                        dot_y = pin1_xy[1]
                        dot_x = body_rect.GetX() + 12 if p1_is_top else body_rect.GetRight() - 12
                    dc.DrawCircle(dot_x, dot_y, 3)
            if fn_map:
                # Rotated text via GraphicsContext.
                # Top-side labels lean right (75° CW), bottom-side lean left (105° CCW),
                # so same-column labels cross rather than overlap — much more readable for
                # long function names (e.g. CD4033B).  DrawText(0, -th/2) centres the label
                # horizontally around the pin's x position regardless of angle (derivation:
                # screen_x_centre = tx - sinθ*(ly + th/2) = tx iff ly = -th/2).
                _ANGLE_TOP = math.pi * 105 / 180  # 105° CW  → down-left
                _ANGLE_BOT = math.pi * 75 / 180   # 75° CCW  → up-right
                _half_h = (body_rect.GetWidth() if not dip_horiz else body_rect.GetHeight()) / 2
                # On sunny-11's transposed portrait blocks the body's long
                # axis is vertical, so labels lean off horizontal (base 0°)
                # instead of off vertical (base 90°) to stay legible.
                _base_rot = 0.0 if not dip_horiz else math.pi / 2
                gc_lbl = _make_gc(dc)
                if gc_lbl is not None:
                    font_fn = wx.Font(4, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                      wx.FONTWEIGHT_NORMAL)
                    gc_lbl.SetFont(gc_lbl.CreateFont(font_fn, wx.Colour('#cccccc')))
                    for pin_num, hole in placed.pin_holes.items():
                        xy = lay.hole_xy(hole)
                        if xy is None:
                            continue
                        label = fn_map.get(pin_num) or str(pin_num)
                        tw, th = gc_lbl.GetTextExtent(label)
                        hx, hy = float(xy[0]), float(xy[1])
                        is_top, is_bot = self._dip_pin_side(hole, xy, dip_horiz, (x_min, x_max, y_min, y_max))
                        if not is_top and not is_bot:
                            continue
                        gc_lbl.PushState()
                        tilt = tw > _half_h
                        if dip_horiz:
                            if is_top:
                                gc_lbl.Translate(hx, float(body_rect.GetTop() + 2))
                                gc_lbl.Rotate(_ANGLE_TOP if tilt else _base_rot)
                            else:
                                gc_lbl.Translate(hx, float(body_rect.GetBottom() - 2))
                                gc_lbl.Rotate(-(_ANGLE_BOT if tilt else _base_rot))
                        else:
                            if is_top:
                                gc_lbl.Translate(float(body_rect.GetLeft() + 2), hy)
                                gc_lbl.Rotate(_ANGLE_TOP - math.pi / 2 if tilt else _base_rot)
                            else:
                                gc_lbl.Translate(float(body_rect.GetRight() - 2), hy)
                                gc_lbl.Rotate(-(_ANGLE_BOT - math.pi / 2) if tilt else _base_rot)
                        gc_lbl.DrawText(label, 0, -th / 2)
                        gc_lbl.PopState()
                else:
                    dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                       wx.FONTWEIGHT_NORMAL))
                    dc.SetTextForeground('#cccccc')
                    for pin_num, hole in placed.pin_holes.items():
                        xy = lay.hole_xy(hole)
                        if xy is None:
                            continue
                        label = fn_map.get(pin_num) or str(pin_num)
                        tw, th = dc.GetTextExtent(label)
                        hx, hy = xy
                        is_top, is_bot = self._dip_pin_side(hole, xy, dip_horiz, (x_min, x_max, y_min, y_max))
                        if dip_horiz:
                            if is_top:
                                dc.DrawText(label, hx - tw // 2, body_rect.GetTop() + 2)
                            elif is_bot:
                                dc.DrawText(label, hx - tw // 2, body_rect.GetBottom() - th - 2)
                        else:
                            if is_top:
                                dc.DrawText(label, body_rect.GetLeft() + 2, hy - th // 2)
                            elif is_bot:
                                dc.DrawText(label, body_rect.GetRight() - tw - 2, hy - th // 2)
            else:
                dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.SetTextForeground('#cccccc')
                for pin_num, hole in placed.pin_holes.items():
                    xy = lay.hole_xy(hole)
                    if xy is None:
                        continue
                    label = str(pin_num)
                    tw, th = dc.GetTextExtent(label)
                    hx, hy = xy
                    is_top, is_bot = self._dip_pin_side(hole, xy, dip_horiz, (x_min, x_max, y_min, y_max))
                    if dip_horiz:
                        if is_top:
                            dc.DrawText(label, hx - tw // 2, body_rect.GetTop() + 2)
                        elif is_bot:
                            dc.DrawText(label, hx - tw // 2, body_rect.GetBottom() - th - 2)
                    else:
                        if is_top:
                            dc.DrawText(label, body_rect.GetLeft() + 2, hy - th // 2)
                        elif is_bot:
                            dc.DrawText(label, body_rect.GetRight() - tw - 2, hy - th // 2)

            # Ref + value label centered in the IC body
            cx = body_rect.GetX() + body_rect.GetWidth() // 2
            cy = body_rect.GetY() + body_rect.GetHeight() // 2
            comp_nl = self.netlist.components.get(ref) if self.netlist else None
            if placed.type_id == 'OPAMP_SPICE':
                value_str = 'SIM'
            else:
                value_str = comp_nl.value if comp_nl else ''
            dc.SetTextForeground('#ffffff')
            dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD))
            rw, rh = dc.GetTextExtent(ref)
            if value_str:
                dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                vw, vh = dc.GetTextExtent(value_str)
                gap = 1
                total_h = rh + gap + vh
                dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_BOLD))
                dc.DrawText(ref, cx - rw // 2, cy - total_h // 2)
                dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.DrawText(value_str, cx - vw // 2, cy - total_h // 2 + rh + gap)
            else:
                dc.DrawText(ref, cx - rw // 2, cy - rh // 2)

        elif comp_def.pin_count == 2:
            p1 = lay.hole_xy(placed.pin_holes[1])
            p2 = lay.hole_xy(placed.pin_holes[2])
            if p1 and p2:
                if placed.type_id == 'SPST':
                    self._draw_pushbutton(dc, comp_def, placed, ref, p1, p2, selected)
                else:
                    self._draw_axial_component(dc, comp_def, placed, ref, p1, p2, selected)
        else:
            # 3-pin and 4-pin components
            _SLIDER_TYPES = frozenset({'SPDT', 'SP3T'})
            if placed.type_id in _SLIDER_TYPES:
                # See _draw_slider_switch / TO-92's comment above: axis and
                # side are derived from `flipped` + the real resolved pixel
                # spread, not from which row bank the pin landed in.
                turns = placed.flipped % 4
                primary = turns < 2
                horiz = (x_max - x_min) >= (y_max - y_min)
                self._draw_slider_switch(dc, comp_def, placed, ref,
                                         x_min, x_max, y_min, y_max, primary, horiz, selected)
                return
            elif _is_to92_type(placed.type_id):
                # Ammo-pack style TO-92: small D-shaped body elevated above holes,
                # three thin wire leads sticking out to each pin hole.
                #
                # `placed.flipped` (0-3, via PinOffset.resolve's quad_rotate)
                # decides which holes the pins occupy, but which *screen* axis
                # that produces depends on the board: normal boards map column
                # to x, but sunny-11's portrait blocks map column to y — so the
                # drawing can't infer horizontal-vs-vertical from `flipped`
                # directly. Instead it measures the real resolved pixel spread
                # (`horiz`) and only uses `flipped` to pick which of the two
                # sides along that axis the dome faces (`primary`) — turns 0/1
                # are the "primary" member of their mirror pair (0↔2, 1↔3),
                # 2/3 the other, regardless of which axis is actually active.
                turns = placed.flipped % 4
                primary = turns < 2
                cx_mid = (x_min + x_max) / 2.0
                cy_mid = (y_min + y_max) / 2.0
                body_half = 12.0   # half-width → body is 24 px wide
                r_body    = body_half
                inset     = 3.0
                step      = (2 * body_half - 2 * inset) / 2
                attach    = [-body_half + inset + i * step for i in range(3)]

                horiz = (x_max - x_min) >= (y_max - y_min)
                if horiz:
                    origin = (cx_mid, float(y_min) if primary else float(y_max))
                    shared = y_min if primary else y_max
                    pin_coords = sorted(xy[0] for xy in holes)
                    attach_pts = [cx_mid + a for a in attach]
                    dc.SetPen(wx.Pen('#888888', 3))
                    for pc, ac in zip(pin_coords, attach_pts):
                        dc.DrawLine(int(pc), shared, int(ac), int(origin[1]))
                else:
                    origin = (float(x_max) if primary else float(x_min), cy_mid)
                    shared = x_max if primary else x_min
                    pin_coords = sorted(xy[1] for xy in holes)
                    attach_pts = [cy_mid + a for a in attach]
                    dc.SetPen(wx.Pen('#888888', 3))
                    for pc, ac in zip(pin_coords, attach_pts):
                        dc.DrawLine(shared, int(pc), int(origin[0]), int(ac))

                # D-shaped body: built once in a local frame (flat edge along
                # local x, dome bulging toward local -y) then rotated into
                # place — up/right/down/left for horiz+primary / vert+primary
                # / horiz+not primary / vert+not primary respectively.
                if horiz:
                    angle = 0.0 if primary else math.pi
                else:
                    angle = math.pi / 2 if primary else 3 * math.pi / 2
                dc.SetBrush(wx.Brush(wx.Colour(comp_def.color)))
                dc.SetPen(wx.Pen('#333333', 2 if selected else 1))
                gc = _make_gc(dc)
                if gc is not None:
                    path = gc.CreatePath()
                    path.MoveToPoint(-body_half, 0)
                    path.AddLineToPoint(body_half, 0)
                    path.AddArc(0, 0, r_body, 0.0, math.pi, False)
                    path.CloseSubpath()
                    gc.PushState()
                    gc.Translate(*origin)
                    gc.Rotate(angle)
                    gc.SetBrush(gc.CreateBrush(wx.Brush(wx.Colour(comp_def.color))))
                    gc.SetPen(gc.CreatePen(
                        wx.GraphicsPenInfo(wx.Colour('#333333')).Width(2 if selected else 1)))
                    gc.DrawPath(path)
                    gc.PopState()
                else:
                    # Fallback: dc.DrawArc for SVGFileDC and other non-GC DCs
                    # (used for vector export; the interactive view always has
                    # a GC available).
                    ox, oy = origin
                    if horiz:
                        p1, p2 = (ox + body_half, oy), (ox - body_half, oy)
                    else:
                        p1, p2 = (ox, oy + body_half), (ox, oy - body_half)
                    a, b = (p1, p2) if primary else (p2, p1)
                    dc.DrawArc(int(a[0]), int(a[1]), int(b[0]), int(b[1]), int(ox), int(oy))

                # Ref label centered in the dome
                dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.SetTextForeground('#eeeeee')
                tw, th = dc.GetTextExtent(ref)
                if horiz:
                    lx = int(cx_mid) - tw // 2
                    ly = (int(origin[1] - r_body * 0.55) if primary
                          else int(origin[1] + r_body * 0.55)) - th // 2
                else:
                    ly = int(cy_mid) - th // 2
                    lx = (int(origin[0] + r_body * 0.55) if primary
                          else int(origin[0] - r_body * 0.55)) - tw // 2
                dc.DrawText(ref, lx, ly)

                # Pin name labels on the side away from the body
                dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.SetTextForeground('#222222')
                label_gap = 4
                for pin_num, hole in placed.pin_holes.items():
                    pxy = lay.hole_xy(hole)
                    if pxy is None:
                        continue
                    name = comp_def.pin_names.get(pin_num, str(pin_num))
                    ptw, pth = dc.GetTextExtent(name)
                    if horiz:
                        py_ = shared + label_gap if primary else shared - pth - label_gap
                        dc.DrawText(name, pxy[0] - ptw // 2, py_)
                    else:
                        px_ = shared - ptw - label_gap if primary else shared + label_gap
                        dc.DrawText(name, px_, pxy[1] - pth // 2)
                return
            else:
                # POT: Bourns-style trimpot — flat blue rectangle + golden side screw.
                # `placed.flipped` (0-3) cycles the screw right→bottom→left→top;
                # the body draws as a vertical rectangle when the pins actually
                # spread vertically in pixels (measured directly — column maps
                # to a different screen axis on some board layouts, e.g.
                # sunny-11's portrait blocks, so this can't be read off `flipped`
                # the way TO-92's rotation is; see PinOffset.resolve's docstring).
                turns = placed.flipped % 4
                primary = turns < 2
                horiz = (x_max - x_min) >= (y_max - y_min)
                if horiz:
                    body_rect = wx.Rect(x_min - 3, y_min - 6, x_max - x_min + 6, 12)
                    screw_cx = body_rect.GetRight() - 6 if primary else body_rect.GetLeft() + 6
                    screw_cy = (y_min + y_max) // 2
                else:
                    body_rect = wx.Rect(x_min - 6, y_min - 3, 12, y_max - y_min + 6)
                    screw_cy = body_rect.GetBottom() - 6 if primary else body_rect.GetTop() + 6
                    screw_cx = (x_min + x_max) // 2
                dc.SetBrush(wx.Brush(body_color))
                dc.SetPen(wx.Pen(border_color, 2 if selected else 1))
                dc.DrawRectangle(body_rect)

                screw_r  = 5
                dc.SetBrush(wx.Brush('#d4a520'))
                dc.SetPen(wx.Pen('#886600', 1))
                dc.DrawCircle(screw_cx, screw_cy, screw_r)
                # Screw slot (crosshair)
                dc.SetPen(wx.Pen('#553300', 1))
                dc.DrawLine(screw_cx - 3, screw_cy, screw_cx + 3, screw_cy)
                dc.DrawLine(screw_cx, screw_cy - 3, screw_cx, screw_cy + 3)

                # Pin labels (1, W, 3) on the side away from the body
                dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.SetTextForeground('#222222')
                for pin_num in sorted(placed.pin_holes):
                    hole = placed.pin_holes[pin_num]
                    pin_name = comp_def.pin_names.get(pin_num, str(pin_num))
                    xy = lay.hole_xy(hole)
                    if xy is None:
                        continue
                    tw, th = dc.GetTextExtent(pin_name)
                    if horiz:
                        dc.DrawText(pin_name, xy[0] - tw // 2, body_rect.GetBottom() + 1)
                    else:
                        dc.DrawText(pin_name, body_rect.GetRight() + 2, xy[1] - th // 2)

        # Reference label (skipped for DIP ICs and capacitors — they draw labels inside the body)
        if not comp_def.is_dip and placed.type_id != 'C':
            dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_NORMAL))
            # Pick text colour based on body luminance so it stays legible on dark bodies.
            _bc = wx.Colour(placed.led_color if placed.led_color else comp_def.color)
            _lum = 0.299 * _bc.Red() + 0.587 * _bc.Green() + 0.114 * _bc.Blue()
            dc.SetTextForeground('#ffffff' if _lum < 128 else '#222222')
            label_x = (x_min + x_max) // 2
            label_y = (y_min + y_max) // 2 - 5
            dc.DrawText(ref, label_x - dc.GetTextExtent(ref).Width // 2, label_y)

    def _draw_module_component(self, dc: wx.DC, comp_def: ComponentDef,
                               placed: PlacedComponent, ref: str,
                               selected: bool, *_ignored) -> None:
        """Render a free-floating PCB module using its stored canvas position."""
        pos = self.board.get_module_position(ref)
        if pos is None:
            return
        mx, my = pos
        self._draw_module_board_at(dc, comp_def, ref=ref, mx=mx, my=my,
                                   selected=selected, ghost=False,
                                   flipped=placed.flipped)

    def _draw_module_board_at(self, dc: wx.DC, comp_def: ComponentDef,
                               ref: str, mx: int, my: int,
                               selected: bool, ghost: bool = False,
                               flipped: bool = False) -> None:
        if comp_def.type_id == 'Raspberry_Pi_4':
            self._draw_rpi_board_at(dc, comp_def, ref, mx, my, selected, ghost, flipped)
            return
        if comp_def.type_id == 'RPi_Pico':
            self._draw_pico_board_at(dc, comp_def, ref, mx, my, selected, ghost, flipped)
            return
        self._draw_nano_board_at(dc, comp_def, ref, mx, my, selected, ghost, flipped)

    def _draw_rpi_board_at(self, dc: wx.DC, comp_def: ComponentDef,
                            ref: str, mx: int, my: int,
                            selected: bool, ghost: bool = False,
                            flipped: bool = False) -> None:
        """Draw a Raspberry Pi board.  rotation = int(flipped) % 4:
          0 = GPIO top  (landscape)     1 = GPIO right (portrait, 90° CW)
          2 = GPIO bottom (landscape)   3 = GPIO left  (portrait, 270° CW)
        (mx, my) = pin-1 canvas position in all orientations.
        """
        rot = int(flipped) % 4
        GAP   = self._body_h(comp_def)   # 8 px between the two header rows
        max_col = max((o.col_delta for o in comp_def.pin_offsets.values()), default=0)
        PAD   = MODULE_BODY_PAD          # 5 px
        HDR_H = GAP + PAD * 2           # 18 px header strip
        P     = MODULE_PIN_PITCH         # 18 px — same pitch in all orientations
        SA    = 32   # "A" side margin: left (0), bottom (1), right (2), top (3)
        SB    = 75   # "B" side margin (connectors): right (0), top (1), left (2), bottom (3)

        board_color = wx.Colour(comp_def.color)
        grey = wx.Colour('#d0d0d0')
        dark = wx.Colour('#888888')
        RPi_PIN_R = 3
        eth_s = 30;  usb_s = 20;  chip_s = 44
        group_h = usb_s + 4 + usb_s + 4 + eth_s

        # ── Per-rotation geometry ──────────────────────────────────────────
        if rot == 0:
            # GPIO TOP — col→right, gap→down, board extends downward
            ps = max_col * P
            body_x = mx - SA;  body_y = my - PAD
            body_w = ps + SA + SB;  body_h = _RPi_BOARD_H
            hdr_rx, hdr_ry, hdr_rw, hdr_rh = mx - PAD, body_y, ps + PAD*2, HDR_H

            def _pin_xy(o): return (mx + o.col_delta * P, my + (GAP if o.cross_gap else 0))

            def _label(dc_, o, name):
                px, _ = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                _, rh = dc_.GetTextExtent('M')
                if not o.cross_gap:   # outer row: label outside the board (above)
                    dc_.DrawText(name, px - tw//2, body_y - rh - 2)
                else:                 # inner row: label inside the board (below header strip)
                    dc_.DrawText(name, px - tw//2, body_y + HDR_H + 2)

            ba_y = body_y + HDR_H;  ba_h = body_h - HDR_H;  ba_cy = ba_y + ba_h // 2
            hole_positions = [(body_x+16, body_y+HDR_H//2), (body_x+body_w-53, body_y+HDR_H//2),
                              (body_x+16, body_y+body_h-10), (body_x+body_w-53, body_y+body_h-10)]
            chip_cx = body_x + (SA + ps) // 2;  chip_cy = ba_y + ba_h // 2
            gt = ba_cy - group_h // 2
            usb1_cx = usb2_cx = body_x + body_w - usb_s//2 - 3
            eth_cx  = body_x + body_w - eth_s//2 - 3
            usb1_cy = gt + usb_s//2;  usb2_cy = usb1_cy + usb_s + 4
            eth_cy  = usb2_cy + usb_s//2 + 4 + eth_s//2
            name_cx = chip_cx;  name_cy = chip_cy + chip_s//2 + 6

        elif rot == 1:
            # GPIO RIGHT — col→down, gap→left, board extends leftward; SA@top SB@bottom
            ps = max_col * P
            body_h = ps + SA + SB;  body_w = _RPi_BOARD_H
            body_x = mx + PAD - body_w;  body_y = my - SA
            hdr_rx = body_x + body_w - HDR_H;  hdr_ry = my - PAD
            hdr_rw = HDR_H;  hdr_rh = ps + PAD * 2

            def _pin_xy(o): return (mx - (GAP if o.cross_gap else 0), my + o.col_delta * P)

            def _label(dc_, o, name):
                _, py = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                if not o.cross_gap:   # outer row: label outside the board (right)
                    dc_.DrawText(name, body_x + body_w + 3, py - th//2)
                else:                 # inner row: label inside board (left of header strip)
                    dc_.DrawText(name, body_x + body_w - HDR_H - tw - 2, py - th//2)

            ba_x = body_x;  ba_w = body_w - HDR_H;  ba_cx = ba_x + ba_w // 2
            ba_cy = body_y + body_h // 2
            hole_positions = [(body_x+10, body_y+16), (body_x+body_w-HDR_H//2, body_y+16),
                              (body_x+10, body_y+body_h-53), (body_x+body_w-HDR_H//2, body_y+body_h-53)]
            chip_cx = ba_cx;  chip_cy = body_y + SA + ps // 2
            # Connectors: horizontal stack on BOTTOM edge (SB side), eth closest to SA (left)
            gl = ba_cx - group_h // 2
            usb1_cy = usb2_cy = body_y + body_h - usb_s//2 - 3
            eth_cy  = body_y + body_h - eth_s//2 - 3
            eth_cx  = gl + eth_s//2
            usb1_cx = eth_cx + eth_s//2 + 4 + usb_s//2
            usb2_cx = usb1_cx + usb_s + 4
            name_cx = ba_cx;  name_cy = chip_cy + chip_s//2 + 6

        elif rot == 2:
            # GPIO BOTTOM — col→left, gap→up, board extends upward
            ps = max_col * P
            body_x = mx - ps - SB;  body_y = my + PAD - _RPi_BOARD_H
            body_w = ps + SA + SB;  body_h = _RPi_BOARD_H
            hdr_rx = mx - ps - PAD;  hdr_ry = body_y + body_h - HDR_H
            hdr_rw = ps + PAD * 2;   hdr_rh = HDR_H

            def _pin_xy(o): return (mx - o.col_delta * P, my - (GAP if o.cross_gap else 0))

            def _label(dc_, o, name):
                px, _ = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                _, rh = dc_.GetTextExtent('M')
                if not o.cross_gap:   # outer row: label outside the board (below)
                    dc_.DrawText(name, px - tw//2, body_y + body_h + 2)
                else:                 # inner row: label inside board (above header strip)
                    dc_.DrawText(name, px - tw//2, body_y + body_h - HDR_H - rh - 2)

            ba_y = body_y;  ba_h = body_h - HDR_H;  ba_cy = ba_y + ba_h // 2
            hole_positions = [(body_x+53, body_y+10), (body_x+body_w-16, body_y+10),
                              (body_x+53, body_y+body_h-HDR_H//2), (body_x+body_w-16, body_y+body_h-HDR_H//2)]
            chip_cx = body_x + (SB + ps) // 2;  chip_cy = ba_y + ba_h // 2
            gt = ba_cy - group_h // 2
            usb1_cx = usb2_cx = body_x + usb_s//2 + 3
            eth_cx  = body_x + eth_s//2 + 3
            eth_cy  = gt + eth_s//2
            usb2_cy = gt + eth_s + 4 + usb_s//2
            usb1_cy = usb2_cy + usb_s + 4
            name_cx = chip_cx;  name_cy = chip_cy - chip_s//2 - 30

        else:  # rot == 3
            # GPIO LEFT — col→up, gap→right, board extends rightward; SA@bottom SB@top
            ps = max_col * P
            body_h = ps + SA + SB;  body_w = _RPi_BOARD_H
            body_x = mx - PAD;  body_y = my + SA - body_h
            hdr_rx = body_x;  hdr_ry = my - ps - PAD
            hdr_rw = HDR_H;  hdr_rh = ps + PAD * 2

            def _pin_xy(o): return (mx + (GAP if o.cross_gap else 0), my - o.col_delta * P)

            def _label(dc_, o, name):
                _, py = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                if not o.cross_gap:   # outer row: label outside the board (left)
                    dc_.DrawText(name, body_x - tw - 3, py - th//2)
                else:                 # inner row: label inside board (right of header strip)
                    dc_.DrawText(name, body_x + HDR_H + 2, py - th//2)

            ba_x = body_x + HDR_H;  ba_w = body_w - HDR_H;  ba_cx = ba_x + ba_w // 2
            ba_cy = body_y + body_h // 2
            hole_positions = [(body_x+HDR_H//2, body_y+53), (body_x+body_w-10, body_y+53),
                              (body_x+HDR_H//2, body_y+body_h-16), (body_x+body_w-10, body_y+body_h-16)]
            chip_cx = ba_cx;  chip_cy = body_y + SB + ps // 2
            # Connectors: horizontal stack on TOP edge (SB side), eth rightmost (closest to GPIO reading right→left)
            gl = ba_cx - group_h // 2
            usb1_cy = usb2_cy = body_y + usb_s//2 + 3
            eth_cy  = body_y + eth_s//2 + 3
            usb1_cx = gl + usb_s//2
            usb2_cx = usb1_cx + usb_s + 4
            eth_cx  = usb2_cx + usb_s//2 + 4 + eth_s//2
            name_cx = ba_cx;  name_cy = chip_cy - chip_s//2 - 30

        # ── Ghost ─────────────────────────────────────────────────────────
        if ghost:
            r, g, b = board_color.Red(), board_color.Green(), board_color.Blue()
            gfill = wx.Colour(min(255, r+70), min(255, g+70), min(255, b+70))
            dc.SetBrush(wx.Brush(gfill))
            dc.SetPen(wx.Pen(wx.Colour('#888888'), 1, wx.PENSTYLE_DOT))
            dc.DrawRoundedRectangle(body_x, body_y, body_w, body_h, 4)
            dc.SetBrush(wx.Brush(wx.Colour('#555555')))
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.DrawRectangle(hdr_rx, hdr_ry, hdr_rw, hdr_rh)
            dc.SetBrush(wx.Brush(wx.Colour('#aaaaaa')))
            dc.SetPen(wx.Pen(wx.Colour('#777777'), 1))
            for pin_num, offset in comp_def.pin_offsets.items():
                px, py = _pin_xy(offset)
                if pin_num == 1:
                    dc.DrawRectangle(px - RPi_PIN_R, py - RPi_PIN_R, RPi_PIN_R*2, RPi_PIN_R*2)
                else:
                    dc.DrawCircle(px, py, RPi_PIN_R)
            return

        # ── Selection halo ────────────────────────────────────────────────
        if selected:
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen('#00ccff', 3))
            dc.DrawRoundedRectangle(body_x - 4, body_y - 4, body_w + 8, body_h + 8, 6)

        # ── PCB body ──────────────────────────────────────────────────────
        dc.SetBrush(wx.Brush(board_color))
        dc.SetPen(wx.Pen(wx.Colour('#1a1a1a'), 1))
        dc.DrawRoundedRectangle(body_x, body_y, body_w, body_h, 4)

        # ── Black header plastic ───────────────────────────────────────────
        dc.SetBrush(wx.Brush(wx.Colour('#1c1c1c')))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(hdr_rx, hdr_ry, hdr_rw, hdr_rh)

        # ── Mounting holes ────────────────────────────────────────────────
        for hx, hy in hole_positions:
            dc.SetBrush(wx.Brush(wx.Colour('#c8a800')))
            dc.SetPen(wx.Pen(wx.Colour('#8a7200'), 1))
            dc.DrawCircle(hx, hy, 7)
            dc.SetBrush(wx.Brush(wx.Colour('#2a4030')))
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.DrawCircle(hx, hy, 4)

        # ── Processor square ──────────────────────────────────────────────
        dc.SetBrush(wx.Brush(grey))
        dc.SetPen(wx.Pen(dark, 1))
        dc.DrawRectangle(chip_cx - chip_s//2, chip_cy - chip_s//2, chip_s, chip_s)

        # ── Connectors (ethernet + 2× USB) ────────────────────────────────
        dc.SetBrush(wx.Brush(grey))
        dc.SetPen(wx.Pen(dark, 1))
        dc.DrawRectangle(eth_cx  - eth_s//2, eth_cy  - eth_s//2, eth_s,  eth_s)
        dc.DrawRectangle(usb1_cx - usb_s//2, usb1_cy - usb_s//2, usb_s,  usb_s)
        dc.DrawRectangle(usb2_cx - usb_s//2, usb2_cy - usb_s//2, usb_s,  usb_s)

        # ── Pin pads ──────────────────────────────────────────────────────
        dc.SetBrush(wx.Brush(wx.Colour('#c8c8c8')))
        dc.SetPen(wx.Pen(wx.Colour('#888888'), 1))
        for pin_num, offset in comp_def.pin_offsets.items():
            px, py = _pin_xy(offset)
            if pin_num == 1:
                dc.DrawRectangle(px - RPi_PIN_R, py - RPi_PIN_R, RPi_PIN_R*2, RPi_PIN_R*2)
            else:
                dc.DrawCircle(px, py, RPi_PIN_R)

        # ── Pin labels ────────────────────────────────────────────────────
        dc.SetFont(wx.Font(4, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
        dc.SetTextForeground('#1a1a1a')
        pin_name_map = RPi_PIN_NAMES_LONG if self._rpi_long_labels else comp_def.pin_names
        for pin_num, offset in comp_def.pin_offsets.items():
            _label(dc, offset, pin_name_map.get(pin_num, str(pin_num)))

        # ── Board name + ref ──────────────────────────────────────────────
        r2, g2, b2 = board_color.Red(), board_color.Green(), board_color.Blue()
        luma = 0.299*r2 + 0.587*g2 + 0.114*b2
        dc.SetTextForeground('#ffffff' if luma < 160 else '#222222')
        dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
        dname = comp_def.display_name
        nw, nh = dc.GetTextExtent(dname)
        dc.DrawText(dname, name_cx - nw//2, name_cy)
        if ref:
            dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
            rw, rh = dc.GetTextExtent(ref)
            dc.DrawText(ref, name_cx - rw//2, name_cy + nh + 2)
    
    def _draw_pico_board_at(self, dc: wx.DC, comp_def: ComponentDef,
                             ref: str, mx: int, my: int,
                             selected: bool, ghost: bool = False,
                             flipped: bool = False) -> None:
        rot      = int(flipped) % 4
        bh       = self._body_h(comp_def)
        max_col  = max((o.col_delta for o in comp_def.pin_offsets.values()), default=0)
        P        = MODULE_PIN_PITCH
        PAD      = MODULE_BODY_PAD
        HH       = MODULE_HEADER_H
        PIN_R    = MODULE_PIN_R
        board_color  = wx.Colour(comp_def.color)
        border_color = wx.Colour('#1a1a1a')
        pad_color    = wx.Colour('#e0b030') # Signature Pico gold pads
        r, g, b  = board_color.Red(), board_color.Green(), board_color.Blue()

        ps = max_col * P
        USB_SHORT = 22

        if rot == 0:
            body_x = mx - PAD;       body_y = my - PAD
            body_w = ps + PAD * 2;   body_h = bh + PAD * 2
            hdr1 = (body_x + 1, body_y,              body_w - 2, HH)
            hdr2 = (body_x + 1, body_y + body_h - HH, body_w - 2, HH)
            def _pin_xy(o): return mx + o.col_delta * P, my + (bh if o.cross_gap else 0)
            usb_rect = (body_x - 12, body_y + (body_h - USB_SHORT) // 2, 16, USB_SHORT)
        elif rot == 1:
            body_x = mx - bh - PAD;  body_y = my - PAD
            body_w = bh + PAD * 2;   body_h = ps + PAD * 2
            hdr1 = (body_x + body_w - HH, body_y + 1, HH, body_h - 2)
            hdr2 = (body_x,               body_y + 1, HH, body_h - 2)
            def _pin_xy(o): return mx - (bh if o.cross_gap else 0), my + o.col_delta * P
            usb_rect = (body_x + (body_w - USB_SHORT) // 2, body_y - 12, USB_SHORT, 16)
        elif rot == 2:
            body_x = mx - ps - PAD;  body_y = my - bh - PAD
            body_w = ps + PAD * 2;   body_h = bh + PAD * 2
            hdr1 = (body_x + 1, body_y + body_h - HH, body_w - 2, HH)
            hdr2 = (body_x + 1, body_y,               body_w - 2, HH)
            def _pin_xy(o): return mx - o.col_delta * P, my - (bh if o.cross_gap else 0)
            usb_rect = (body_x + body_w - 4, body_y + (body_h - USB_SHORT) // 2, 16, USB_SHORT)
        else:  # rot == 3
            body_x = mx - PAD;        body_y = my - ps - PAD
            body_w = bh + PAD * 2;    body_h = ps + PAD * 2
            hdr1 = (body_x,               body_y + 1, HH, body_h - 2)
            hdr2 = (body_x + body_w - HH, body_y + 1, HH, body_h - 2)
            def _pin_xy(o): return mx + (bh if o.cross_gap else 0), my - o.col_delta * P
            usb_rect = (body_x + (body_w - USB_SHORT) // 2, body_y + body_h - 4, USB_SHORT, 16)

        inner_cx, inner_cy = body_x + body_w // 2, body_y + body_h // 2
        landscape = rot in (0, 2)

        if ghost:
            gfill = wx.Colour(min(255, r+70), min(255, g+70), min(255, b+70))
            dc.SetBrush(wx.Brush(gfill))
            dc.SetPen(wx.Pen(wx.Colour('#888888'), 1, wx.PENSTYLE_DOT))
            dc.DrawRoundedRectangle(body_x, body_y, body_w, body_h, 3)
            dc.SetBrush(wx.Brush(wx.Colour('#555555')))
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.DrawRectangle(*hdr1)
            dc.DrawRectangle(*hdr2)
            return

        if selected:
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen('#00ccff', 3))
            dc.DrawRoundedRectangle(body_x - 4, body_y - 4, body_w + 8, body_h + 8, 6)

        # PCB body
        dc.SetBrush(wx.Brush(board_color))
        dc.SetPen(wx.Pen(border_color, 1))
        dc.DrawRoundedRectangle(body_x, body_y, body_w, body_h, 3)

        # USB
        dc.SetBrush(wx.Brush(wx.Colour('#d8d8d8')))
        dc.SetPen(wx.Pen(wx.Colour('#aaaaaa'), 1))
        dc.DrawRectangle(*usb_rect)

        # Header strips
        dc.SetBrush(wx.Brush(wx.Colour('#1c1c1c')))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(*hdr1)
        dc.DrawRectangle(*hdr2)

        # Hardware Details (RP2040, BOOTSEL, Shield)
        chip_s = 20
        dc.SetBrush(wx.Brush(wx.Colour('#111111')))
        dc.SetPen(wx.Pen(wx.Colour('#444444'), 1))
        dc.DrawRectangle(inner_cx - chip_s//2, inner_cy - chip_s//2, chip_s, chip_s)

        btn_s = 10
        boff = (ps // 2) - 25
        if rot == 0:   bx, by = inner_cx - boff, inner_cy
        elif rot == 1: bx, by = inner_cx, inner_cy - boff
        elif rot == 2: bx, by = inner_cx + boff, inner_cy
        else:          bx, by = inner_cx, inner_cy + boff
        dc.SetBrush(wx.Brush(wx.Colour('#f0f0f0')))
        dc.SetPen(wx.Pen(wx.Colour('#aaaaaa'), 1))
        dc.DrawRectangle(bx - btn_s//2, by - btn_s//2, btn_s, btn_s)

        shield_w, shield_h = 24, 24
        soff = (ps // 2) - 15
        if rot == 0:   sx, sy = inner_cx + soff, inner_cy
        elif rot == 1: sx, sy = inner_cx, inner_cy + soff
        elif rot == 2: sx, sy = inner_cx - soff, inner_cy
        else:          sx, sy = inner_cx, inner_cy - soff
        dc.SetBrush(wx.Brush(wx.Colour('#c0c0c0')))
        dc.SetPen(wx.Pen(wx.Colour('#999999'), 1))
        dc.DrawRectangle(sx - shield_w//2, sy - shield_h//2, shield_w, shield_h)

        # Ground pins list map (squares)
        gnd_pins = {3, 8, 13, 18, 23, 28, 33, 38}
        
        dc.SetBrush(wx.Brush(pad_color))
        dc.SetPen(wx.Pen(wx.Colour('#b8860b'), 1))
        for pin_num, offset in comp_def.pin_offsets.items():
            px, py = _pin_xy(offset)
            if pin_num in gnd_pins: 
                dc.DrawRectangle(px - PIN_R, py - PIN_R, PIN_R*2, PIN_R*2)
            else:            
                dc.DrawCircle(px, py, PIN_R)

        # Pin labels (Rotated 90 degrees to prevent overlapping names)
        txt_color = wx.Colour('#ffffff')
        gc_lbl = _make_gc(dc)
        if gc_lbl is not None:
            _font_lbl = wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
            gc_lbl.SetFont(gc_lbl.CreateFont(_font_lbl, txt_color))
            for pin_num, offset in comp_def.pin_offsets.items():
                px, py = _pin_xy(offset)
                name = comp_def.pin_names.get(pin_num, str(pin_num))
                tw, th = gc_lbl.GetTextExtent(name)
                gc_lbl.PushState()
                if rot == 0:
                    if not offset.cross_gap:
                        gc_lbl.Translate(float(px), float(py) + HH + 2)
                        gc_lbl.Rotate(math.pi / 2)
                        gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                    else:
                        gc_lbl.Translate(float(px), float(py) - HH - 2)
                        gc_lbl.Rotate(-math.pi / 2)
                        gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                elif rot == 1:
                    if not offset.cross_gap:
                        gc_lbl.Translate(float(px) - HH - 2, float(py))
                        gc_lbl.DrawText(name, -float(tw), -float(th) / 2)
                    else:
                        gc_lbl.Translate(float(px) + HH + 2, float(py))
                        gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                elif rot == 2:
                    if not offset.cross_gap:
                        gc_lbl.Translate(float(px), float(py) - HH - 2)
                        gc_lbl.Rotate(-math.pi / 2)
                        gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                    else:
                        gc_lbl.Translate(float(px), float(py) + HH + 2)
                        gc_lbl.Rotate(math.pi / 2)
                        gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                else:
                    if not offset.cross_gap:
                        gc_lbl.Translate(float(px) + HH + 2, float(py))
                        gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                    else:
                        gc_lbl.Translate(float(px) - HH - 2, float(py))
                        gc_lbl.DrawText(name, -float(tw), -float(th) / 2)
                gc_lbl.PopState()
        else:
            dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
            dc.SetTextForeground(txt_color)
            for pin_num, offset in comp_def.pin_offsets.items():
                px, py = _pin_xy(offset)
                name = comp_def.pin_names.get(pin_num, str(pin_num))
                tw, th = dc.GetTextExtent(name)
                if rot == 0:
                    if not offset.cross_gap: dc.DrawText(name, px - tw//2, py + HH + 2)
                    else:                    dc.DrawText(name, px - tw//2, py - HH - th - 2)
                elif rot == 1:
                    if not offset.cross_gap: dc.DrawText(name, px - HH - tw - 2, py - th//2)
                    else:                    dc.DrawText(name, px + HH + 2, py - th//2)
                elif rot == 2:
                    if not offset.cross_gap: dc.DrawText(name, px - tw//2, py - HH - th - 2)
                    else:                    dc.DrawText(name, px - tw//2, py + HH + 2)
                else:
                    if not offset.cross_gap: dc.DrawText(name, px + HH + 2, py - th//2)
                    else:                    dc.DrawText(name, px - HH - tw - 2, py - th//2)

        # Board name + ref
        dc.SetTextForeground(wx.Colour('#ffffff'))
        dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
        dname = comp_def.display_name
        nw, nh = dc.GetTextExtent(dname)
        
        if landscape:
            lbl_cy = inner_cy - chip_s//2 - nh - 4
            dc.DrawText(dname, inner_cx - nw//2, lbl_cy)
            if ref:
                dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
                rw, rh = dc.GetTextExtent(ref)
                dc.DrawText(ref, inner_cx - rw//2, lbl_cy + nh + 2)
        else:
            lbl_cx = inner_cx - chip_s//2 - nh - 4
            gc_nm = _make_gc(dc)
            if gc_nm is not None:
                gc_nm.SetFont(gc_nm.CreateFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD), wx.Colour('#ffffff')))
                gc_nm.PushState()
                gc_nm.Translate(lbl_cx, inner_cy)
                angle = math.pi / 2 if rot == 1 else -math.pi / 2
                gc_nm.Rotate(angle)
                gc_nm.DrawText(dname, -nw / 2, -nh / 2)
                if ref:
                    gc_nm.SetFont(gc_nm.CreateFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL), wx.Colour('#ffffff')))
                    rw, rh = dc.GetTextExtent(ref)
                    gc_nm.DrawText(ref, -rw / 2, nh / 2 + 2)
                gc_nm.PopState()

    def _draw_nano_board_at(self, dc: wx.DC, comp_def: ComponentDef,
                             ref: str, mx: int, my: int,
                             selected: bool, ghost: bool = False,
                             flipped: bool = False) -> None:
        """Draw a free-floating PCB module (Arduino Nano / Uno / Teensy …).

        rotation = int(flipped) % 4:
          0 = header top+bottom, board extends right  (landscape, USB/conn on left)
          1 = header left+right, board extends down   (portrait 90° CW,  conn on top)
          2 = header top+bottom, board extends left   (landscape 180°,   conn on right)
          3 = header left+right, board extends up     (portrait 270° CW, conn on bottom)
        (mx, my) = pin-1 canvas position in all orientations.
        """
        rot      = int(flipped) % 4
        bh       = self._body_h(comp_def)   # inner gap between the two header rows (px)
        max_col  = max((o.col_delta for o in comp_def.pin_offsets.values()), default=0)
        P        = MODULE_PIN_PITCH
        PAD      = MODULE_BODY_PAD
        HH       = MODULE_HEADER_H
        PIN_R    = MODULE_PIN_R
        LG       = MODULE_LABEL_GAP
        board_color  = wx.Colour(comp_def.color)
        border_color = wx.Colour('#1a1a1a')
        pad_color    = wx.Colour('#c8c8c8')
        r, g, b  = board_color.Red(), board_color.Green(), board_color.Blue()
        is_nano  = comp_def.type_id == 'Arduino_Nano'

        # ── Per-rotation geometry ──────────────────────────────────────────
        ps = max_col * P   # pin span in the long direction

        # USB connector short dimension: narrower than the full board short side.
        # Centered on the board's short axis; protrudes 12 px, overlaps 4 px.
        USB_SHORT = 22   # px — short side of the USB rectangle

        if rot == 0:
            # Landscape: outer row top, inner row bottom; board extends right.
            # USB connector is on the col-max / D13 end (RIGHT side).
            body_x = mx - PAD;       body_y = my - PAD
            body_w = ps + PAD * 2;   body_h = bh + PAD * 2
            hdr1 = (body_x + 1, body_y,              body_w - 2, HH)   # top (outer)
            hdr2 = (body_x + 1, body_y + body_h - HH, body_w - 2, HH) # bottom (inner)
            silk1 = (body_x+2, body_y+HH,          body_x+body_w-2, body_y+HH)
            silk2 = (body_x+2, body_y+body_h-HH,   body_x+body_w-2, body_y+body_h-HH)

            def _pin_xy(o):
                return mx + o.col_delta * P, my + (bh if o.cross_gap else 0)

            def _label(dc_, o, name):
                px, py = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                if not o.cross_gap:  # outer / top: label above board
                    dc_.DrawText(name, px - tw//2, body_y - th - 2)
                else:                # inner / bottom: label below
                    dc_.DrawText(name, px - tw//2, py + PIN_R + LG)

            inner_cx = body_x + body_w // 2
            inner_cy = body_y + body_h // 2
            text_cx  = inner_cx
            text_cy  = inner_cy
            # USB protrudes RIGHT (D13 / col-max end)
            _uy = body_y + (body_h - USB_SHORT) // 2
            usb_rect = (body_x + body_w - 4, _uy, 16, USB_SHORT)

        elif rot == 1:
            # Portrait 90° CW: outer row right, inner row left; board extends down.
            # USB connector is on the col-max / D13 end (BOTTOM side).
            body_x = mx - bh - PAD;  body_y = my - PAD
            body_w = bh + PAD * 2;   body_h = ps + PAD * 2
            hdr1 = (body_x + body_w - HH, body_y + 1, HH, body_h - 2)  # right (outer)
            hdr2 = (body_x,               body_y + 1, HH, body_h - 2)  # left  (inner)
            silk1 = (body_x+body_w-HH, body_y+2, body_x+body_w-HH, body_y+body_h-2)
            silk2 = (body_x+HH,        body_y+2, body_x+HH,        body_y+body_h-2)

            def _pin_xy(o):
                return mx - (bh if o.cross_gap else 0), my + o.col_delta * P

            def _label(dc_, o, name):
                px, py = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                if not o.cross_gap:  # outer / right: label right of board
                    dc_.DrawText(name, body_x + body_w + 2, py - th//2)
                else:                # inner / left: label left of inner strip (outside board)
                    dc_.DrawText(name, body_x - tw - 2, py - th//2)

            inner_cx = body_x + body_w // 2
            inner_cy = body_y + body_h // 2
            text_cx  = inner_cx
            text_cy  = inner_cy
            # USB protrudes DOWN (D13 / col-max end)
            _ux = body_x + (body_w - USB_SHORT) // 2
            usb_rect = (_ux, body_y + body_h - 4, USB_SHORT, 16)

        elif rot == 2:
            # Landscape 180°: outer row bottom, inner row top; board extends left.
            # USB connector is on the col-max / D13 end (LEFT side, since cols go left).
            body_x = mx - ps - PAD;  body_y = my - bh - PAD
            body_w = ps + PAD * 2;   body_h = bh + PAD * 2
            hdr1 = (body_x + 1, body_y + body_h - HH, body_w - 2, HH) # bottom (outer)
            hdr2 = (body_x + 1, body_y,               body_w - 2, HH) # top    (inner)
            silk1 = (body_x+2, body_y+body_h-HH,   body_x+body_w-2, body_y+body_h-HH)
            silk2 = (body_x+2, body_y+HH,          body_x+body_w-2, body_y+HH)

            def _pin_xy(o):
                return mx - o.col_delta * P, my - (bh if o.cross_gap else 0)

            def _label(dc_, o, name):
                px, py = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                if not o.cross_gap:  # outer / bottom: label below board
                    dc_.DrawText(name, px - tw//2, py + PIN_R + LG)
                else:                # inner / top: label above board
                    dc_.DrawText(name, px - tw//2, body_y - th - 2)

            inner_cx = body_x + body_w // 2
            inner_cy = body_y + body_h // 2
            text_cx  = inner_cx
            text_cy  = inner_cy
            # USB protrudes LEFT (D13 / col-max end, since rot==2 cols go left)
            _uy = body_y + (body_h - USB_SHORT) // 2
            usb_rect = (body_x - 12, _uy, 16, USB_SHORT)

        else:  # rot == 3
            # Portrait 270° CW: outer row left, inner row right; board extends up.
            # USB connector is on the col-max / D13 end (TOP side, since cols go up).
            body_x = mx - PAD;        body_y = my - ps - PAD
            body_w = bh + PAD * 2;    body_h = ps + PAD * 2
            hdr1 = (body_x,               body_y + 1, HH, body_h - 2)  # left  (outer)
            hdr2 = (body_x + body_w - HH, body_y + 1, HH, body_h - 2)  # right (inner)
            silk1 = (body_x+HH,        body_y+2, body_x+HH,        body_y+body_h-2)
            silk2 = (body_x+body_w-HH, body_y+2, body_x+body_w-HH, body_y+body_h-2)

            def _pin_xy(o):
                return mx + (bh if o.cross_gap else 0), my - o.col_delta * P

            def _label(dc_, o, name):
                px, py = _pin_xy(o)
                tw, th = dc_.GetTextExtent(name)
                if not o.cross_gap:  # outer / left: label left of board
                    dc_.DrawText(name, body_x - tw - 2, py - th//2)
                else:                # inner / right: label right of inner strip (outside board)
                    dc_.DrawText(name, body_x + body_w + 2, py - th//2)

            inner_cx = body_x + body_w // 2
            inner_cy = body_y + body_h // 2
            text_cx  = inner_cx
            text_cy  = inner_cy
            # USB protrudes UP (D13 / col-max end, since rot==3 cols go up)
            _ux = body_x + (body_w - USB_SHORT) // 2
            usb_rect = (_ux, body_y - 12, USB_SHORT, 16)

        landscape = rot in (0, 2)

        # ── Ghost mode ───────────────────────────────────────────────────
        if ghost:
            gfill = wx.Colour(min(255, r+70), min(255, g+70), min(255, b+70))
            dc.SetBrush(wx.Brush(gfill))
            dc.SetPen(wx.Pen(wx.Colour('#888888'), 1, wx.PENSTYLE_DOT))
            dc.DrawRoundedRectangle(body_x, body_y, body_w, body_h, 3)
            dc.SetBrush(wx.Brush(wx.Colour('#555555')))
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.DrawRectangle(*hdr1)
            dc.DrawRectangle(*hdr2)
            dc.SetBrush(wx.Brush(wx.Colour('#aaaaaa')))
            dc.SetPen(wx.Pen(wx.Colour('#777777'), 1))
            for pin_num, offset in comp_def.pin_offsets.items():
                px, py = _pin_xy(offset)
                if pin_num == 1:
                    dc.DrawRectangle(px - PIN_R, py - PIN_R, PIN_R*2, PIN_R*2)
                else:
                    dc.DrawCircle(px, py, PIN_R)
            if landscape:
                dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.SetTextForeground('#555555')
                for pin_num, offset in comp_def.pin_offsets.items():
                    _label(dc, offset, comp_def.pin_names.get(pin_num, str(pin_num)))
            return

        # ── Selection halo ────────────────────────────────────────────────
        if selected:
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen('#00ccff', 3))
            dc.DrawRoundedRectangle(body_x - 4, body_y - 4, body_w + 8, body_h + 8, 6)

        # ── PCB body ──────────────────────────────────────────────────────
        dc.SetBrush(wx.Brush(board_color))
        dc.SetPen(wx.Pen(border_color, 1))
        dc.DrawRoundedRectangle(body_x, body_y, body_w, body_h, 3)

        # ── USB / connector block (protrudes from the pin-1 end) ──────────
        if is_nano:
            dc.SetBrush(wx.Brush(wx.Colour('#d8d8d8')))
            dc.SetPen(wx.Pen(wx.Colour('#aaaaaa'), 1))
            dc.DrawRectangle(*usb_rect)

        # ── Black header strips ───────────────────────────────────────────
        dc.SetBrush(wx.Brush(wx.Colour('#1c1c1c')))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(*hdr1)
        dc.DrawRectangle(*hdr2)

        # ── Silkscreen lines (depth accent inside each strip) ─────────────
        silk_c = wx.Colour(min(255, r+60), min(255, g+60), min(255, b+60))
        dc.SetPen(wx.Pen(silk_c, 1))
        dc.DrawLine(*silk1)
        dc.DrawLine(*silk2)

        # ── ATmega / SoC chip — diamond in the inner area ────────────────
        if is_nano:
            chip_r = 14
            dc.SetBrush(wx.Brush(wx.Colour('#111111')))
            dc.SetPen(wx.Pen(wx.Colour('#444444'), 1))
            dc.DrawPolygon([
                wx.Point(inner_cx,          inner_cy - chip_r),
                wx.Point(inner_cx + chip_r, inner_cy),
                wx.Point(inner_cx,          inner_cy + chip_r),
                wx.Point(inner_cx - chip_r, inner_cy),
            ])

        # ── Header pads ───────────────────────────────────────────────────
        dc.SetBrush(wx.Brush(pad_color))
        dc.SetPen(wx.Pen(wx.Colour('#888888'), 1))
        for pin_num, offset in comp_def.pin_offsets.items():
            px, py = _pin_xy(offset)
            if pin_num == 1:
                dc.DrawRectangle(px - PIN_R, py - PIN_R, PIN_R*2, PIN_R*2)
            else:
                dc.DrawCircle(px, py, PIN_R)

        # ── Pin labels ────────────────────────────────────────────────────────
        # Arduino Uno: basic labels always; toggle switches to extended (SPI/I2C/~).
        # Other modules: always basic. Portrait: horizontal text via _label.
        # Landscape Uno extended: rotated 90° via GC so adjacent labels don't overlap.
        if comp_def.type_id == 'Arduino_Uno':
            _name_map = ARDUINO_UNO_FN_NAMES if self._dip_fn_labels else comp_def.pin_names
        else:
            _name_map = comp_def.pin_names

        if landscape and self._dip_fn_labels and comp_def.type_id == 'Arduino_Uno':
            # 90° rotated labels: each label is ~6 px wide (font height) in x,
            # so they never overlap on the 18 px pin pitch.
            # +π/2 = text goes upward (outer strip above board for rot 0, inner above for rot 2)
            # -π/2 = text goes downward (inner strip below board for rot 0, outer below for rot 2)
            gc_lbl = _make_gc(dc)
            if gc_lbl is not None:
                _font_lbl = wx.Font(4, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                    wx.FONTWEIGHT_NORMAL)
                gc_lbl.SetFont(gc_lbl.CreateFont(_font_lbl, wx.Colour('#1a1a1a')))
                for pin_num, offset in comp_def.pin_offsets.items():
                    px, _ = _pin_xy(offset)
                    name = _name_map.get(pin_num, str(pin_num))
                    _, th = gc_lbl.GetTextExtent(name)
                    gc_lbl.PushState()
                    outer = not offset.cross_gap
                    above_board = (outer and rot == 0) or (not outer and rot == 2)
                    if above_board:
                        gc_lbl.Translate(float(px), float(body_y) - LG)
                        gc_lbl.Rotate(-math.pi / 2)
                    else:
                        gc_lbl.Translate(float(px), float(body_y + body_h) + LG)
                        gc_lbl.Rotate(math.pi / 2)
                    gc_lbl.DrawText(name, 0.0, -float(th) / 2)
                    gc_lbl.PopState()
            # else: skip rotated labels on DCs that don't support GraphicsContext
        else:
            # Horizontal labels — works for basic landscape and all portrait rotations
            dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_NORMAL))
            dc.SetTextForeground('#1a1a1a')
            for pin_num, offset in comp_def.pin_offsets.items():
                _label(dc, offset, _name_map.get(pin_num, str(pin_num)))

        # ── Board name + ref ──────────────────────────────────────────────
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        dname = comp_def.display_name
        # Arduino Uno defers its label to the extras block (the chip is drawn
        # after this section and would cover the text otherwise).
        if comp_def.type_id != 'Arduino_Uno':
            txt_color = wx.Colour('#ffffff' if luma < 160 else '#222222')
            if not landscape:
                # Portrait: the inner area is too narrow for horizontal text — rotate 90°.
                # rot==1 cols go down → label reads top-to-bottom (+90°, i.e. π/2).
                # rot==3 cols go up   → label reads bottom-to-top (-90°, i.e. -π/2).
                # Offset ps//4 px toward USB end (col-max) to sit between diamond and USB.
                angle  = math.pi / 2 if rot == 1 else -math.pi / 2
                lbl_cy = float(text_cy) + (ps // 4) * (1 if rot == 1 else -1)
                gc_nm = _make_gc(dc)
                if gc_nm is not None:
                    _fn = wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
                    _fr = wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL)
                    gc_nm.SetFont(gc_nm.CreateFont(_fn, txt_color))
                    nw, nh = gc_nm.GetTextExtent(dname)
                    if ref:
                        gc_nm.SetFont(gc_nm.CreateFont(_fr, txt_color))
                        rw, rh = gc_nm.GetTextExtent(ref)
                        gap = 2
                        total = nw + gap + rw
                        gc_nm.SetFont(gc_nm.CreateFont(_fn, txt_color))
                        gc_nm.PushState()
                        gc_nm.Translate(float(text_cx), lbl_cy)
                        gc_nm.Rotate(angle)
                        gc_nm.DrawText(dname, -total / 2, -nh / 2)
                        gc_nm.PopState()
                        gc_nm.SetFont(gc_nm.CreateFont(_fr, txt_color))
                        gc_nm.PushState()
                        gc_nm.Translate(float(text_cx), lbl_cy)
                        gc_nm.Rotate(angle)
                        gc_nm.DrawText(ref, -total / 2 + nw + gap, -rh / 2)
                        gc_nm.PopState()
                    else:
                        gc_nm.PushState()
                        gc_nm.Translate(float(text_cx), lbl_cy)
                        gc_nm.Rotate(angle)
                        gc_nm.DrawText(dname, -nw / 2, -nh / 2)
                        gc_nm.PopState()
                # else: skip rotated name on DCs that don't support GraphicsContext
            else:
                dc.SetTextForeground(txt_color)
                dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_BOLD))
                nw, nh = dc.GetTextExtent(dname)
                # Nano: shift label between diamond and USB port (toward col-max end).
                # rot==0 USB is right (+x), rot==2 USB is left (−x).
                nano_x_off = (ps // 4) * (1 if rot == 0 else -1) if is_nano else 0
                lbl_cy = text_cy
                lbl_cx = text_cx + nano_x_off

                if ref:
                    dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                       wx.FONTWEIGHT_NORMAL))
                    rw, rh = dc.GetTextExtent(ref)
                    gap = 2
                    total_h = nh + gap + rh
                    dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                       wx.FONTWEIGHT_BOLD))
                    dc.DrawText(dname, lbl_cx - nw//2, lbl_cy - total_h//2)
                    dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                       wx.FONTWEIGHT_NORMAL))
                    dc.DrawText(ref,   lbl_cx - rw//2, lbl_cy - total_h//2 + nh + gap)
                else:
                    dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                       wx.FONTWEIGHT_BOLD))
                    dc.DrawText(dname, lbl_cx - nw//2, lbl_cy - nh//2)

        # ── Arduino Uno extras: split strips + ATmega + USB + barrel jack ──
        if comp_def.type_id == 'Arduino_Uno':
            HALF = P // 2

            # Erase gaps in the inner header strip (new layout: cols 0-2 empty,
            # col 11 empty between VIN at col 10 and A0 at col 12).
            dc.SetBrush(wx.Brush(board_color))
            dc.SetPen(wx.Pen(board_color, 1))
            if rot == 0:   # inner strip at bottom; cols go right
                # Left buffer: cols 0-2 have no inner pins
                dc.DrawRectangle(body_x, body_y + body_h - HH - 1,
                                 PAD + 3*P - HALF, HH + 2)
                # Gap at col 11 (between VIN col 10 and A0 col 12)
                dc.DrawRectangle(mx + 10*P + HALF, body_y + body_h - HH - 1,
                                 P, HH + 2)
            elif rot == 1: # inner strip on left; cols go down
                # Left buffer: cols 0-2 have no inner pins
                dc.DrawRectangle(body_x - 1, body_y,
                                 HH + 2, PAD + 3*P - HALF)
                # Gap at col 11
                dc.DrawRectangle(body_x - 1, my + 10*P + HALF,
                                 HH + 2, P)
            elif rot == 2: # inner strip at top; cols go left
                # Left buffer: cols 0-2 are on the right side (col 0 = mx)
                dc.DrawRectangle(mx - 3*P + HALF, body_y - 1,
                                 PAD + 3*P - HALF, HH + 2)
                # Gap at col 11
                dc.DrawRectangle(mx - 12*P + HALF, body_y - 1,
                                 P, HH + 2)
            else:          # inner strip on right; cols go up
                # Left buffer: cols 0-2 are at the bottom (col 0 = my)
                dc.DrawRectangle(body_x + body_w - HH - 1, my - 3*P + HALF,
                                 HH + 2, PAD + 3*P - HALF)
                # Gap at col 11
                dc.DrawRectangle(body_x + body_w - HH - 1, my - 12*P + HALF,
                                 HH + 2, P)

            # Fill the notch in the outer (digital) header strip between D8 (col 9)
            # and D7 (col 10) — centred at col 9.5 from the USB end.
            dc.SetBrush(wx.Brush(wx.Colour('#1c1c1c')))
            dc.SetPen(wx.TRANSPARENT_PEN)
            if rot == 0:   # outer strip at top; notch at mx + 9*P + HALF
                dc.DrawRectangle(mx + 9*P + HALF - 2, body_y, 5, HH)
            elif rot == 1: # outer strip on right; notch at my + 9*P + HALF
                dc.DrawRectangle(body_x + body_w - HH, my + 9*P + HALF - 2,
                                 HH, 5)
            elif rot == 2: # outer strip at bottom; notch at mx - 9*P - HALF
                dc.DrawRectangle(mx - 10*P + HALF - 2, body_y + body_h - HH,
                                 5, HH)
            else:          # outer strip on left; notch at my - 9*P - HALF
                dc.DrawRectangle(body_x, my - 10*P + HALF - 2,
                                 HH, 5)

            # ATmega328P — drawn in all four rotations.
            # USB is on the col-0 end; chip goes toward the non-USB side.
            dc.SetBrush(wx.Brush(wx.Colour('#111111')))
            dc.SetPen(wx.Pen(wx.Colour('#444444'), 1))
            if landscape:
                inner_h = body_h - 2 * HH - 2
                chip_w = int(body_w * 0.45)
                chip_h = max(14, inner_h * 2 // 5)
                chip_cx_u = body_x + int(body_w * (0.60 if rot == 0 else 0.40))
                chip_cy_u = inner_cy + (inner_h // 4 if rot == 0 else -inner_h // 4)
            else:  # portrait
                inner_w = body_w - 2 * HH - 2
                chip_w = max(14, inner_w * 2 // 5)
                chip_h = int(body_h * 0.45)
                # rot 1: col-0 at TOP → chip toward bottom (60 % from top)
                # rot 3: col-0 at BOTTOM → chip toward top (40 % from top)
                chip_cy_u = body_y + int(body_h * (0.60 if rot == 1 else 0.40))
                # Shift toward inner strip: LEFT for rot==1, RIGHT for rot==3
                chip_cx_u = inner_cx + (-inner_w // 4 if rot == 1 else inner_w // 4)
            dc.DrawRectangle(chip_cx_u - chip_w // 2, chip_cy_u - chip_h // 2,
                             chip_w, chip_h)

            # USB port (grey) + barrel jack (dark) on the col-0 (LEFT) end,
            # all 4 rotations. Stacked adjacent, centred on the board's short axis.
            # Connectors sit mostly on the module with only a small stub protruding.
            _OVL    = 8     # how far connector rect starts inside the board edge
            USB_PRO = 22    # total rect length (square USB: 22 × 22)
            BJ_PRO  = 22    # same length as USB
            USB_H   = 22    # USB connector short side (square)
            BJ_H    = 14    # barrel jack short side (thinner than USB)
            GAP     = 6     # gap between USB and barrel jack

            # Centre of the board's SHORT axis for connector positioning.
            # In landscape body_h is the short dimension; in portrait body_w is.
            short_mid = body_h // 2 if landscape else body_w // 2
            stack   = USB_H + GAP + BJ_H          # 22 + 6 + 14 = 42 px
            usb_off = short_mid - stack // 2       # offset from body_y / body_x
            bj_off  = usb_off + USB_H + GAP

            dc.SetBrush(wx.Brush(wx.Colour('#d8d8d8')))
            dc.SetPen(wx.Pen(wx.Colour('#aaaaaa'), 1))
            if rot == 0:    # col-0 end is LEFT
                dc.DrawRectangle(body_x - USB_PRO + _OVL, body_y + usb_off, USB_PRO, USB_H)
            elif rot == 1:  # col-0 end is TOP
                dc.DrawRectangle(body_x + usb_off, body_y - USB_PRO + _OVL, USB_H, USB_PRO)
            elif rot == 2:  # col-0 end is RIGHT
                dc.DrawRectangle(body_x + body_w - _OVL, body_y + usb_off, USB_PRO, USB_H)
            else:           # col-0 end is BOTTOM
                dc.DrawRectangle(body_x + usb_off, body_y + body_h - _OVL, USB_H, USB_PRO)

            dc.SetBrush(wx.Brush(wx.Colour('#555555')))
            dc.SetPen(wx.Pen(wx.Colour('#333333'), 1))
            if rot == 0:
                dc.DrawRectangle(body_x - BJ_PRO + _OVL, body_y + bj_off,  BJ_PRO, BJ_H)
            elif rot == 1:
                dc.DrawRectangle(body_x + bj_off,  body_y - BJ_PRO + _OVL, BJ_H,   BJ_PRO)
            elif rot == 2:
                dc.DrawRectangle(body_x + body_w - _OVL, body_y + bj_off,  BJ_PRO, BJ_H)
            else:
                dc.DrawRectangle(body_x + bj_off,  body_y + body_h - _OVL, BJ_H,   BJ_PRO)

            # ── Label (drawn last so it renders on top of the chip) ───────────
            # Position relative to chip edge so chip never obscures the text.
            # Landscape: full name above (rot 0) or below (rot 2) the chip.
            # Portrait:  short name; above chip for rot 1, below for rot 3.
            dc.SetTextForeground('#ffffff')
            dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD))
            _lbl = dname if landscape else 'Uno R3'
            _nw, _nh = dc.GetTextExtent(_lbl)
            if ref:
                dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                _rw, _rh = dc.GetTextExtent(ref)
                _tot = _nh + 2 + _rh
                dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_BOLD))
            else:
                _rw = _rh = 0
                _tot = _nh
            # rot 0 (landscape): chip near bottom → label above chip
            # rot 1 (portrait):  chip near bottom → label above chip
            # rot 2 (landscape): chip near top    → label below chip
            # rot 3 (portrait):  chip near top    → label below chip
            if rot in (0, 1):
                _ty = chip_cy_u - chip_h // 2 - _tot - 3
            else:
                _ty = chip_cy_u + chip_h // 2 + 3
            _tx = chip_cx_u if landscape else text_cx
            dc.DrawText(_lbl, _tx - _nw//2, _ty)
            if ref:
                dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_NORMAL))
                dc.DrawText(ref, _tx - _rw//2, _ty + _nh + 2)

    # ------------------------------------------------------------------
    # Module pin synchronisation helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _body_h(comp_def: ComponentDef) -> int:
        """Return the inner body height (px) between the two horizontal pin rows."""
        return _MODULE_BODY_H.get(comp_def.type_id, MODULE_BODY_H)

    def _compute_module_pins(self, ref: str, comp_def: ComponentDef,
                              mx: int, my: int,
                              flipped: bool = False) -> Dict[Tuple[str, int], Tuple[int, int]]:
        """Return (ref, pin_num) → (canvas_x, canvas_y) for all module pins.

        (mx, my) = pin-1 canvas position.
        For RPi: flipped=True rotates 90° (col_delta → y, cross_gap → x).
        For others: col_delta → x, cross_gap → bottom row, flipped swaps rows.
        """
        result: Dict[Tuple[str, int], Tuple[int, int]] = {}
        if comp_def.type_id == 'RPi_Pico':
            GAP = self._body_h(comp_def)
            rot = int(flipped) % 4
            P  = MODULE_PIN_PITCH
            for pin_num, offset in comp_def.pin_offsets.items():
                inner = offset.cross_gap
                c = offset.col_delta
                if rot == 0:
                    x = mx + c * P;     y = my + (GAP if inner else 0)
                elif rot == 1:
                    x = mx - (GAP if inner else 0);  y = my + c * P
                elif rot == 2:
                    x = mx - c * P;     y = my - (GAP if inner else 0)
                else:   # rot == 3
                    x = mx + (GAP if inner else 0);  y = my - c * P
                result[(ref, pin_num)] = (x, y)
            return result
        bh = self._body_h(comp_def)
        P  = MODULE_PIN_PITCH
        rot = int(flipped) % 4
        for pin_num, offset in comp_def.pin_offsets.items():
            c, cg = offset.col_delta, offset.cross_gap
            if rot == 0:
                x, y = mx + c * P,          my + (bh if cg else 0)
            elif rot == 1:
                x, y = mx - (bh if cg else 0), my + c * P
            elif rot == 2:
                x, y = mx - c * P,          my - (bh if cg else 0)
            else:  # rot == 3
                x, y = mx + (bh if cg else 0), my - c * P
            result[(ref, pin_num)] = (x, y)
        return result

    def _sync_module_pins(self, ref: str) -> None:
        """Update CanvasLayout pin positions for one placed module."""
        p = self.board.get_placement(ref)
        pos = self.board.get_module_position(ref)
        if p is None or pos is None:
            return
        comp_def = ALL_DEFS.get(p.type_id)
        if comp_def is None or not comp_def.is_module:
            return
        mx, my = pos
        self.layout.clear_module_ref(ref)
        self.layout.set_module_pin_xy(
            self._compute_module_pins(ref, comp_def, mx, my, flipped=p.flipped)
        )

    def _populate_module_pins(self) -> None:
        """Sync layout pin positions for ALL placed modules (call after board reload)."""
        for ref in list(self.board.placements):
            self._sync_module_pins(ref)

    def _draw_axial_component(self, dc: wx.DC, comp_def: ComponentDef,
                              placed: PlacedComponent, ref: str,
                              p1: Tuple[int, int], p2: Tuple[int, int],
                              selected: bool) -> None:
        """
        Draw a 2-pin axial or round component between two pixel positions.
        Works at any angle: horizontal, vertical, or diagonal.
        Pin 1 is at p1, pin 2 is at p2.
        """
        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 1:
            return

        angle = math.atan2(dy, dx)
        ux, uy = dx / length, dy / length  # unit vector p1→p2
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2

        body_color = wx.Colour(placed.led_color if placed.led_color else comp_def.color)
        border_color = wx.Colour('#333333')
        pen_w = 2 if selected else 1

        if placed.type_id == 'LED':
            r = 13.0
            r_inner = 10.0  # inner lens ring radius (thin ring between r_inner and r)

            # Lead lines from each pin to the circle edge
            dc.SetPen(wx.Pen('#888888', 3))
            dc.DrawLine(int(x1), int(y1), int(mx - ux * r), int(my - uy * r))
            dc.DrawLine(int(mx + ux * r), int(my + uy * r), int(x2), int(y2))

            # Glow halo when simulation shows the LED is forward-biased
            vf = self._led_forward_voltage(ref)
            led_on = vf is not None and vf >= 1.0
            if led_on:
                intensity = min(1.0, (vf - 1.0) / 1.0)   # 0→1 over Vf 1V→2V
                gc_glow = _make_gc(dc)
                if gc_glow is not None:
                    bc = body_color
                    alpha = int(180 * intensity)
                    glow_r = 32.0
                    center_c = wx.Colour(bc.Red(), bc.Green(), bc.Blue(), alpha)
                    edge_c   = wx.Colour(bc.Red(), bc.Green(), bc.Blue(), 0)
                    glow_brush = gc_glow.CreateRadialGradientBrush(
                        mx, my, mx, my, glow_r, center_c, edge_c)
                    gc_glow.SetBrush(glow_brush)
                    gc_glow.SetPen(gc_glow.CreatePen(
                        wx.GraphicsPenInfo(wx.TransparentColour).Width(0)))
                    gc_glow.DrawEllipse(mx - glow_r, my - glow_r, 2 * glow_r, 2 * glow_r)

            # All rotated details via GC; -x direction = cathode (pin 1 = K)
            gc = _make_gc(dc)
            if gc is not None:
                gc.Translate(mx, my)
                gc.Rotate(angle)

                # Outer circle body
                gc.SetBrush(gc.CreateBrush(wx.Brush(body_color)))
                _circ = gc.CreatePath()
                _circ.AddEllipse(-r, -r, 2 * r, 2 * r)
                gc.FillPath(_circ)

                # Cathode marker: dark arc segment on the -x (cathode/K) side
                stripe_x = r * 0.62
                y_isect  = math.sqrt(r * r - stripe_x * stripe_x)
                theta    = math.atan2(y_isect, stripe_x)
                sp = gc.CreatePath()
                sp.MoveToPoint(-stripe_x, -y_isect)
                sp.AddArc(0, 0, r, -(math.pi - theta), math.pi - theta, False)
                sp.AddLineToPoint(-stripe_x, -y_isect)
                sp.CloseSubpath()
                gc.SetBrush(gc.CreateBrush(wx.Brush(wx.Colour('#111111'))))
                gc.FillPath(sp)

                # Inner lens: brighter when LED is on, dimmer when off
                bc = body_color
                lens_t    = 0.55 if led_on else 0.35
                hilite_t  = 0.97 if led_on else 0.82
                lens_color = wx.Colour(
                    min(255, int(bc.Red()   + (255 - bc.Red())   * lens_t)),
                    min(255, int(bc.Green() + (255 - bc.Green()) * lens_t)),
                    min(255, int(bc.Blue()  + (255 - bc.Blue())  * lens_t)),
                )
                highlight = wx.Colour(
                    min(255, int(bc.Red()   + (255 - bc.Red())   * hilite_t)),
                    min(255, int(bc.Green() + (255 - bc.Green()) * hilite_t)),
                    min(255, int(bc.Blue()  + (255 - bc.Blue())  * hilite_t)),
                )
                fx, fy = -r_inner * 0.25, -r_inner * 0.25
                lens_grad = gc.CreateRadialGradientBrush(
                    0, 0, fx, fy, r_inner, highlight, lens_color)
                gc.SetBrush(lens_grad)
                _lens = gc.CreatePath()
                _lens.AddEllipse(-r_inner, -r_inner, 2 * r_inner, 2 * r_inner)
                gc.FillPath(_lens)

                # Outer circle border (on top of everything)
                gc.SetBrush(gc.CreateBrush(_transparent_brush()))
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))
                gc.DrawEllipse(-r, -r, 2 * r, 2 * r)

                # Inner concentric ring (lens edge)
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(1)))
                gc.DrawEllipse(-r_inner, -r_inner, 2 * r_inner, 2 * r_inner)
            else:
                # Fallback for SVGFileDC: plain circle + cathode stripe rectangle
                dc.SetBrush(wx.Brush(body_color))
                dc.SetPen(wx.Pen(border_color, pen_w))
                dc.DrawCircle(int(mx), int(my), int(r))
                # Cathode stripe: dark rect on pin-1 (x1) side
                stripe_x = int(r * 0.62)
                dc.SetBrush(wx.Brush('#111111'))
                dc.SetPen(wx.Pen('#111111', 0))
                dc.DrawRectangle(int(x1) - 1, int(my - math.sqrt(r*r - stripe_x**2)),
                                 int(stripe_x + 2), int(2 * math.sqrt(r*r - stripe_x**2)))
                dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(border_color, pen_w))
                dc.DrawCircle(int(mx), int(my), int(r))
        elif placed.type_id == 'C_POL':
            # Electrolytic capacitor — top-down view: circle with a black stripe
            # on the negative (pin-2) side and a "+" marker on the positive side.
            r = 13.0
            # Lead lines from pins to circle edge
            dc.SetPen(wx.Pen('#888888', 3))
            dc.DrawLine(int(x1), int(y1), int(mx - ux * r), int(my - uy * r))
            dc.DrawLine(int(mx + ux * r), int(my + uy * r), int(x2), int(y2))
            # Circle body (fill only; border redrawn after stripe in gc)
            dc.SetBrush(wx.Brush(body_color))
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.DrawCircle(int(mx), int(my), int(r))
            # Rotated details via GraphicsContext
            stripe_x = r * 0.55
            gc = _make_gc(dc)
            if gc is not None:
                gc.Translate(mx, my)
                gc.Rotate(angle)
                # Black stripe on pin-2 (−) side — circular arc segment
                y_isect  = math.sqrt(r * r - stripe_x * stripe_x)
                theta    = math.atan2(y_isect, stripe_x)
                sp = gc.CreatePath()
                sp.MoveToPoint(stripe_x, -y_isect)
                sp.AddArc(0, 0, r, -theta, theta, True)
                sp.AddLineToPoint(stripe_x, -y_isect)
                sp.CloseSubpath()
                stripe = wx.Colour('#111111')
                gc.SetBrush(gc.CreateBrush(wx.Brush(stripe)))
                # No stroke needed — it's a plain fill. A same-colour Width(0)
                # "hairline" pen looks identical on Linux/Cairo but is a known
                # source of erratic, angle- and scale-dependent stroke blowups
                # under GDI+ on Windows once a rotation is combined with a
                # non-default zoom (the hairline width is computed by
                # inverting the current transform, which the affected GDI+
                # versions get wrong for non-axis-aligned rotations).
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.TransparentColour)))
                gc.DrawPath(sp)
                # Redraw circle border on top
                gc.SetBrush(gc.CreateBrush(_transparent_brush()))
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))
                gc.DrawEllipse(-r, -r, 2 * r, 2 * r)
                # "+" text on pin-1 (+) side
                font = wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD)
                gc.SetFont(gc.CreateFont(font, wx.WHITE))
                tw, th = gc.GetTextExtent('+')
                gc.DrawText('+', -r + 3, -th / 2)
            else:
                # Fallback: simple stripe rectangle on pin-2 side, then redraw border
                y_isect = math.sqrt(r * r - stripe_x * stripe_x)
                dc.SetBrush(wx.Brush('#111111'))
                dc.SetPen(wx.Pen('#111111', 0))
                dc.DrawRectangle(int(mx + stripe_x), int(my - y_isect),
                                 int(r - stripe_x), int(2 * y_isect))
                dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(border_color, pen_w))
                dc.DrawCircle(int(mx), int(my), int(r))
                dc.SetFont(wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                   wx.FONTWEIGHT_BOLD))
                dc.SetTextForeground('#ffffff')
                tw, th = dc.GetTextExtent('+')
                dc.DrawText('+', int(mx - r + 3), int(my - th // 2))
        else:
            # Axial pill (R, C, L, D, D_Zener, C_POL …)
            # Body occupies the middle of the span, capped so long angled
            # placements keep a normal component body with longer leads.
            body_half = min(max(length * 0.25, 8.0), 1.25 * PITCH)

            # Lead attachment points on the body surface
            bx1, by1 = mx - ux * body_half, my - uy * body_half   # near pin 1
            bx2, by2 = mx + ux * body_half, my + uy * body_half   # near pin 2

            # Lead lines
            dc.SetPen(wx.Pen('#888888', 3))
            dc.DrawLine(int(x1), int(y1), int(bx1), int(by1))
            dc.DrawLine(int(bx2), int(by2), int(x2), int(y2))

            # Body — via GraphicsContext for rotation; DC fallback for SVGFileDC
            gc = _make_gc(dc)
            body_w = body_half * 2
            body_h = 14.0
            bx = int(mx - body_half)
            by = int(my - body_h / 2)

            if gc is not None:
                gc.Translate(mx, my)
                gc.Rotate(angle)
                body_path = gc.CreatePath()
                body_path.AddRoundedRectangle(-body_half, -body_h / 2, body_w, body_h, 4)
                gc.SetBrush(gc.CreateBrush(wx.Brush(body_color)))
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))

                if placed.type_id == 'C':
                    gc.DrawRectangle(-body_half, -body_h / 2, body_w, body_h)
                    comp = self.netlist.components.get(ref) if self.netlist else None
                    font_small = wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                         wx.FONTWEIGHT_BOLD)
                    gc.SetFont(gc.CreateFont(font_small, wx.Colour('#ffffff')))
                    val_lbl = comp.value if comp else ''
                    label = f'{ref} {val_lbl}' if val_lbl else ref
                    lw, lh = gc.GetTextExtent(label)
                    gc.DrawText(label, -lw / 2, -lh / 2)
                elif placed.type_id == 'R':
                    _rp = _make_res_path(gc, body_half)
                    gc.FillPath(_rp)
                    gc.StrokePath(_rp)
                else:
                    gc.FillPath(body_path)
                    gc.StrokePath(body_path)

                if placed.type_id == 'R' and self.netlist:
                    comp = self.netlist.components.get(ref)
                    ohms = _parse_ohms(comp.value) if comp else None
                    bands = _resistor_bands(ohms) if ohms is not None else None
                    if bands:
                        positions = [
                            -body_half + 3,
                            -body_half + 9,
                            -body_half + 15,
                            body_half - 8,
                        ]
                        for bx_pos, bcolor in zip(positions, bands):
                            band_color = wx.Colour(bcolor)
                            bh = _res_body_half_height(bx_pos + 2.5, body_half)
                            band_path = gc.CreatePath()
                            band_path.AddRectangle(bx_pos, -bh, 5, 2 * bh)
                            gc.SetBrush(gc.CreateBrush(wx.Brush(band_color)))
                            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(band_color).Width(1)))
                            gc.FillPath(band_path)
                    # Redraw outer border on top to clean up band overflow at edges
                    gc.SetBrush(gc.CreateBrush(_transparent_brush()))
                    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))
                    gc.StrokePath(_rp)

                elif placed.type_id == 'D':
                    _stripe = wx.Colour('#cccccc')
                    gc.SetBrush(gc.CreateBrush(wx.Brush(_stripe)))
                    # Transparent pen, not a same-colour Width(0) hairline —
                    # see the C_POL cathode-arc comment above for why.
                    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.TransparentColour)))
                    gc.DrawRectangle(-body_half + 4, -body_h / 2, 4, body_h)
                    # Redraw body border on top so the stripe doesn't obscure it
                    gc.SetBrush(gc.CreateBrush(_transparent_brush()))
                    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))
                    gc.StrokePath(body_path)
                elif placed.type_id == 'D_Zener':
                    # Zener cathode marker: same occupied area as the original
                    # cathode band, but rectangular so there is no rounded blob.
                    _stripe = wx.Colour('#cccccc')
                    gc.SetBrush(gc.CreateBrush(wx.Brush(_stripe)))
                    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.TransparentColour)))
                    gc.DrawRectangle(-body_half + 4, -body_h / 2, 4, body_h)
                    gc.SetBrush(gc.CreateBrush(_transparent_brush()))
                    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))
                    gc.StrokePath(body_path)

            else:
                # Fallback for SVGFileDC: components are always horizontal on a breadboard
                dc.SetBrush(wx.Brush(body_color))
                dc.SetPen(wx.Pen(border_color, pen_w))
                if placed.type_id == 'C':
                    dc.DrawRectangle(bx, by, int(body_w), int(body_h))
                    comp = self.netlist.components.get(ref) if self.netlist else None
                    val_lbl = comp.value if comp else ''
                    label = f'{ref} {val_lbl}' if val_lbl else ref
                    dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                       wx.FONTWEIGHT_BOLD))
                    dc.SetTextForeground('#ffffff')
                    tw, th = dc.GetTextExtent(label)
                    dc.DrawText(label, int(mx) - tw // 2, int(my) - th // 2)
                elif placed.type_id == 'R':
                    dc.DrawRoundedRectangle(int(mx - body_half), int(my - _R_END_HH),
                                             int(_R_CAP_W), int(2 * _R_END_HH), int(_R_CAP_R))
                    dc.DrawRectangle(int(mx - body_half + _R_CAP_W), int(my - _R_MID_HH),
                                     int(2 * (body_half - _R_CAP_W)), int(2 * _R_MID_HH))
                    dc.DrawRoundedRectangle(int(mx + body_half - _R_CAP_W), int(my - _R_END_HH),
                                             int(_R_CAP_W), int(2 * _R_END_HH), int(_R_CAP_R))
                else:
                    dc.DrawRoundedRectangle(bx, by, int(body_w), int(body_h), 4)

                if placed.type_id == 'R' and self.netlist:
                    comp = self.netlist.components.get(ref)
                    ohms = _parse_ohms(comp.value) if comp else None
                    bands = _resistor_bands(ohms) if ohms is not None else None
                    if bands:
                        positions = [
                            -body_half + 3,
                            -body_half + 9,
                            -body_half + 15,
                            body_half - 8,
                        ]
                        dc.SetPen(wx.Pen(wx.Colour(0, 0, 0, 0), 0))
                        for bx_pos, bcolor in zip(positions, bands):
                            bh = _res_body_half_height(bx_pos + 2.5, body_half)
                            dc.SetBrush(wx.Brush(wx.Colour(bcolor)))
                            dc.DrawRectangle(int(mx + bx_pos), int(my - bh), 5, int(2 * bh))
                    dc.SetBrush(_transparent_brush())
                    dc.SetPen(wx.Pen(border_color, pen_w))
                    dc.DrawRoundedRectangle(int(mx - body_half), int(my - _R_END_HH),
                                             int(_R_CAP_W), int(2 * _R_END_HH), int(_R_CAP_R))
                    dc.DrawRoundedRectangle(int(mx + body_half - _R_CAP_W), int(my - _R_END_HH),
                                             int(_R_CAP_W), int(2 * _R_END_HH), int(_R_CAP_R))

                elif placed.type_id == 'D':
                    # DC fallback: inset stripe stays clear of corner overflow
                    dc.SetBrush(wx.Brush('#cccccc'))
                    dc.SetPen(wx.Pen('#cccccc', 0))
                    dc.DrawRectangle(bx + 4, by, 4, int(body_h))
                    dc.SetBrush(_transparent_brush())
                    dc.SetPen(wx.Pen(border_color, pen_w))
                    dc.DrawRoundedRectangle(bx, by, int(body_w), int(body_h), 4)
                elif placed.type_id == 'D_Zener':
                    dc.SetBrush(wx.Brush('#cccccc'))
                    dc.SetPen(wx.Pen('#cccccc', 0))
                    dc.DrawRectangle(bx + 4, by, 4, int(body_h))
                    dc.SetBrush(_transparent_brush())
                    dc.SetPen(wx.Pen(border_color, pen_w))
                    dc.DrawRoundedRectangle(bx, by, int(body_w), int(body_h), 4)

    def _draw_pushbutton(self, dc: wx.DC, comp_def: ComponentDef,
                         placed: PlacedComponent, ref: str,
                         p1: Tuple[int, int], p2: Tuple[int, int],
                         selected: bool) -> None:
        """Draw an SPST momentary push button between two pin positions."""
        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 1:
            return

        angle = math.atan2(dy, dx)
        ux, uy = dx / length, dy / length
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2

        body_half = length * 0.30
        body_h = 16.0
        button_r = 7.0
        pen_w = 2 if selected else 1
        body_color = wx.Colour(comp_def.color)
        border_color = wx.Colour('#555555')

        bx1 = mx - ux * body_half
        by1 = my - uy * body_half
        bx2 = mx + ux * body_half
        by2 = my + uy * body_half

        # Lead lines from each pin to body edge
        dc.SetPen(wx.Pen('#888888', 3))
        dc.DrawLine(int(x1), int(y1), int(bx1), int(by1))
        dc.DrawLine(int(bx2), int(by2), int(x2), int(y2))

        gc = _make_gc(dc)
        if gc is not None:
            gc.Translate(mx, my)
            gc.Rotate(angle)
            # Grey housing body
            gc.SetBrush(gc.CreateBrush(wx.Brush(body_color)))
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(border_color).Width(pen_w)))
            gc.DrawRoundedRectangle(-body_half, -body_h / 2, body_half * 2, body_h, 3.0)
            # Round black button cap
            gc.SetBrush(gc.CreateBrush(wx.Brush(wx.Colour('#202020'))))
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.Colour('#111111')).Width(1)))
            gc.DrawEllipse(-button_r, -button_r, button_r * 2, button_r * 2)
        else:
            dc.SetBrush(wx.Brush(body_color))
            dc.SetPen(wx.Pen(border_color, pen_w))
            dc.DrawRoundedRectangle(int(mx - body_half), int(my - body_h / 2),
                                    int(body_half * 2), int(body_h), 3)
            dc.SetBrush(wx.Brush('#202020'))
            dc.SetPen(wx.Pen('#111111', 1))
            dc.DrawCircle(int(mx), int(my), int(button_r))

        # Ref label below the body (perpendicular to component axis, outward)
        dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                           wx.FONTWEIGHT_NORMAL))
        dc.SetTextForeground('#ffffff')
        tw, th = dc.GetTextExtent(ref)
        lx = int(mx + uy * (body_h / 2 + 3)) - tw // 2
        ly = int(my - ux * (body_h / 2 + 3)) - th // 2
        dc.DrawText(ref, lx, ly)

    def _to220_points(self, pin_holes, turns):
        """Project missing leads for drawing only, never for electrical connections."""
        points = [self.layout.hole_xy(pin_holes[i]) if i in pin_holes else None
                  for i in (1, 2, 3)]
        if all(points):
            return points
        for index, point in enumerate(points):
            if point is None:
                continue
            dx, dy = rotate_offset(PITCH, 0, int(turns))
            hole = pin_holes[index + 1]
            if (self.layout.board_layout == 'sunny-11' and isinstance(hole, TieHole)
                    and hole.section in (0, 1)):
                dx, dy = dy, dx
            x, y = point
            return [(x + (i - index) * dx, y + (i - index) * dy) for i in range(3)]
        return None

    @staticmethod
    def _to220_rect(points):
        """Top view of the upright package, centred on pin 2."""
        if not points:
            return None
        first, mid, last = points
        width, depth = 3 * PITCH + 4, PITCH + 6
        if abs(last[1] - first[1]) > abs(last[0] - first[0]):
            width, depth = depth, width
        return wx.Rect(mid[0] - width // 2, mid[1] - depth // 2, width, depth)

    def _draw_to220(self, dc, comp_def, ref, pin_holes, turns, selected=False,
                    delete_hover=False, ghost=False):
        pins = self._to220_points(pin_holes, turns)
        rect = self._to220_rect(pins)
        if not rect:
            return
        invalid = len(pin_holes) != 3 or not self._pin_holes_valid(pin_holes)
        if selected or delete_hover or invalid:
            dc.SetBrush(_transparent_brush())
            dc.SetPen(wx.Pen('#ff4444' if delete_hover or invalid else '#00ccff', 3))
            dc.DrawRoundedRectangle(wx.Rect(rect).Inflate(3), 4)

        # The tab is behind the marked face: above pins 1→3 when they run
        # left to right. Use screen coordinates for portrait layouts too.
        horizontal = rect.width > rect.height
        axis = 0 if horizontal else 1
        direction = 1 if pins[2][axis] > pins[0][axis] else -1
        cx, cy = pins[1]

        def point(along, front):
            if horizontal:
                return cx + along, cy + direction * front
            return cx - direction * front, cy + along

        dc.SetBrush(wx.Brush('#878c91' if ghost else '#292c30'))
        dc.SetPen(wx.Pen('#181a1d', 1))
        dc.DrawRoundedRectangle(rect, 2)
        half = max(rect.width, rect.height) // 2 - 1
        back = -min(rect.width, rect.height) // 2
        # Only the thin edge of the metal tab is visible from above.
        dc.SetBrush(wx.Brush('#d6dbe0' if ghost else '#a9afb5'))
        dc.SetPen(wx.TRANSPARENT_PEN)
        x1, y1 = point(-half, back + 1)
        x2, y2 = point(half, back + 5)
        dc.DrawRectangle(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
        for offset, color in ((1, '#e2e6e9'), (5, '#53595f')):
            dc.SetPen(wx.Pen(color, 1))
            dc.DrawLine(*point(-half, back + offset), *point(half, back + offset))

        def caption(text, along, front):
            x, y = point(along, front)
            w, h = dc.GetTextExtent(text)
            if horizontal:
                dc.DrawText(text, x - w // 2, y - h // 2)
            else:
                dc.DrawRotatedText(text, x - h // 2, y + w // 2, 90)

        dc.SetBackgroundMode(wx.TRANSPARENT)
        dc.SetTextForeground('#ffffff')
        dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
        comp = self.netlist.components.get(ref) if self.netlist else None
        value = comp.value if comp else comp_def.type_id
        text = f'{ref}  {value}'
        caption(text if dc.GetTextExtent(text).Width < 2 * half - 4 else ref, 0, -1)
        dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
        dc.SetTextForeground('#e1e6e9' if not ghost else '#ffffff')
        for pin, xy in enumerate(pins, 1):
            caption(comp_def.pin_names[pin], xy[axis] - pins[1][axis], 7)

    def _draw_slider_switch(self, dc: wx.DC, comp_def: ComponentDef,
                             placed: PlacedComponent, ref: str,
                             x_min: int, x_max: int, y_min: int, y_max: int,
                             primary: bool, horiz: bool, selected: bool) -> None:
        """Draw an SPDT or SP3T slider switch.

        `horiz` (measured from the real resolved pin spread, not inferred from
        `placed.flipped` — see PinOffset.resolve's quad_rotate docstring) picks
        a horizontal or vertical housing to match wherever the pins actually
        landed; `primary` (flipped 0/1 vs 2/3) picks which of the two sides
        the housing sits on — above/right for primary, below/left otherwise.
        """
        lay = self.layout
        pen_w = 2 if selected else 1
        body_color = wx.Colour(comp_def.color)    # brown
        face_color = wx.Colour('#999999')          # grey faceplate
        slider_color = wx.Colour('#222222')        # black slider knob
        border_color = wx.Colour('#3a2a1a')        # dark brown outline
        BODY_H  = 18
        FACE_H  = 10
        FACE_INS = 2
        SLIDER_W = max(10, PITCH - 4)
        SLIDER_H = 6

        dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                           wx.FONTWEIGHT_NORMAL))

        if horiz:
            body_left  = x_min - 4
            body_right = x_max + 4
            body_w = body_right - body_left
            cx = (body_left + body_right) // 2

            if primary:
                body_top    = y_min - BODY_H - 2
                body_bottom = y_min - 2
                stub_y = body_bottom
            else:
                body_top    = y_max + 2
                body_bottom = y_max + 2 + BODY_H
                stub_y = y_max - 2
            # Pin stubs
            dc.SetBrush(wx.Brush('#888888'))
            dc.SetPen(wx.Pen('#555555', 1))
            for hole in placed.pin_holes.values():
                xy = lay.hole_xy(hole)
                if xy:
                    dc.DrawRectangle(xy[0] - 1, stub_y, 3, 4)
            # Housing body
            dc.SetBrush(wx.Brush(body_color))
            dc.SetPen(wx.Pen(border_color, pen_w))
            dc.DrawRoundedRectangle(body_left, body_top, body_w, BODY_H, 3)
            # Faceplate (at the far side, away from the holes)
            face_left = body_left + FACE_INS
            face_w    = body_w - 2 * FACE_INS
            face_top  = (body_top + FACE_INS if primary
                         else body_bottom - FACE_INS - FACE_H)
            dc.SetBrush(wx.Brush(face_color))
            dc.SetPen(wx.Pen('#777777', 1))
            dc.DrawRoundedRectangle(face_left, face_top, face_w, FACE_H, 2)
            # Slider knob (centred on faceplate)
            sx = cx - SLIDER_W // 2
            sy = face_top + (FACE_H - SLIDER_H) // 2
            dc.SetBrush(wx.Brush(slider_color))
            dc.SetPen(wx.Pen('#111111', 1))
            dc.DrawRoundedRectangle(sx, sy, SLIDER_W, SLIDER_H, 2)
            # Pin labels at holes, on the side away from the housing
            dc.SetTextForeground('#444444')
            for pin_num in sorted(placed.pin_holes):
                xy = lay.hole_xy(placed.pin_holes[pin_num])
                if xy:
                    name = comp_def.pin_names.get(pin_num, str(pin_num))
                    tw, th = dc.GetTextExtent(name)
                    py = body_bottom + 5 if primary else y_max - th - 4
                    dc.DrawText(name, xy[0] - tw // 2, py)
            # Ref label past the pin labels
            dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_NORMAL))
            dc.SetTextForeground('#222222')
            tw, th = dc.GetTextExtent(ref)
            ry = body_bottom + 14 if primary else y_max - th - 14
            dc.DrawText(ref, cx - tw // 2, ry)
        else:
            pin_x = (x_min + x_max) // 2
            body_top    = y_min - 4
            body_bottom = y_max + 4
            body_h = body_bottom - body_top
            cy = (body_top + body_bottom) // 2

            if primary:
                body_left  = pin_x + 2
                body_right = pin_x + 2 + BODY_H
                stub_x = pin_x - 2
            else:
                body_right = pin_x - 2
                body_left  = pin_x - 2 - BODY_H
                stub_x = pin_x - 2
            # Pin stubs
            dc.SetBrush(wx.Brush('#888888'))
            dc.SetPen(wx.Pen('#555555', 1))
            for hole in placed.pin_holes.values():
                xy = lay.hole_xy(hole)
                if xy:
                    dc.DrawRectangle(stub_x, xy[1] - 1, 4, 3)
            # Housing body
            dc.SetBrush(wx.Brush(body_color))
            dc.SetPen(wx.Pen(border_color, pen_w))
            dc.DrawRoundedRectangle(body_left, body_top, BODY_H, body_h, 3)
            # Faceplate (at the far side, away from the holes)
            face_top = body_top + FACE_INS
            face_h   = body_h - 2 * FACE_INS
            face_left = (body_right - FACE_INS - FACE_H if primary
                         else body_left + FACE_INS)
            dc.SetBrush(wx.Brush(face_color))
            dc.SetPen(wx.Pen('#777777', 1))
            dc.DrawRoundedRectangle(face_left, face_top, FACE_H, face_h, 2)
            # Slider knob (centred on faceplate)
            sy = cy - SLIDER_W // 2
            sx = face_left + (FACE_H - SLIDER_H) // 2
            dc.SetBrush(wx.Brush(slider_color))
            dc.SetPen(wx.Pen('#111111', 1))
            dc.DrawRoundedRectangle(sx, sy, SLIDER_H, SLIDER_W, 2)
            # Pin labels at holes, on the side away from the housing
            dc.SetTextForeground('#444444')
            for pin_num in sorted(placed.pin_holes):
                xy = lay.hole_xy(placed.pin_holes[pin_num])
                if xy:
                    name = comp_def.pin_names.get(pin_num, str(pin_num))
                    tw, th = dc.GetTextExtent(name)
                    px = pin_x - 2 - tw - 5 if primary else pin_x + 2 + 5
                    dc.DrawText(name, px, xy[1] - th // 2)
            # Ref label past the pin labels
            dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_NORMAL))
            dc.SetTextForeground('#222222')
            tw, th = dc.GetTextExtent(ref)
            rx = pin_x - 2 - tw - 14 if primary else pin_x + 2 + 14
            dc.DrawText(ref, rx, cy - th // 2)

    def _draw_probe_flag(self, dc: wx.DC,
                          hx: int, hy: int,
                          fcx: int, fcy_top: int,
                          label: str, color: str) -> None:
        """Draw a static oscilloscope probe icon: colored barrel with small pointer tip."""
        body_w, body_h = 28, 12
        stripe_w = 6
        tip_h = 5   # downward-pointing triangle height

        c       = wx.Colour(color)
        dark    = wx.Colour(42, 42, 42)
        outline = wx.Colour(90, 90, 90)

        body_left = fcx - body_w // 2
        body_bot  = fcy_top + body_h

        # Small downward triangle "tip" below the barrel
        tip_pts = [
            wx.Point(fcx - 4, body_bot),
            wx.Point(fcx + 4, body_bot),
            wx.Point(fcx,     body_bot + tip_h),
        ]
        dc.SetBrush(wx.Brush(dark))
        dc.SetPen(wx.Pen(outline, 1))
        dc.DrawPolygon(tip_pts)

        # Body dark background
        dc.SetBrush(wx.Brush(dark))
        dc.SetPen(wx.Pen(outline, 1))
        dc.DrawRoundedRectangle(body_left, fcy_top, body_w, body_h, 3)

        # Colored left stripe (rounded on left, straight on right)
        dc.SetBrush(wx.Brush(c))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRoundedRectangle(body_left, fcy_top, stripe_w, body_h, 3)
        dc.DrawRectangle(body_left + 3, fcy_top, stripe_w - 3, body_h)

        # Channel label
        dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                           wx.FONTWEIGHT_BOLD))
        dc.SetTextForeground('#ffffff')
        tw, th = dc.GetTextExtent(label)
        text_x = body_left + stripe_w + 1
        text_w = body_w - stripe_w - 1
        dc.DrawText(label, text_x + (text_w - tw) // 2,
                    fcy_top + (body_h - th) // 2)

    def _probe_flag_pos(self, name: str, hx: int, hy: int) -> Tuple[int, int]:
        """Return (body_center_x, body_top_y) for the given probe, applying its offset."""
        dx, dy = self.board.get_probe_label_offset(name)
        return hx + dx, hy - 20 + dy

    def _draw_probes(self, dc: wx.DC) -> None:
        for name in PROBE_NAMES:
            hole = self.board.get_probe_hole(name)
            if hole is None:
                continue
            xy = self.layout.hole_xy(hole)
            if xy is None:
                continue
            hx, hy = int(xy[0]), int(xy[1])
            fcx, fcy = self._probe_flag_pos(name, hx, hy)
            meta = PROBE_META[name]
            if name == self._hover_probe_name:
                color = '#cc2222'
            elif name == self._selected_probe:
                color = '#ffffff'
            else:
                color = meta['color']
            self._draw_probe_flag(dc, hx, hy, fcx, fcy, meta['label'], color)

        # Placement preview
        if self.mode == MODE_PROBE and self._placing_probe and self._probe_hover:
            xy = self.layout.hole_xy(self._probe_hover)
            if xy:
                meta = PROBE_META[self._placing_probe]
                # Draw a faint preview
                c = wx.Colour(meta['color'])
                dc.SetPen(wx.Pen(wx.Colour(c.Red(), c.Green(), c.Blue(), 140), 2,
                                 wx.PENSTYLE_DOT))
                hx, hy = int(xy[0]), int(xy[1])
                flag_h = 14
                fy = hy - flag_h - 12
                dc.DrawLine(hx, hy - HOLE_R, hx, fy + flag_h)
                dc.SetBrush(wx.Brush(wx.Colour(c.Red(), c.Green(), c.Blue(), 140)))
                dc.SetPen(wx.Pen('#444444', 1, wx.PENSTYLE_DOT))
                dc.DrawRoundedRectangle(hx - 12, fy, 24, flag_h, 3)

    def _draw_scope_probes(self, dc: wx.DC) -> None:
        for ch_idx, (hole, color_hex, label) in self._scope_probes.items():
            xy = self.layout.hole_xy(hole)
            if xy is None:
                continue
            hx, hy = int(xy[0]), int(xy[1])
            self._draw_probe_flag(dc, hx, hy, hx, hy - 20, label, color_hex)

    def _baseboard_bg_is_dark(self) -> bool:
        """Return True if the area behind binding-post labels is perceptually dark."""
        hex_color = self.baseboard_color if self.show_baseboard else '#f0f0f0'
        c = wx.Colour(hex_color)
        lum = 0.299 * c.Red() + 0.587 * c.Green() + 0.114 * c.Blue()
        return lum < 128

    def _draw_terminals(self, dc: wx.DC) -> None:
        dark_bg = self._baseboard_bg_is_dark()
        lay = self.layout
        for name in TERMINAL_NAMES:
            t = Terminal(name)
            xy = lay.hole_xy(t)
            if xy is None:
                continue
            cx, cy = xy
            body_color, highlight_color = TERM_COLORS[name]
            assigned = self.board.get_terminal_net(name)

            # ── Drop shadow ──────────────────────────────────────────────
            dc.SetBrush(wx.Brush('#666666'))
            dc.SetPen(wx.Pen('#666666', 0))
            dc.DrawCircle(cx + 3, cy + 3, TERM_R)

            # ── Outer knurled body ────────────────────────────────────────
            # Bright white ring when assigned; dark border otherwise
            dc.SetBrush(wx.Brush(body_color))
            dc.SetPen(wx.Pen('#ffffff' if assigned else '#111111',
                             3 if assigned else 2))
            dc.DrawCircle(cx, cy, TERM_R)

            # Knurl ticks — short radial lines around the outer rim
            n_ticks = 18
            r_tick_outer = TERM_R - 2
            r_tick_inner = TERM_R - 9
            dc.SetPen(wx.Pen('#111111', 2))
            for i in range(n_ticks):
                angle = 2 * math.pi * i / n_ticks
                cos_a, sin_a = math.cos(angle), math.sin(angle)
                dc.DrawLine(
                    cx + int(r_tick_inner * cos_a),
                    cy + int(r_tick_inner * sin_a),
                    cx + int(r_tick_outer * cos_a),
                    cy + int(r_tick_outer * sin_a),
                )

            # ── Inner raised cap (the rotatable clamp nut) ───────────────
            r_cap = TERM_R - 10
            dc.SetBrush(wx.Brush(highlight_color))
            dc.SetPen(wx.Pen('#333333', 1))
            dc.DrawCircle(cx, cy, r_cap)

            # ── Central threaded post ─────────────────────────────────────
            r_post = TERM_R // 3
            dc.SetBrush(wx.Brush('#4a4a4a'))
            dc.SetPen(wx.Pen('#222222', 1))
            dc.DrawCircle(cx, cy, r_post)

            # ── Wire entry hole ───────────────────────────────────────────
            r_hole = TERM_R // 5
            dc.SetBrush(wx.Brush('#0a0a0a'))
            dc.SetPen(wx.Pen('#000000', 1))
            dc.DrawCircle(cx, cy, r_hole)

            # Glint on hole edge (top-left)
            dc.SetBrush(wx.Brush('#888888'))
            dc.SetPen(wx.Pen('#888888', 0))
            dc.DrawCircle(cx - r_hole // 2, cy - r_hole // 2, 2)

            # Name label and net assignment — direction depends on binding post side
            label_below = not lay.binding_post_side.startswith('bottom')
            dc.SetFont(wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD))
            dc.SetTextForeground('#ffffff' if dark_bg else '#222222')
            tw, th = dc.GetTextExtent(name)
            if label_below:
                lbl_y  = cy + TERM_R + 3
                net_y  = cy + TERM_R + 15
            else:
                lbl_y  = cy - TERM_R - th - 3
                net_y  = cy - TERM_R - th - 15
            dc.DrawText(name, cx - tw // 2, lbl_y)

            # Net assignment (small)
            net_label = assigned if assigned else ''
            dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_NORMAL))
            dc.SetTextForeground(
                ('#ffffff' if assigned else '#aaaaaa') if dark_bg
                else ('#446644' if assigned else '#999999')
            )
            max_w = TERM_R * 2 + 8
            while dc.GetTextExtent(net_label).Width > max_w and len(net_label) > 4:
                net_label = net_label[:-2] + '…'
            nlw = dc.GetTextExtent(net_label).Width
            dc.DrawText(net_label, cx - nlw // 2, net_y)

    def _ghost_pin_xy(self) -> Dict[int, Tuple[float, float]]:
        """Candidate canvas position for each pin of the component currently
        being placed, given how far the placement gesture has progressed."""
        ghost = self._ghost
        if ghost is None:
            return {}
        lay = self.layout
        comp_def = ghost.comp_def

        if comp_def.is_module:
            mx, my = self._ghost_pos
            pins = self._compute_module_pins(ghost.ref, comp_def, int(mx), int(my),
                                             flipped=ghost.flipped)
            return {pin: xy for (_ref, pin), xy in pins.items()}

        if comp_def.pin_count == 2 and not comp_def.is_dip:
            # First-click pin number is fixed per type (see _commit_place).
            first_pin = 2 if comp_def.type_id in ('LED', 'D', 'D_Zener') else 1
            other_pin = 1 if first_pin == 2 else 2
            # Fall back to the raw cursor position for whichever pin has no
            # snapped hole yet (off-canvas, or hovering empty board margin) —
            # matches _draw_ghost's floating-body behaviour, so the ratsnest
            # for that pin keeps following the mouse instead of disappearing.
            # Off-canvas floating uses the raw cursor as a stand-in position;
            # a hole-less gap *within* the board (still on-canvas, e.g.
            # sunny-11's inter-block gutter) gets no ratsnest line at all,
            # matching _draw_ghost's floating-placeholder rule.
            result: Dict[int, Tuple[float, float]] = {}
            if self._place_pin1 is not None:
                xy = lay.hole_xy(self._place_pin1)
                if xy:
                    result[first_pin] = xy
                xy2 = lay.hole_xy(ghost.anchor) if ghost.anchor is not None else None
                if xy2 is not None:
                    result[other_pin] = xy2
                elif not self._pointer_over_canvas:
                    result[other_pin] = self._ghost_pos
            else:
                xy = lay.hole_xy(ghost.anchor) if ghost.anchor is not None else None
                if xy is not None:
                    result[first_pin] = xy
                elif not self._pointer_over_canvas:
                    result[first_pin] = self._ghost_pos
            return result

        if ghost.anchor is None:
            return {}
        # Lenient resolution: a pin running off the edge of the board (e.g.
        # placing a wide DIP near column 1) shouldn't blank the ratsnest for
        # every other pin that's still on-board — show what we can.
        pin_holes = self._resolve_pin_holes(comp_def, ghost.anchor, ghost.flipped, lenient=True,
                                            ref=ghost.ref)
        result = {}
        for pin, hole in pin_holes.items():
            xy = lay.hole_xy(hole)
            if xy:
                result[pin] = xy
        return result

    def _nearest_reachable_xy(self, uf, anchor: Hole,
                               from_xy: Tuple[float, float]) -> Optional[Tuple[int, int]]:
        """Among every hole electrically connected to `anchor` (per the
        board's UnionFind `uf` — static tie/rail strips plus placed wires),
        return the canvas position of whichever is geometrically closest to
        `from_xy`. Mirrors how the PCB editor's ratsnest snaps to the nearest
        point on an already-existing track rather than the original pad."""
        groups = getattr(uf, '_groups_cache', None)
        if groups is None:
            # root -> members, built once per UnionFind (one per paint): a hole
            # absent from the UnionFind is an isolated singleton, so scanning
            # the groups is equivalent to scanning every hole on the layout.
            groups = {}
            for h in list(uf._parent):
                groups.setdefault(uf.find(h), []).append(h)
            uf._groups_cache = groups
        root = uf.find(anchor)
        fx, fy = from_xy
        best_xy: Optional[Tuple[int, int]] = None
        best_d: Optional[float] = None
        for hole in groups.get(root) or (anchor,):
            xy = self.layout.hole_xy(hole)
            if xy is None:
                continue
            d = (xy[0] - fx) ** 2 + (xy[1] - fy) ** 2
            if best_d is None or d < best_d:
                best_d, best_xy = d, xy
        return best_xy

    def _draw_ratsnest(self, dc: wx.DC) -> None:
        """While placing a component, draw thin lines from each of its pins to
        any already-placed pin sharing the same schematic net — a preview of
        where this component could be connected, mirroring the PCB editor's
        ratsnest. Nets that have no resolvable target yet (nothing placed on
        that net, and no terminal assigned to it) are collected into
        self._ratsnest_notice so _draw_ratsnest_notice can flag them."""
        self._ratsnest_notice = ''
        ghost = self._ghost
        if ghost is None or self.netlist is None:
            return
        ref = ghost.ref
        pin_xy = self._ghost_pin_xy()
        if not pin_xy:
            return
        nets = self.netlist.nets_for_ref(ref)
        if not nets:
            return

        uf = self.board.build_connectivity()
        pins = schematic_pin_holes(self.board, self.netlist, uf)

        segments = []
        unresolved_names: List[str] = []
        seen_net_codes: Set[int] = set()
        for pin_num, xy in pin_xy.items():
            net = nets.get(pin_num)
            if net is None:
                continue
            found = False
            for npin in net.pins:
                if npin.ref == ref:
                    continue
                hole = pins.get((npin.ref, npin.pin))
                if hole is None:
                    continue
                # That pin may already be wired onward (e.g. into a power
                # rail) — end the line at whichever point on its electrical
                # group is geometrically closest, like the PCB editor's
                # ratsnest snapping to the nearest existing track.
                target_xy = self._nearest_reachable_xy(uf, hole, xy) \
                    or self.layout.hole_xy(hole)
                if target_xy is None:
                    continue
                segments.append((xy, target_xy))
                found = True
            # Power/ground nets are connected via a binding-post terminal
            # (assigned in the sidebar) rather than a placed component pin.
            for term_name, term_net in self.board.terminal_nets.items():
                if term_net != net.name:
                    continue
                term_hole = Terminal(term_name)
                target_xy = self._nearest_reachable_xy(uf, term_hole, xy) \
                    or self.layout.hole_xy(term_hole)
                if target_xy is not None:
                    segments.append((xy, target_xy))
                    found = True
            if not found and net.code not in seen_net_codes:
                seen_net_codes.add(net.code)
                unresolved_names.append('GND' if net.name == '0' else net.name)

        if unresolved_names:
            names = ', '.join(unresolved_names[:3])
            if len(unresolved_names) > 3:
                names += f' +{len(unresolved_names) - 3} more'
            self._ratsnest_notice = f'Ratsnest: {names} not yet placed on board'

        self._draw_ratsnest_segments(dc, segments)

    def _draw_ratsnest_segments(self, dc: wx.DC, segments) -> None:
        """Dashed-line rendering shared by the placement ratsnest and the
        wire-mode ratsnest."""
        if not segments:
            return

        # wx.PENSTYLE_DOT is silently dropped by the Cairo backend on a scaled
        # DC (GTK/Linux) — draw the dashed line via GraphicsContext instead.
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return
        # Was amber (255,190,0) — too close in hue to the board's cream/yellow
        # surface (#e8e0c8) to read clearly. Electric blue-violet sits on the
        # opposite side of the color wheel from that yellow, so it stays
        # legible against the board and doesn't collide with any WIRE_COLORS
        # entry (avoids being mistaken for an actual placed wire).
        pen = gc.CreatePen(wx.GraphicsPenInfo(wx.Colour(60, 70, 255, 235))
                           .Width(1.6).Style(wx.PENSTYLE_SHORT_DASH))
        gc.SetPen(pen)
        for (x1, y1), (x2, y2) in segments:
            path = gc.CreatePath()
            path.MoveToPoint(x1, y1)
            path.AddLineToPoint(x2, y2)
            gc.StrokePath(path)

    def _draw_wire_ratsnest(self, dc: wx.DC) -> None:
        """While drawing a wire (first endpoint already clicked), preview a
        dashed line to every schematic-net pin not yet reachable from that
        endpoint — the same net-completion hint _draw_ratsnest gives during
        component placement, anchored on the wire's first click instead."""
        if self.netlist is None or self._wire_start is None:
            return
        start = self._wire_start
        start_xy = self.layout.hole_xy(start)
        if start_xy is None:
            return

        uf = self.board.build_connectivity()
        root = uf.find(start)

        # Which schematic net(s) is this hole's electrical group already on?
        net_names: Set[str] = set()
        for term_name, term_net in self.board.terminal_nets.items():
            if uf.find(Terminal(term_name)) == root:
                net_names.add(term_net)
        pins = schematic_pin_holes(self.board, self.netlist, uf)
        for net in self.netlist.nets:
            for pn in net.pins:
                hole = pins.get((pn.ref, pn.pin))
                if hole is not None and uf.find(hole) == root:
                    net_names.add(net.name)
                    break
        if not net_names:
            return

        segments = []
        for net_name in net_names:
            net = self.netlist.net_by_name(net_name)
            if net is None:
                continue
            for npin in net.pins:
                hole = pins.get((npin.ref, npin.pin))
                if hole is None or uf.find(hole) == root:
                    continue   # unplaced, or already connected to the wire start
                target_xy = self._nearest_reachable_xy(uf, hole, start_xy) \
                    or self.layout.hole_xy(hole)
                if target_xy is not None:
                    segments.append((start_xy, target_xy))
            for term_name, term_net in self.board.terminal_nets.items():
                if term_net != net_name:
                    continue
                term_hole = Terminal(term_name)
                if uf.find(term_hole) == root:
                    continue
                target_xy = self._nearest_reachable_xy(uf, term_hole, start_xy) \
                    or self.layout.hole_xy(term_hole)
                if target_xy is not None:
                    segments.append((start_xy, target_xy))

        self._draw_ratsnest_segments(dc, segments)

    def _draw_ratsnest_notice(self, dc: wx.DC) -> None:
        """Small banner (screen-space) flagging ratsnest nets with no
        resolvable target on the board yet. Called after the zoom/pan
        transform is reset."""
        msg = self._ratsnest_notice
        # Only meaningful during an active placement — self._ratsnest_notice
        # is set by _draw_ratsnest, which does not run once the ghost is
        # cleared, so without this guard a stale message would linger on
        # screen indefinitely after placement finishes.
        if self._ghost is None or not msg or msg == self._ratsnest_notice_dismissed:
            self._ratsnest_close_rect = None
            return
        font = wx.Font(10, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
        dc.SetFont(font)
        tw, th = dc.GetTextExtent(msg)

        PAD_X, PAD_Y = 10, 6
        CLOSE_GAP, CLOSE_W = 6, 14   # space + width reserved for the 'x' button
        box_w = tw + PAD_X * 2 + CLOSE_GAP + CLOSE_W
        box_h = th + PAD_Y * 2
        cw, _ch = dc.GetSize()
        bx = (cw - box_w) // 2
        by = 10

        dc.SetBrush(wx.Brush(wx.Colour(0x80, 0x40, 0x00, 220)))
        dc.SetPen(wx.Pen(wx.Colour(0xff, 0xb0, 0x30), 1))
        dc.DrawRoundedRectangle(bx, by, box_w, box_h, 5)
        dc.SetTextForeground(wx.Colour(0xff, 0xff, 0xff))
        dc.DrawText(msg, bx + PAD_X, by + PAD_Y)

        # Close ('x') button, right-aligned inside the box
        cx0 = bx + box_w - PAD_X - CLOSE_W
        cy0 = by
        close_rect = wx.Rect(cx0, cy0, CLOSE_W + PAD_X, box_h)
        self._ratsnest_close_rect = close_rect
        mx, my = cx0 + CLOSE_W // 2, by + box_h // 2
        r = 4
        dc.SetPen(wx.Pen(wx.Colour(0xff, 0xe0, 0xb0), 2))
        dc.DrawLine(mx - r, my - r, mx + r, my + r)
        dc.DrawLine(mx - r, my + r, mx + r, my - r)

    def _dismiss_ratsnest_notice(self) -> None:
        self._ratsnest_notice_dismissed = self._ratsnest_notice
        self._ratsnest_close_rect = None
        self.Refresh()

    def _draw_ghost(self, dc: wx.DC) -> None:
        """Draw a semi-transparent component preview at the drag position."""
        ghost = self._ghost
        if ghost is None:
            return
        lay = self.layout
        comp_def = ghost.comp_def

        # Free-floating module: draw ghost at current mouse position
        if comp_def.is_module:
            mx, my = int(self._ghost_pos[0]), int(self._ghost_pos[1])
            self._draw_module_board_at(dc, comp_def, ref='', mx=mx, my=my,
                                       selected=False, ghost=True,
                                       flipped=ghost.flipped)
            return

        # Two-pin two-step placement: use locked first-click + hovered second-click.
        # For diode-family (LED/D/D_Zener) first-click = anode (pin 2); the
        # ghost body is drawn with cathode at p1 side, so swap for those types.
        _diode_family = comp_def.type_id in ('LED', 'D', 'D_Zener')
        if comp_def.pin_count == 2 and not comp_def.is_dip:
            if self._place_pin1 is not None:
                # First click is locked; second click (cathode for diodes) follows mouse
                p1_xy = lay.hole_xy(self._place_pin1)
                pin2_hole = ghost.anchor
                p2_xy = lay.hole_xy(pin2_hole) if pin2_hole else None
                if p2_xy is None:
                    p2_xy = self._ghost_pos
                if p1_xy:
                    # Swap so cathode stripe lands at the second-click (p2) side
                    if _diode_family:
                        self._draw_ghost_2pin(dc, comp_def, p2_xy, p1_xy)
                    else:
                        self._draw_ghost_2pin(dc, comp_def, p1_xy, p2_xy)
                    # Draw locked first-click indicator (anode for diodes)
                    dc.SetBrush(wx.Brush(wx.Colour(255, 200, 0, 180)))
                    dc.SetPen(wx.Pen('#ffcc00', 2))
                    dc.DrawCircle(p1_xy[0], p1_xy[1], HOLE_R + 5)
                return
            else:
                # First click not yet locked: preview at hovered hole, or
                # floating at the raw cursor when the pointer has left the
                # canvas entirely, so the ghost keeps tracking the mouse
                # instead of freezing or vanishing. But if the pointer is
                # still on-canvas with nothing in snap range — hovering a
                # hole-less gap *within* the board, e.g. sunny-11's
                # inter-block gutter — draw nothing rather than float a
                # placeholder that would misleadingly suggest a drop there.
                p1_xy = lay.hole_xy(ghost.anchor) if ghost.anchor is not None else None
                if p1_xy is None:
                    if self._pointer_over_canvas:
                        return
                    p1_xy = self._ghost_pos
                px_off = PITCH * 4 * (-1 if ghost.flipped else 1)
                p2_xy = (p1_xy[0] + px_off, p1_xy[1])
                # Swap so the hovered hole shows as anode (no stripe) for diodes
                if _diode_family:
                    self._draw_ghost_2pin(dc, comp_def, p2_xy, p1_xy)
                else:
                    self._draw_ghost_2pin(dc, comp_def, p1_xy, p2_xy)
                if ghost.anchor is not None:
                    # Highlight the hover hole as the first-click target
                    dc.SetBrush(wx.Brush(wx.Colour(255, 200, 0, 100)))
                    dc.SetPen(wx.Pen('#ffcc0088', 2))
                    dc.DrawCircle(p1_xy[0], p1_xy[1], HOLE_R + 5)
                return

        if ghost.anchor is None:
            # Nothing in snap range and no hole to derive an exact pin layout
            # from. Only float a placeholder once the pointer has actually
            # left the canvas — if it's still on-canvas hovering a hole-less
            # gap within the board itself (e.g. sunny-11's inter-block
            # gutter), draw nothing instead of a placeholder that would
            # misleadingly suggest a component could be dropped there.
            if self._pointer_over_canvas:
                return
            fx, fy = self._ghost_pos
            half_w = comp_def.footprint_cols() * PITCH / 2.0
            half_h = PITCH if comp_def.is_dip else 8.0
            base_color = wx.Colour(comp_def.color)
            r0, g0, b0 = base_color.Red(), base_color.Green(), base_color.Blue()
            ghost_color = wx.Colour((r0 * 2 + 255) // 3, (g0 * 2 + 255) // 3, (b0 * 2 + 255) // 3)
            gc = _make_gc(dc)
            if gc is not None:
                gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
                gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(
                    wx.Colour(max(0, r0 - 40), max(0, g0 - 40), max(0, b0 - 40))).Width(1)))
                gc.DrawRoundedRectangle(fx - half_w, fy - half_h, 2 * half_w, 2 * half_h, 3.0)
            return
        if comp_def.is_to220:
            # Keep the entire housing visible even when only pin 1 fits.
            pin_holes = self._resolve_pin_holes(comp_def, ghost.anchor, ghost.flipped,
                                                lenient=True, ref=ghost.ref)
            self._draw_to220(dc, comp_def, ghost.ref, pin_holes, ghost.flipped, ghost=True)
            return
        try:
            pin_holes = self._resolve_pin_holes(comp_def, ghost.anchor, ghost.flipped,
                                                ref=ghost.ref)
        except (AssertionError, IndexError, KeyError):
            return
        if not self._pin_holes_valid(pin_holes):
            # A pin would land off the edge of the board (e.g. dragging a
            # wide DIP toward the end of sunny-11's narrow 28-column blocks).
            # Drawing only the pins that still fit would render a shrunken
            # body that looks like a smaller IC (DIP16 reading as DIP6/4/2)
            # instead of signalling that the component won't fit here.
            return

        holes_xy = [lay.hole_xy(h) for h in pin_holes.values()]
        holes_xy = [xy for xy in holes_xy if xy is not None]
        if not holes_xy:
            return
        xs = [xy[0] for xy in holes_xy]
        ys = [xy[1] for xy in holes_xy]

        _SLIDER_TYPES  = frozenset({'SPDT', 'SP3T'})
        base_color = wx.Colour(comp_def.color)
        r0, g0, b0 = base_color.Red(), base_color.Green(), base_color.Blue()
        # Lighten without alpha: wx.Brush alpha is unreliable on GTK (may render transparent)
        ghost_color = wx.Colour((r0 * 2 + 255) // 3, (g0 * 2 + 255) // 3, (b0 * 2 + 255) // 3)
        _ghost_pen  = wx.GraphicsPenInfo(
            wx.Colour(max(0, r0 - 40), max(0, g0 - 40), max(0, b0 - 40))).Width(1)

        if comp_def.type_id in _SLIDER_TYPES:
            # See _draw_slider_switch: axis/side come from `flipped` + the
            # real resolved pixel spread, not from the row bank.
            turns_g = ghost.flipped % 4
            primary_g = turns_g < 2
            x_min_g, x_max_g = min(xs), max(xs)
            y_min_g, y_max_g = min(ys), max(ys)
            horiz_g = (x_max_g - x_min_g) >= (y_max_g - y_min_g)
            BODY_H_G  = 18
            FACE_H_G  = 10
            FACE_INS_G = 2
            face_col = wx.Colour(0xcc, 0xcc, 0xcc)
            gc = _make_gc(dc)
            if gc is None:
                return
            dot_pen = gc.CreatePen(_ghost_pen)
            if horiz_g:
                body_left_g  = float(x_min_g - 4)
                body_right_g = float(x_max_g + 4)
                body_w_g = body_right_g - body_left_g
                if primary_g:
                    body_top_g = float(y_min_g - BODY_H_G - 2)
                    face_top_g = body_top_g + FACE_INS_G
                else:
                    body_top_g = float(y_max_g + 2)
                    face_top_g = body_top_g + BODY_H_G - FACE_INS_G - FACE_H_G
                gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
                gc.SetPen(dot_pen)
                gc.DrawRoundedRectangle(body_left_g, body_top_g, body_w_g, float(BODY_H_G), 3.0)
                gc.SetBrush(gc.CreateBrush(wx.Brush(face_col)))
                gc.DrawRoundedRectangle(
                    body_left_g + FACE_INS_G, face_top_g,
                    body_w_g - 2 * FACE_INS_G, float(FACE_H_G), 2.0)
            else:
                pin_x_g = (x_min_g + x_max_g) / 2.0
                body_top_g    = float(y_min_g - 4)
                body_bottom_g = float(y_max_g + 4)
                body_h_g = body_bottom_g - body_top_g
                if primary_g:
                    body_left_g = pin_x_g + 2
                    face_left_g = body_left_g + BODY_H_G - FACE_INS_G - FACE_H_G
                else:
                    body_left_g = pin_x_g - 2 - BODY_H_G
                    face_left_g = body_left_g + FACE_INS_G
                gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
                gc.SetPen(dot_pen)
                gc.DrawRoundedRectangle(body_left_g, body_top_g, float(BODY_H_G), body_h_g, 3.0)
                gc.SetBrush(gc.CreateBrush(wx.Brush(face_col)))
                gc.DrawRoundedRectangle(
                    face_left_g, body_top_g + FACE_INS_G,
                    float(FACE_H_G), body_h_g - 2 * FACE_INS_G, 2.0)

        elif _is_to92_type(comp_def.type_id):
            # Ammo-pack ghost for TO-92 — mirrors _draw_placed_component's TO-92
            # branch (see there for the rotation rationale): axis is measured
            # from the real resolved pixel spread, not inferred from `flipped`,
            # since column maps to a different screen axis on some board
            # layouts (e.g. sunny-11's portrait blocks).
            turns_g = ghost.flipped % 4
            primary_g = turns_g < 2
            x_min_g, x_max_g = min(xs), max(xs)
            y_min_g, y_max_g = min(ys), max(ys)
            cx_mid_g = (x_min_g + x_max_g) / 2.0
            cy_mid_g = (y_min_g + y_max_g) / 2.0
            body_half_g = 12.0
            r_body_g    = body_half_g
            inset_g     = 3.0
            step_g      = (2 * body_half_g - 2 * inset_g) / 2
            attach_g    = [-body_half_g + inset_g + i * step_g for i in range(3)]

            horiz_g = (x_max_g - x_min_g) >= (y_max_g - y_min_g)
            if horiz_g:
                origin_g = (cx_mid_g, float(y_min_g) if primary_g else float(y_max_g))
                shared_g = y_min_g if primary_g else y_max_g
                pin_coords_g = sorted(xy[0] for xy in holes_xy)
                attach_pts_g = [cx_mid_g + a for a in attach_g]
                dc.SetPen(wx.Pen(wx.Colour(0x88, 0x88, 0x88), 3))
                for pc, ac in zip(pin_coords_g, attach_pts_g):
                    dc.DrawLine(int(pc), shared_g, int(ac), int(origin_g[1]))
            else:
                origin_g = (float(x_max_g) if primary_g else float(x_min_g), cy_mid_g)
                shared_g = x_max_g if primary_g else x_min_g
                pin_coords_g = sorted(xy[1] for xy in holes_xy)
                attach_pts_g = [cy_mid_g + a for a in attach_g]
                dc.SetPen(wx.Pen(wx.Colour(0x88, 0x88, 0x88), 3))
                for pc, ac in zip(pin_coords_g, attach_pts_g):
                    dc.DrawLine(shared_g, int(pc), int(origin_g[0]), int(ac))

            if horiz_g:
                angle_g = 0.0 if primary_g else math.pi
            else:
                angle_g = math.pi / 2 if primary_g else 3 * math.pi / 2
            gc = _make_gc(dc)
            if gc is not None:
                path = gc.CreatePath()
                path.MoveToPoint(-body_half_g, 0)
                path.AddLineToPoint(body_half_g, 0)
                path.AddArc(0, 0, r_body_g, 0.0, math.pi, False)
                path.CloseSubpath()
                gc.PushState()
                gc.Translate(*origin_g)
                gc.Rotate(angle_g)
                gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
                gc.SetPen(gc.CreatePen(_ghost_pen))
                gc.DrawPath(path)
                gc.PopState()
            else:
                dc.SetBrush(wx.Brush(ghost_color))
                dc.SetPen(wx.Pen(wx.Colour(max(0, r0 - 40), max(0, g0 - 40), max(0, b0 - 40)), 1))
                ox_g, oy_g = origin_g
                if horiz_g:
                    p1_g, p2_g = (ox_g + body_half_g, oy_g), (ox_g - body_half_g, oy_g)
                else:
                    p1_g, p2_g = (ox_g, oy_g + body_half_g), (ox_g, oy_g - body_half_g)
                a_g, b_g = (p1_g, p2_g) if primary_g else (p2_g, p1_g)
                dc.DrawArc(int(a_g[0]), int(a_g[1]), int(b_g[0]), int(b_g[1]), int(ox_g), int(oy_g))

            # Pin name labels on the side away from the body (ghost variant)
            dc.SetFont(wx.Font(5, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_NORMAL))
            dc.SetTextForeground('#444444')
            label_gap_g = 4
            for pin_num_g, hole_g in pin_holes.items():
                pxy_g = lay.hole_xy(hole_g)
                if pxy_g is None:
                    continue
                name_g = comp_def.pin_names.get(pin_num_g, str(pin_num_g))
                ptw_g, pth_g = dc.GetTextExtent(name_g)
                if horiz_g:
                    py_g = shared_g + label_gap_g if primary_g else shared_g - pth_g - label_gap_g
                    dc.DrawText(name_g, pxy_g[0] - ptw_g // 2, py_g)
                else:
                    px_g = (shared_g - ptw_g - label_gap_g if primary_g
                            else shared_g + label_gap_g)
                    dc.DrawText(name_g, px_g, pxy_g[1] - pth_g // 2)
        else:
            # See the matching comment in _draw_placed_component: sunny-11's
            # upper portrait blocks map row->x, column->y (transposed from
            # every other layout), so a DIP ghost there is tall/vertical
            # instead of wide/horizontal — detect which from the real
            # resolved pixel spread rather than assuming column=x.
            dip_horiz = self._dip_is_horiz(pin_holes, ghost.flipped, xs, ys)
            if comp_def.is_dip and not dip_horiz:
                body_rect = wx.Rect(min(xs) - 6, min(ys) - 4,
                                    max(xs) - min(xs) + 12, max(ys) - min(ys) + 8)
            else:
                body_rect = wx.Rect(min(xs) - 4, min(ys) - 6,
                                    max(xs) - min(xs) + 8, max(ys) - min(ys) + 12)

            if comp_def.is_dip and not comp_def.is_module:
                # Ghost legs — use a plain light colour; dc alpha is unreliable on GTK
                dc.SetBrush(wx.Brush(wx.Colour(0xaa, 0xaa, 0xaa)))
                dc.SetPen(wx.Pen(wx.Colour(0xaa, 0xaa, 0xaa), 1))
                for pin, hole in pin_holes.items():
                    xy = lay.hole_xy(hole)
                    if xy is None:
                        continue
                    hx, hy = xy
                    is_top, is_bot = self._dip_pin_side(hole, xy, dip_horiz, (min(xs), max(xs), min(ys), max(ys)))
                    if dip_horiz:
                        if is_top:
                            dc.DrawRectangle(hx - 1, body_rect.GetTop() - 6, 3, 7)
                        elif is_bot:
                            dc.DrawRectangle(hx - 1, body_rect.GetBottom() - 1, 3, 7)
                    else:
                        if is_top:
                            dc.DrawRectangle(body_rect.GetLeft() - 6, hy - 1, 7, 3)
                        elif is_bot:
                            dc.DrawRectangle(body_rect.GetRight() - 1, hy - 1, 7, 3)

            # Body via GraphicsContext
            gc = _make_gc(dc)
            if gc is not None:
                gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
                gc.SetPen(gc.CreatePen(_ghost_pen))
                gc.DrawRoundedRectangle(float(body_rect.GetX()), float(body_rect.GetY()),
                                        float(body_rect.GetWidth()), float(body_rect.GetHeight()),
                                        4.0)

            # Pin-1 orientation marker (DIP: dot on body edge; POT: dot on top edge)
            p1_hole = pin_holes.get(1)
            p1_xy = lay.hole_xy(p1_hole) if p1_hole else None
            if p1_xy:
                dc.SetBrush(wx.Brush('#ffffff'))
                dc.SetPen(wx.Pen('#333333', 1))
                if comp_def.is_dip:
                    p1_is_top = self._dip_pin_side(p1_hole, p1_xy, dip_horiz, (min(xs), max(xs), min(ys), max(ys)))[0]
                    if dip_horiz:
                        dot_x = p1_xy[0]
                        dot_y = body_rect.GetY() + 12 if p1_is_top else body_rect.GetBottom() - 12
                    else:
                        dot_y = p1_xy[1]
                        dot_x = body_rect.GetX() + 12 if p1_is_top else body_rect.GetRight() - 12
                else:
                    dot_x = p1_xy[0]
                    dot_y = body_rect.GetTop() + 3
                dc.DrawCircle(dot_x, dot_y, 3)

    def _draw_ghost_2pin(self, dc: wx.DC, comp_def: ComponentDef,
                         p1_xy: Tuple[int, int], p2_xy: Tuple[int, int]) -> None:
        """Draw a semi-transparent 2-pin ghost body between two pixel coordinates."""
        x1, y1 = float(p1_xy[0]), float(p1_xy[1])
        x2, y2 = float(p2_xy[0]), float(p2_xy[1])
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 1:
            return

        angle = math.atan2(dy, dx)
        ux, uy = dx / length, dy / length
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2

        base = wx.Colour(comp_def.color)
        r0, g0, b0 = base.Red(), base.Green(), base.Blue()
        ghost_color = wx.Colour((r0 * 2 + 255) // 3, (g0 * 2 + 255) // 3, (b0 * 2 + 255) // 3)
        border_pen = gc_pen = wx.GraphicsPenInfo(
            wx.Colour(max(0, r0 - 40), max(0, g0 - 40), max(0, b0 - 40))).Width(1)

        if comp_def.type_id == 'LED':
            r = 13.0
            r_inner = 10.0
            dc.SetPen(wx.Pen(wx.Colour(0x88, 0x88, 0x88), 3))
            dc.DrawLine(int(x1), int(y1), int(mx - ux * r), int(my - uy * r))
            dc.DrawLine(int(mx + ux * r), int(my + uy * r), int(x2), int(y2))
            gc = _make_gc(dc)
            if gc is None:
                return
            gc.Translate(mx, my)
            gc.Rotate(angle)
            gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
            gc.SetPen(gc.CreatePen(border_pen))
            gc.DrawEllipse(-r, -r, 2 * r, 2 * r)
            # Cathode arc (K = pin 1, at -x after rotation)
            stripe_x = r * 0.62
            y_isect = math.sqrt(r * r - stripe_x * stripe_x)
            theta = math.atan2(y_isect, stripe_x)
            sp = gc.CreatePath()
            sp.MoveToPoint(-stripe_x, -y_isect)
            sp.AddArc(0, 0, r, -(math.pi - theta), math.pi - theta, False)
            sp.AddLineToPoint(-stripe_x, -y_isect)
            sp.CloseSubpath()
            k_col = wx.Colour(0x11, 0x11, 0x11)
            gc.SetBrush(gc.CreateBrush(wx.Brush(k_col)))
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.TransparentColour)))
            gc.DrawPath(sp)
            gc.SetBrush(gc.CreateBrush(_transparent_brush()))
            gc.SetPen(gc.CreatePen(border_pen))
            gc.DrawEllipse(-r_inner, -r_inner, 2 * r_inner, 2 * r_inner)
            return

        if comp_def.type_id == 'C_POL':
            r = 13.0
            dc.SetPen(wx.Pen(wx.Colour(0x88, 0x88, 0x88), 3))
            dc.DrawLine(int(x1), int(y1), int(mx - ux * r), int(my - uy * r))
            dc.DrawLine(int(mx + ux * r), int(my + uy * r), int(x2), int(y2))
            gc = _make_gc(dc)
            if gc is None:
                return
            gc.Translate(mx, my)
            gc.Rotate(angle)
            gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
            gc.SetPen(gc.CreatePen(border_pen))
            gc.DrawEllipse(-r, -r, 2 * r, 2 * r)
            # Negative stripe on pin-2 (+x) side
            stripe_x = r * 0.55
            y_isect = math.sqrt(r * r - stripe_x * stripe_x)
            theta = math.atan2(y_isect, stripe_x)
            sp = gc.CreatePath()
            sp.MoveToPoint(stripe_x, -y_isect)
            sp.AddArc(0, 0, r, -theta, theta, True)
            sp.AddLineToPoint(stripe_x, -y_isect)
            sp.CloseSubpath()
            stripe = wx.Colour(0x11, 0x11, 0x11)
            gc.SetBrush(gc.CreateBrush(wx.Brush(stripe)))
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.TransparentColour)))
            gc.DrawPath(sp)
            gc.SetBrush(gc.CreateBrush(_transparent_brush()))
            gc.SetPen(gc.CreatePen(border_pen))
            gc.DrawEllipse(-r, -r, 2 * r, 2 * r)
            font = wx.Font(8, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                           wx.FONTWEIGHT_BOLD)
            gc.SetFont(gc.CreateFont(font, wx.Colour(0xff, 0xff, 0xff)))
            tw, th = gc.GetTextExtent('+')
            gc.DrawText('+', -r + 3, -th / 2)
            return

        if comp_def.type_id == 'SPST':
            # Push button ghost: grey rounded housing + dark button cap
            body_half_pb = length * 0.30
            button_r_pb = 7.0
            body_h_pb = 16.0
            bx1_pb = mx - ux * body_half_pb
            by1_pb = my - uy * body_half_pb
            bx2_pb = mx + ux * body_half_pb
            by2_pb = my + uy * body_half_pb
            dc.SetPen(wx.Pen(wx.Colour(0x88, 0x88, 0x88), 3))
            dc.DrawLine(int(x1), int(y1), int(bx1_pb), int(by1_pb))
            dc.DrawLine(int(bx2_pb), int(by2_pb), int(x2), int(y2))
            gc = _make_gc(dc)
            if gc is None:
                return
            gc.Translate(mx, my)
            gc.Rotate(angle)
            gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
            gc.SetPen(gc.CreatePen(border_pen))
            gc.DrawRoundedRectangle(-body_half_pb, -body_h_pb / 2,
                                    body_half_pb * 2, body_h_pb, 3.0)
            btn_col = wx.Colour(0x22, 0x22, 0x22)
            gc.SetBrush(gc.CreateBrush(wx.Brush(btn_col)))
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(btn_col).Width(1)))
            gc.DrawEllipse(-button_r_pb, -button_r_pb, button_r_pb * 2, button_r_pb * 2)
            return

        body_half = min(max(length * 0.25, 8.0), 1.25 * PITCH)

        bx1, by1 = mx - ux * body_half, my - uy * body_half
        bx2, by2 = mx + ux * body_half, my + uy * body_half

        dc.SetPen(wx.Pen(wx.Colour(0x88, 0x88, 0x88), 3))
        dc.DrawLine(int(x1), int(y1), int(bx1), int(by1))
        dc.DrawLine(int(bx2), int(by2), int(x2), int(y2))

        gc = _make_gc(dc)
        if gc is None:
            return
        gc.Translate(mx, my)
        gc.Rotate(angle)
        body_w = body_half * 2
        body_h = 14.0
        gc.SetBrush(gc.CreateBrush(wx.Brush(ghost_color)))
        gc.SetPen(gc.CreatePen(border_pen))
        if comp_def.type_id == 'C':
            gc.DrawRectangle(-body_half, -body_h / 2, body_w, body_h)
        elif comp_def.type_id == 'R':
            gc.DrawPath(_make_res_path(gc, body_half))
        elif comp_def.type_id in ('D', 'D_Zener'):
            gc.DrawRoundedRectangle(-body_half, -body_h / 2, body_w, body_h, 4)
            # Cathode stripe (pin 1 = K, at -x side) so the ghost preview
            # shows orientation the same way the placed component does.
            stripe = wx.Colour(0xcc, 0xcc, 0xcc)
            gc.SetBrush(gc.CreateBrush(wx.Brush(stripe)))
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(wx.TransparentColour)))
            gc.DrawRectangle(-body_half + 4, -body_h / 2, 4, body_h)
            gc.SetBrush(gc.CreateBrush(_transparent_brush()))
            gc.SetPen(gc.CreatePen(border_pen))
            gc.DrawRoundedRectangle(-body_half, -body_h / 2, body_w, body_h, 4)
        else:
            gc.DrawRoundedRectangle(-body_half, -body_h / 2, body_w, body_h, 4)

    def _draw_wire_start_indicator(self, dc: wx.DC) -> None:
        xy = self.layout.hole_xy(self._wire_start)
        if xy:
            dc.SetBrush(wx.Brush(wx.Colour(255, 200, 0, 180)))
            dc.SetPen(wx.Pen('#ffcc00', 2))
            dc.DrawCircle(xy[0], xy[1], HOLE_R + 5)
            # Dashed preview line to current mouse position.
            # wx.PENSTYLE_DOT on a scaled wx.DC does not render on GTK/Linux,
            # so use a GraphicsContext (Cairo) which handles dash patterns correctly.
            mx, my = self._ghost_pos
            gc = _make_gc(dc)
            if gc is not None:
                gc.SetPen(gc.CreatePen(
                    wx.GraphicsPenInfo(wx.Colour(0xff, 0xcc, 0x00))
                    .Width(2)
                    .Style(wx.PENSTYLE_SHORT_DASH)
                ))
                gc.StrokeLine(xy[0], xy[1], mx, my)

    def _draw_annotations(self, dc: wx.DC) -> None:
        """Draw user annotation shapes (lines, rectangles, circles, text) on the canvas."""
        hover = self._hover_ann_idx
        selected = self._selected_ann_idx

        for i, ann in enumerate(self._annotations):
            is_hover = (i == hover)
            is_selected = (i == selected)
            if isinstance(ann, DrawLine):
                color = '#ff4444' if is_hover else ann.color
                dc.SetPen(wx.Pen(wx.Colour(color), ann.width + (2 if is_hover else 0)))
                dc.DrawLine(int(ann.x1), int(ann.y1), int(ann.x2), int(ann.y2))
            elif isinstance(ann, DrawRect):
                color = '#ff4444' if is_hover else ann.color
                if ann.fill:
                    dc.SetBrush(wx.Brush(wx.Colour('#ffcccc' if is_hover else ann.fill_color)))
                else:
                    dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(wx.Colour(color), ann.width + (2 if is_hover else 0)))
                x = int(min(ann.x1, ann.x2)); y = int(min(ann.y1, ann.y2))
                w = int(abs(ann.x2 - ann.x1)); h = int(abs(ann.y2 - ann.y1))
                dc.DrawRectangle(x, y, w, h)
            elif isinstance(ann, DrawCircle):
                color = '#ff4444' if is_hover else ann.color
                if ann.fill:
                    dc.SetBrush(wx.Brush(wx.Colour('#ffcccc' if is_hover else ann.fill_color)))
                else:
                    dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(wx.Colour(color), ann.width + (2 if is_hover else 0)))
                dc.DrawCircle(int(ann.cx), int(ann.cy), int(ann.r))
            elif isinstance(ann, DrawText):
                color = '#ff4444' if is_hover else ann.color
                weight = wx.FONTWEIGHT_BOLD   if ann.bold   else wx.FONTWEIGHT_NORMAL
                style  = wx.FONTSTYLE_ITALIC  if ann.italic else wx.FONTSTYLE_NORMAL
                dc.SetFont(wx.Font(ann.font_size, wx.FONTFAMILY_DEFAULT, style, weight))
                dc.SetTextForeground(wx.Colour(color))
                dc.SetBackgroundMode(wx.TRANSPARENT)
                if ann.fill or ann.width:
                    tw, th = dc.GetTextExtent(ann.text)
                    pad = ann.padding
                    corners = [(-pad, -pad), (tw + pad, -pad),
                               (tw + pad, th + pad), (-pad, th + pad)]
                    points = []
                    for x, y in corners:
                        dx, dy = rotate_point(x, y, ann.angle)
                        points.append(wx.Point(round(ann.x + dx), round(ann.y + dy)))
                    dc.SetBrush(wx.Brush(wx.Colour(ann.fill_color)) if ann.fill else _transparent_brush())
                    dc.SetPen(wx.Pen(wx.Colour(ann.border_color), ann.width) if ann.width else wx.TRANSPARENT_PEN)
                    dc.DrawPolygon(points)
                dc.DrawRotatedText(ann.text, int(ann.x), int(ann.y), ann.angle)
            elif isinstance(ann, DrawTextBox):
                bx = int(min(ann.x1, ann.x2)); by = int(min(ann.y1, ann.y2))
                bw = int(abs(ann.x2 - ann.x1)); bh = int(abs(ann.y2 - ann.y1))
                border_color = '#ff4444' if is_hover else ann.color
                if ann.fill:
                    dc.SetBrush(wx.Brush(wx.Colour('#ffcccc' if is_hover else ann.fill_color)))
                else:
                    dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(wx.Colour(border_color), ann.width) if ann.width else wx.TRANSPARENT_PEN)
                dc.DrawRectangle(bx, by, bw, bh)
                self._draw_textbox_contents(dc, ann, bx, by, bw, bh, is_hover)
            # Resize handles for selected annotation
            if is_selected:
                dc.SetBrush(wx.Brush(wx.Colour('#1a8cff')))
                dc.SetPen(wx.Pen(wx.Colour('#ffffff'), 1))
                for hx, hy in self._ann_handles(ann):
                    dc.DrawRectangle(int(hx) - 4, int(hy) - 4, 8, 8)

        # In-progress shape preview (solid grey — avoid GTK scaled-DC PENSTYLE_DOT issue)
        if self._draw_start is not None and self._draw_preview is not None:
            x1, y1 = self._draw_start
            x2, y2 = self._draw_preview
            dc.SetPen(wx.Pen(wx.Colour('#999999'), 1))
            dc.SetBrush(_transparent_brush())
            if self.mode == MODE_DRAW_LINE:
                dc.DrawLine(int(x1), int(y1), int(x2), int(y2))
            elif self.mode == MODE_DRAW_RECT:
                x = int(min(x1, x2)); y = int(min(y1, y2))
                w = int(abs(x2 - x1)); h = int(abs(y2 - y1))
                dc.DrawRectangle(x, y, w, h)
            elif self.mode == MODE_DRAW_CIRCLE:
                r = int(((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)
                dc.DrawCircle(int(x1), int(y1), r)
            elif self.mode == MODE_DRAW_TEXTBOX:
                x = int(min(x1, x2)); y = int(min(y1, y2))
                w = int(abs(x2 - x1)); h = int(abs(y2 - y1))
                dc.SetBrush(wx.Brush(wx.Colour(255, 251, 230, 120)))
                dc.DrawRectangle(x, y, w, h)

    def _draw_textbox_contents(self, dc, ann, bx, by, bw, bh, is_hover):
        if not ann.text or bw <= 8 or bh <= 8:
            return
        weight = wx.FONTWEIGHT_BOLD if ann.bold else wx.FONTWEIGHT_NORMAL
        style = wx.FONTSTYLE_ITALIC if ann.italic else wx.FONTSTYLE_NORMAL
        dc.SetFont(wx.Font(ann.font_size, wx.FONTFAMILY_DEFAULT, style, weight))
        dc.SetTextForeground(wx.Colour('#ff4444' if is_hover else ann.text_color))
        dc.SetBackgroundMode(wx.TRANSPARENT)
        ox, oy, width, height = textbox_layout(bx, by, bw, bh, ann.angle)
        _, line_h = dc.GetTextExtent('Ag')
        lines = []
        for raw_line in ann.text.split('\n'):
            current = ''
            for word in raw_line.split(' '):
                candidate = (current+' '+word).strip()
                if current and dc.GetTextExtent(candidate)[0] > width:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            lines.append(current)
        for i, line in enumerate(lines):
            y = i*(line_h+1)
            if y+line_h > height:
                break
            dx, dy = rotate_point(0, y, ann.angle)
            dc.DrawRotatedText(line, int(ox+dx), int(oy+dy), ann.angle)

    def _draw_validation_icons(self, dc: wx.DC) -> None:
        """Draw ⚡ / ? icons at the centroid of each validation issue's holes."""
        if not self._validation_icons:
            return

        ICON_R = 11   # background circle radius
        for anchors, kind in self._validation_icons:
            points = [xy for hole in anchors if (xy := self.layout.hole_xy(hole)) is not None]
            if not points:
                continue
            cx = sum(x for x, _ in points) // len(points)
            cy = sum(y for _, y in points) // len(points) - 14
            if kind == IssueKind.SHORT:
                bg_color  = '#cc2222'
                symbol    = '⚡'
            elif kind == IssueKind.OPEN_NET:
                bg_color  = '#cc8800'
                symbol    = '?'
            else:
                continue   # UNPLACED has no hole location

            # White halo so the icon is readable over any background
            dc.SetBrush(wx.Brush('#ffffff'))
            dc.SetPen(wx.Pen('#ffffff', 3))
            dc.DrawCircle(cx, cy, ICON_R + 2)

            # Filled badge
            dc.SetBrush(wx.Brush(bg_color))
            dc.SetPen(wx.Pen('#ffffff', 1))
            dc.DrawCircle(cx, cy, ICON_R)

            # Symbol
            dc.SetFont(wx.Font(9, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                               wx.FONTWEIGHT_BOLD))
            dc.SetTextForeground('#ffffff')
            tw, th = dc.GetTextExtent(symbol)
            dc.DrawText(symbol, cx - tw // 2, cy - th // 2)

    def _draw_sim_overlay(self, dc: wx.DC) -> None:
        self._voltage_rects.clear()
        if not self.show_voltage_labels or self._sim_result is None:
            return
        if getattr(self._sim_result, 'net_voltages', None):
            self._draw_voltage_labels(dc)

    def _draw_voltage_labels(self, dc: wx.DC) -> None:
        """Draw voltage labels at each placed component's first-pin hole (.op results)."""
        if not self.netlist:
            return

        dc.SetFont(wx.Font(7, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                           wx.FONTWEIGHT_BOLD))

        # One label per net — pick the first hole encountered for each net name.
        net_hole: dict = {}
        pins = schematic_pin_holes(self.board, self.netlist, self.board.build_connectivity())
        for ref in self.board.placements:
            nets_for = self.netlist.nets_for_ref(ref)
            for pin_num, net in nets_for.items():
                if net.name in net_hole:
                    continue
                voltage = self._sim_result.net_voltages.get(net.name)
                if voltage is None:
                    continue
                hole = pins.get((ref, pin_num))
                if hole is None:
                    continue
                xy = self.layout.hole_xy(hole)
                if xy is None:
                    continue
                net_hole[net.name] = (xy, voltage)

        # Reserve hand-placed labels first. Keep automatic labels away from
        # measured pins and try nearby positions before moving further out.
        occupied = [wx.Rect(x - 5, y - 5, 11, 11) for (x, y), _ in net_hole.values()]
        bounds = wx.Rect(0, 0, self.layout.total_width(), self.layout.total_height)
        labels = {}
        for name in sorted(net_hole, key=lambda n: n not in self.voltage_offsets):
            (cx, cy), voltage = net_hole[name]
            label = f'{voltage:.2f}V'
            tw, th = dc.GetTextExtent(label)
            w, h = tw + 4, th + 2
            if name in self.voltage_offsets:
                dx, dy = self.voltage_offsets[name]
                rect = wx.Rect(cx + dx, cy + dy, w, h)
            else:
                rect = self._free_voltage_rect(cx, cy, w, h, bounds, occupied)
            occupied.append(wx.Rect(rect).Inflate(3))
            labels[name] = (rect, label, (cx, cy))

        # Draw all leaders underneath the labels and manual labels on top.
        dc.SetPen(wx.Pen('#1a1a6a', 1))
        for rect, _, (cx, cy) in labels.values():
            dc.DrawLine(cx, cy, max(rect.x, min(cx, rect.Right)),
                        max(rect.y, min(cy, rect.Bottom)))
        dc.SetBrush(wx.Brush('#1a1a6a'))
        dc.SetTextForeground('#e0e0ff')
        for name in reversed(labels):
            rect, label, anchor = labels[name]
            self._voltage_rects[name] = (rect, anchor)
            dc.DrawRoundedRectangle(rect, 2)
            dc.DrawText(label, rect.x + 2, rect.y + 1)

    @staticmethod
    def _free_voltage_rect(cx, cy, w, h, bounds, occupied):
        # Search expanding rings. Prefer staying inside the board image,
        # but allow overflow when the board is too crowded to fit all labels.
        fallback = None
        for radius in range(1, len(occupied) + 2):
            for i in range(radius + 1):
                j = radius - i
                dx = (i - 1) * (w + 4) + 12 if i else -w // 2
                dy = (j - 1) * (h + 4) + 15 if j else -h // 2
                for x in (cx + dx, cx - dx - w) if i else (cx + dx,):
                    for y in (cy - dy - h, cy + dy) if j else (cy + dy,):
                        rect = wx.Rect(x, y, w, h)
                        if any(rect.Intersects(other) for other in occupied):
                            continue
                        if bounds.Contains(rect):
                            return rect
                        if fallback is None:
                            fallback = rect
            if fallback is not None and radius >= 4:
                return fallback
        return fallback or wx.Rect(cx, cy - h - 15, w, h)

    def _draw_net_labels(self, dc: wx.DC) -> None:
        """Draw a legend box in the bottom-right corner listing signal nets.

        Only single-endpoint named nets are shown (schematic labels with no
        other placed component on that net — e.g. /Vin, /Vout).
        Called after the zoom/pan transform is reset, so coordinates are
        plain screen pixels.
        """
        in_hl_mode = self.mode == MODE_NET_HIGHLIGHT
        if not self.netlist or (not self.show_net_labels and not in_hl_mode):
            self._net_label_rows = []
            return

        # Collect: net_name → ref of the sole placed component pin
        entries: List[Tuple[str, str, str]] = []   # (actual_name, display_name, ref_summary)
        for net in self.netlist.nets:
            name = net.name
            if name.startswith('Net-(') or name.startswith('unconnected-('):
                continue
            # Net named '0' is the SPICE ground node — show it as 'GND'
            display_name = 'GND' if name == '0' else name
            placed_refs: List[str] = []
            for pn in net.pins:
                h = self.board.hole_for_pin(pn.ref, pn.pin)
                if h is not None and pn.ref not in placed_refs:
                    placed_refs.append(pn.ref)
            if not placed_refs:
                continue
            if len(placed_refs) == 1:
                summary = placed_refs[0]
            else:
                summary = placed_refs[0] + ' +' + str(len(placed_refs) - 1)
            entries.append((name, display_name, summary))

        if not entries:
            self._net_label_rows = []
            return

        BG      = wx.Colour(0x00, 0x70, 0x70, 200)   # semi-transparent teal
        FG      = wx.Colour(0xff, 0xff, 0xff)
        HDR     = wx.Colour(0x00, 0x50, 0x50, 220)
        HL_ROW  = wx.Colour(0xff, 0xcc, 0x00, 200)   # amber highlight for active row

        # Larger, more prominent overlay when the user is actively in highlight mode
        if in_hl_mode:
            PAD     = 12
            ROW_GAP = 6
            _FSZ    = 11
        else:
            PAD     = 9
            ROW_GAP = 4
            _FSZ    = 9

        font_hdr  = wx.Font(_FSZ, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
        font_body = wx.Font(_FSZ, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL)

        dc.SetFont(font_body)
        _, row_h = dc.GetTextExtent('Ag')

        # Measure column widths
        dc.SetFont(font_hdr)
        hdr_mark_w = dc.GetTextExtent('MARK')[0] if in_hl_mode else 0
        hdr_w1, _ = dc.GetTextExtent('Signal')
        hdr_w2, _ = dc.GetTextExtent('Component')
        dc.SetFont(font_body)
        col1_w = hdr_w1
        col2_w = hdr_w2
        for _actual_name, net_name, ref in entries:
            w1, _ = dc.GetTextExtent(net_name)
            w2, _ = dc.GetTextExtent(ref)
            col1_w = max(col1_w, w1)
            col2_w = max(col2_w, w2)

        col_gap = 16
        mark_w = max(hdr_mark_w, 34) if in_hl_mode else 0
        box_w = PAD
        if in_hl_mode:
            box_w += mark_w + col_gap
        box_w += col1_w + col_gap + col2_w + PAD
        n_rows = 1 + len(entries)   # header + data rows
        box_h = PAD + n_rows * (row_h + ROW_GAP) + PAD

        cw, ch = dc.GetSize()
        MARGIN = 8
        bx = cw - box_w - MARGIN
        by = MARGIN

        # Background
        dc.SetBrush(wx.Brush(BG))
        dc.SetPen(wx.Pen(wx.Colour(0, 80, 80), 1))
        dc.DrawRoundedRectangle(bx, by, box_w, box_h, 4)

        # Header row background
        dc.SetBrush(wx.Brush(HDR))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRoundedRectangle(bx, by, box_w, row_h + ROW_GAP + PAD, 4)
        dc.DrawRectangle(bx, by + (row_h + ROW_GAP + PAD) // 2,
                         box_w, (row_h + ROW_GAP + PAD + 1) // 2)

        dc.SetTextForeground(FG)
        dc.SetFont(font_hdr)
        y = by + PAD
        x = bx + PAD
        if in_hl_mode:
            dc.DrawText('MARK', x, y)
            x += mark_w + col_gap
        sig_x = x
        comp_x = sig_x + col1_w + col_gap
        dc.DrawText('Signal', sig_x, y)
        dc.DrawText('Component', comp_x, y)
        y += row_h + ROW_GAP

        dc.SetFont(font_body)
        self._net_label_rows = []
        for actual_name, net_name, ref in entries:
            rh = row_h + ROW_GAP
            self._net_label_rows.append((bx, y - 1, box_w, rh, actual_name))
            is_selected = in_hl_mode and actual_name == self._net_hl_name
            if is_selected:
                dc.SetBrush(wx.Brush(HL_ROW))
                dc.SetPen(wx.TRANSPARENT_PEN)
                dc.DrawRectangle(bx + 1, y - 1, box_w - 2, rh)
                dc.SetTextForeground(wx.Colour(0x22, 0x22, 0x22))
            else:
                dc.SetTextForeground(FG)
            if in_hl_mode:
                cx = bx + PAD + mark_w // 2
                cy = y + row_h // 2
                ring = wx.Colour(0x22, 0x22, 0x22) if is_selected else FG
                fill = wx.Colour(0x22, 0x22, 0x22) if is_selected else wx.Colour(0xff, 0xff, 0xff)
                dc.SetBrush(_transparent_brush())
                dc.SetPen(wx.Pen(ring, 2))
                dc.DrawCircle(cx, cy, 6)
                if is_selected:
                    dc.SetBrush(wx.Brush(fill))
                    dc.SetPen(wx.TRANSPARENT_PEN)
                    dc.DrawCircle(cx, cy, 3)
            dc.DrawText(net_name, sig_x, y)
            dc.DrawText(ref, comp_x, y)
            y += rh

    def _draw_column_labels(self, dc: wx.DC) -> None:
        lay = self.layout
        dc.SetFont(wx.Font(6, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                           wx.FONTWEIGHT_NORMAL))
        dc.SetTextForeground('#808080')
        for section in range(lay.sections):
            label_y = lay.section_row_y('j', section) + PITCH + 2
            for col in range(1, lay.columns + 1, 5):
                x = lay.col_x(col)
                label = str(col)
                dc.DrawText(label, x - dc.GetTextExtent(label).Width // 2, label_y)


# ---------------------------------------------------------------------------
# Geometry helper
# ---------------------------------------------------------------------------

def _point_to_segment_dist(px, py, x1, y1, x2, y2) -> float:
    """Perpendicular distance from point (px,py) to line segment (x1,y1)-(x2,y2)."""
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
