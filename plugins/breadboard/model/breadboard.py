"""
Core breadboard data model.

Supports five layouts:
  'half'         — 400-point half board (30 columns × 10 rows)
  'full'         — 830-point standard board (63 columns × 10 rows)  [default]
  'double'       — two full boards stacked (sections 0 and 1)
  'triple'       — three full boards stacked (sections 0–2) + shared left vertical power rails
  'double_rails' — two full boards stacked + shared left AND right vertical power rails
  'sunny-11'     — dual-rail portrait style: two portrait tie-blocks side by side
                   (sections 0/1, each with its own V1/V2 plus rail) over one
                   landscape tie-block (section 2, ungapped, with its own V3/V4
                   plus rails); both rail pairs share one continuous minus rail

Each section has:
- Tie strip area: columns × 10 rows (a–j)
- 4 power rails per section: top_plus, top_minus, bot_plus, bot_minus
- 3 lab power supply terminals: GND, V1, V2  (shared, no section)

Triple layout additionally has:
- 2 shared left vertical rails spanning all sections: vert_plus, vert_minus

Double_rails layout additionally has:
- 2 shared left vertical rails: vert_plus, vert_minus
- 2 shared right vertical rails: vert_right_plus, vert_right_minus

Prototype boards:
  'perfboard'    — a cols x rows grid of isolated plated-through pads (2-layer
                   protoboard). Optional bus strips along the top/bottom edges.
  'stripboard'   — Veroboard: a cols x rows grid of drilled holes with bare
                   copper strips running horizontally (or vertically) through
                   every row. Strips can be cut at a hole (spot-face cutter)
                   or between two holes (knife cut); optional pre-segmented
                   strips (e.g. 3-hole TriPad).
  Both use GridHole(col, row) addresses; see ProtoSpec / StripCut.

Connectivity rules (static):
- All holes in the same column + same bank + same section are connected (tie strips)
- All holes in the same power rail + same section are connected
- vert_plus/vert_minus/vert_right_plus/vert_right_minus holes are each fully connected (no split)
- Terminals are isolated until the student connects them with wires
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple, Union

COLUMNS = 63          # default (full/double/triple)
HALF_COLUMNS = 30     # half-size board
MINI_COLUMNS = 17     # mini board (170 points, no rails)
TOP_ROWS = ('a', 'b', 'c', 'd', 'e')
BOT_ROWS = ('f', 'g', 'h', 'i', 'j')
ALL_ROWS = TOP_ROWS + BOT_ROWS
RAIL_NAMES = ('top_plus', 'top_minus', 'bot_plus', 'bot_minus')
VERT_RAIL_NAMES = ('vert_plus', 'vert_minus')                       # left vert rails (triple, double_rails)
VERT_RAIL_NAMES_RIGHT = ('vert_right_plus', 'vert_right_minus')    # right vert rails (double_rails only)
VERT_RAIL_LEN = 60                              # holes per vertical rail for triple (20 per section)
VERT_RAIL_LEN_PER_SECTION = 20                  # holes per section on vertical rails

# sunny-11 layout: upper blocks (sections 0/1) are portrait tie-strips with their
# own independent V1/V2 plus rail each; lower block (section 2) is a landscape,
# ungapped tie-strip with independent V3/V4 plus rails. Both rail pairs share one
# continuous minus rail (never split), unlike every other layout's rail_split.
SUNNY11_UPPER_COLS = 28      # rows 1-28 on the real board, rendered as "columns" here
SUNNY11_UPPER_RAIL_LEN = 10  # one hole per row-letter (a-j); V1/V2 rail runs perpendicular
                             # to the tie columns, so its length matches ALL_ROWS, not COLS
SUNNY11_LOWER_COLS = 22      # fewer than the real board's 30 — at the shared PITCH
                             # this keeps the lower block's width close to the
                             # upper pair's rather than stretching either one's
                             # hole spacing out of proportion to line them up
SUNNY11_LOWER_HALF = 11      # V3 covers cols 1-11, V4 covers cols 12-22
SUNNY11_LOWER_RAIL_LEN = 10  # holes per V3/V4 rail half (cols 1-10 / 13-22) —
                             # one un-split cluster each, leaving the two
                             # columns straddling the V3/V4 boundary (11, 12)
                             # empty so the visible break lines up with the
                             # groove between the V1/V2 blocks above
SUNNY11_LOWER_ROWS = ('a', 'b', 'c', 'd', 'e', 'f')   # single ungapped 6-row bank
SUNNY11_PLUS_RAIL_NAMES = ('top_plus', 'lower_plus_left', 'lower_plus_right')
SUNNY11_SHARED_MINUS_NAMES = ('sunny_top_minus', 'sunny_bot_minus')

ALL_RAIL_NAMES = (RAIL_NAMES + VERT_RAIL_NAMES + VERT_RAIL_NAMES_RIGHT
                   + ('lower_plus_left', 'lower_plus_right') + SUNNY11_SHARED_MINUS_NAMES)
RAIL_LEN = 50       # holes per rail: 25 left + 25 right (10 groups of 5)
RAIL_SPLIT = 25     # rails are split into two electrically separate halves here
TERMINAL_NAMES = ('GND', 'V1', 'V2', 'V3', 'V4')

# Prototype-board layouts (perfboard / stripboard). Geometry comes from a
# ProtoSpec rather than the fixed per-layout tables below.
PROTO_LAYOUTS = frozenset({'perfboard', 'stripboard'})
PROTO_MIN_SIZE = 4
PROTO_MAX_SIZE = 120

# Wire styles. 'jumper' is the original insulated jumper wire (component
# side); 'bare' is tinned bare wire run on the solder side; 'bridge' is a
# solder blob joining two neighbouring pads.
WIRE_STYLES = ('jumper', 'bare', 'bridge')

# Derived per-layout constants
_LAYOUT_PARAMS: Dict[str, Tuple[int, int]] = {
    'mini':         (MINI_COLUMNS, 1),
    'half':         (HALF_COLUMNS, 1),
    'full':         (COLUMNS,      1),
    'double':       (COLUMNS,      2),
    'triple':       (COLUMNS,      3),
    'double_rails': (COLUMNS,      2),
    # sunny-11's geometry is bespoke (see Breadboard._build_static_sunny11 and
    # CanvasLayout) — columns/sections here are bookkeeping only, not used to
    # drive the standard per-section loops.
    'sunny-11':     (SUNNY11_UPPER_COLS, 3),
}
# Layouts that have no power rails
RAILLESS_LAYOUTS = frozenset({'mini'})

# Instrument probe points — placed by the student on arbitrary holes
PROBE_NAMES = ('FG+', 'FG_GND', 'CH1', 'CH2', 'CH3', 'CH4', 'SCOPE_GND',
               'PSU1+', 'PSU1-', 'PSU2+', 'PSU2-', 'PSU3+', 'PSU3-')
PROBE_META = {
    'FG+':       {'label': 'FG+',  'color': '#c87000'},
    'FG_GND':    {'label': 'FG⏚',  'color': '#444444'},
    'CH1':       {'label': 'CH1',  'color': '#b09800'},
    'CH2':       {'label': 'CH2',  'color': '#1050b0'},
    'CH3':       {'label': 'CH3',  'color': '#208050'},
    'CH4':       {'label': 'CH4',  'color': '#802080'},
    'SCOPE_GND': {'label': 'SC⏚',  'color': '#444444'},
    'PSU1+':     {'label': 'PSU1+', 'color': '#cc2020'},
    'PSU1-':     {'label': 'PSU1-', 'color': '#882020'},
    'PSU2+':     {'label': 'PSU2+', 'color': '#1060c0'},
    'PSU2-':     {'label': 'PSU2-', 'color': '#104080'},
    'PSU3+':     {'label': 'PSU3+', 'color': '#208030'},
    'PSU3-':     {'label': 'PSU3-', 'color': '#155020'},
}


@dataclass(frozen=True)
class TieHole:
    col: int        # 1–columns (layout-dependent)
    row: str        # 'a'–'j'
    section: int = 0   # 0 = first board, 1 = second, 2 = third

    def __post_init__(self):
        assert self.col >= 1, f"Column {self.col} must be >= 1"
        assert self.row in ALL_ROWS, f"Row {self.row!r} not in {ALL_ROWS}"
        assert self.section >= 0, f"Section {self.section} must be >= 0"

    def bank(self) -> str:
        return 'top' if self.row in TOP_ROWS else 'bot'

    def __repr__(self):
        s = f'[{self.section}]' if self.section else ''
        return f"{self.row}{self.col}{s}"


@dataclass(frozen=True)
class RailHole:
    rail: str       # one of ALL_RAIL_NAMES
    index: int      # 1–RAIL_LEN (or 1–VERT_RAIL_LEN for vert rails)
    section: int = 0   # 0 for vert rails (they span all sections)

    def __post_init__(self):
        assert self.rail in ALL_RAIL_NAMES, f"Unknown rail {self.rail!r}"
        assert self.index >= 1, f"Rail index {self.index} must be >= 1"
        assert self.section >= 0, f"Section {self.section} must be >= 0"

    def __repr__(self):
        s = f'[{self.section}]' if self.section else ''
        return f"{self.rail}{s}[{self.index}]"


@dataclass(frozen=True)
class Terminal:
    name: str  # one of TERMINAL_NAMES

    def __post_init__(self):
        assert self.name in TERMINAL_NAMES, f"Unknown terminal {self.name!r}"

    def __repr__(self):
        return f"Terminal({self.name})"


@dataclass(frozen=True)
class ModulePin:
    """A pin on a free-floating PCB module (Arduino, RPi Pico, …) placed off the breadboard."""
    ref: str   # component reference, e.g. 'MCU1'
    pin: int   # pin number

    def __repr__(self):
        return f"ModulePin({self.ref}, {self.pin})"


def grid_row_label(row: int) -> str:
    """1 -> 'A', 26 -> 'Z', 27 -> 'AA' … (spreadsheet-style strip letters)."""
    label = ''
    n = row
    while n > 0:
        n, rem = divmod(n - 1, 26)
        label = chr(ord('A') + rem) + label
    return label


@dataclass(frozen=True)
class GridHole:
    """A hole on a perfboard / stripboard grid. col runs along x (1-based),
    row along y (1-based). Rows are labelled A, B, C … like stripboard strips."""
    col: int
    row: int

    def __post_init__(self):
        assert self.col >= 1, f"Column {self.col} must be >= 1"
        assert self.row >= 1, f"Row {self.row} must be >= 1"

    def __repr__(self):
        return f"{grid_row_label(self.row)}{self.col}"


@dataclass(frozen=True)
class ProtoSpec:
    """Electrical description of a prototype board.

    cols, rows : grid size in holes
    strip_dir  : stripboard only — 'h' strips run along x (one strip per row),
                 'v' strips run along y (one strip per column)
    segment    : stripboard only — 0 = continuous strips; N = strips come
                 pre-broken into N-hole pieces (3 = TriPad style)
    bus_rows   : perfboard only — number of continuous bus strips along each
                 of the top and bottom edges (0, 1 or 2)
    """
    cols: int = 30
    rows: int = 20
    strip_dir: str = 'h'
    segment: int = 0
    bus_rows: int = 0

    def __post_init__(self):
        object.__setattr__(self, 'cols', max(PROTO_MIN_SIZE, min(PROTO_MAX_SIZE, int(self.cols))))
        object.__setattr__(self, 'rows', max(PROTO_MIN_SIZE, min(PROTO_MAX_SIZE, int(self.rows))))
        if self.strip_dir not in ('h', 'v'):
            object.__setattr__(self, 'strip_dir', 'h')
        object.__setattr__(self, 'segment', max(0, int(self.segment)))
        object.__setattr__(self, 'bus_rows', max(0, min(2, int(self.bus_rows))))

    def contains(self, hole) -> bool:
        return (isinstance(hole, GridHole)
                and 1 <= hole.col <= self.cols and 1 <= hole.row <= self.rows)

    def to_json(self) -> dict:
        return {'cols': self.cols, 'rows': self.rows, 'strip_dir': self.strip_dir,
                'segment': self.segment, 'bus_rows': self.bus_rows}

    @classmethod
    def from_json(cls, d: Optional[dict]) -> 'ProtoSpec':
        d = d or {}
        return cls(cols=d.get('cols', 30), rows=d.get('rows', 20),
                   strip_dir=d.get('strip_dir', 'h'), segment=d.get('segment', 0),
                   bus_rows=d.get('bus_rows', 0))


@dataclass(frozen=True)
class StripCut:
    """A break in a copper strip.

    at_hole=True  : spot-face cut drilled out at hole (col, row) — the hole
                    loses its copper and both neighbouring links are broken.
    at_hole=False : knife cut between (col, row) and the next hole along the
                    strip direction ((col+1, row) for 'h', (col, row+1) for 'v').
    """
    col: int
    row: int
    at_hole: bool = True

    def to_json(self) -> list:
        return [self.col, self.row, 'hole' if self.at_hole else 'gap']

    @classmethod
    def from_json(cls, d: list) -> 'StripCut':
        return cls(int(d[0]), int(d[1]), (d[2] if len(d) > 2 else 'hole') == 'hole')


Hole = Union[TieHole, RailHole, Terminal, ModulePin, GridHole]


class UnionFind:
    """Path-compressed, union-by-rank disjoint set."""

    def __init__(self):
        self._parent: Dict = {}
        self._rank: Dict = {}

    def _ensure(self, x) -> None:
        if x not in self._parent:
            self._parent[x] = x
            self._rank[x] = 0

    def find(self, x):
        self._ensure(x)
        if self._parent[x] != x:
            self._parent[x] = self.find(self._parent[x])
        return self._parent[x]

    def union(self, x, y) -> None:
        px, py = self.find(x), self.find(y)
        if px == py:
            return
        if self._rank[px] < self._rank[py]:
            px, py = py, px
        self._parent[py] = px
        if self._rank[px] == self._rank[py]:
            self._rank[px] += 1

    def connected(self, x, y) -> bool:
        return self.find(x) == self.find(y)

    def roots(self) -> Set:
        return {self.find(x) for x in self._parent}


@dataclass
class PlacedComponent:
    """A component that has been placed on the breadboard."""
    ref: str
    type_id: str                         # matches ComponentDef.type_id
    pin_holes: Dict[int, Hole]          # pin_number → hole
    flipped: int = 0                    # DIP ICs: 0/1 (mirrored); RPi modules: 0-3 (CW rotation)
    led_color: str = ''                 # overrides ComponentDef.color for LED; '' = use default


@dataclass
class Wire:
    h1: Hole
    h2: Hole
    color: str = '#e8c020'  # default jumper wire yellow
    mid_point: Optional[Tuple[int, int]] = None  # bend point in canvas px, or None for straight
    style: str = 'jumper'   # 'jumper' | 'bare' | 'bridge' (see WIRE_STYLES)


class Breadboard:
    """
    Full breadboard state: static topology + student's dynamic placements.

    The connectivity is rebuilt on demand via build_connectivity().

    layout: one of 'half', 'full', 'double', 'triple', …, or one of
    PROTO_LAYOUTS ('perfboard', 'stripboard'), which take their geometry from
    `proto` (a ProtoSpec; defaults are used when omitted).
    """

    def __init__(self, layout: str = 'full', rail_split: bool = True,
                 proto: Optional[ProtoSpec] = None):
        self.layout = layout
        self.rail_split = rail_split
        if layout in PROTO_LAYOUTS:
            self.proto: Optional[ProtoSpec] = proto if proto is not None else ProtoSpec()
            self.columns, self.sections = self.proto.cols, 1
        else:
            self.proto = None
            self.columns, self.sections = _LAYOUT_PARAMS.get(layout, (COLUMNS, 1))
        self._placements: Dict[str, PlacedComponent] = {}   # ref → placement
        self._wires: List[Wire] = []
        self._cuts: Set[StripCut] = set()                    # stripboard track cuts
        self._static: List[Tuple[Hole, Hole]] = list(self._build_static())
        self._strip_holes: Set[Hole] = {h for link in self._static for h in link} \
            if self.proto is not None else set()
        self._terminal_nets: Dict[str, str] = {}            # terminal_name → net_name
        self._probe_holes:   Dict[str, Optional[Hole]]       = {n: None for n in PROBE_NAMES}
        self._probe_nets:    Dict[str, str]                  = {n: ''   for n in PROBE_NAMES}
        self._probe_offsets: Dict[str, Tuple[int, int]]      = {n: (0, 0) for n in PROBE_NAMES}
        self._module_positions: Dict[str, Tuple[int, int]]  = {}  # ref → (canvas_x, canvas_y)

    # ------------------------------------------------------------------
    # Static breadboard topology
    # ------------------------------------------------------------------

    def _build_static(self):
        if self.layout == 'sunny-11':
            yield from self._build_static_sunny11()
            return
        if self.proto is not None:
            yield from self._build_static_proto()
            return

        # Tie strips: connect each hole to its neighbour in the same bank, per section
        for section in range(self.sections):
            for col in range(1, self.columns + 1):
                for rows in (TOP_ROWS, BOT_ROWS):
                    for i in range(len(rows) - 1):
                        yield TieHole(col, rows[i], section), TieHole(col, rows[i + 1], section)

        # Power rails per section (not present on mini boards)
        if self.layout not in RAILLESS_LAYOUTS:
            for section in range(self.sections):
                for rail in RAIL_NAMES:
                    for i in range(1, RAIL_LEN):
                        if self.rail_split and i == RAIL_SPLIT:
                            continue        # gap — no connection across the split
                        yield RailHole(rail, i, section), RailHole(rail, i + 1, section)

        # Shared vertical rails (triple and double_rails) — no split, fully connected
        if self.layout in ('triple', 'double_rails'):
            vert_len = self.sections * VERT_RAIL_LEN_PER_SECTION
            for rail in VERT_RAIL_NAMES:
                for i in range(1, vert_len):
                    yield RailHole(rail, i), RailHole(rail, i + 1)
            # Right-side vertical rails (double_rails only)
            if self.layout == 'double_rails':
                for rail in VERT_RAIL_NAMES_RIGHT:
                    for i in range(1, vert_len):
                        yield RailHole(rail, i), RailHole(rail, i + 1)

    def _build_static_sunny11(self):
        """sunny-11 topology (see module docstring). rail_split is intentionally
        ignored here: the asymmetric split (plus always split, minus never split)
        is a fixed physical trait of this board, not a user preference."""
        # Upper portrait blocks: sections 0 (V1 side) and 1 (V2 side), standard
        # gapped 5+5 tie strips, each with its own independent top_plus rail.
        for section in (0, 1):
            for col in range(1, SUNNY11_UPPER_COLS + 1):
                for rows in (TOP_ROWS, BOT_ROWS):
                    for i in range(len(rows) - 1):
                        yield TieHole(col, rows[i], section), TieHole(col, rows[i + 1], section)
            for i in range(1, SUNNY11_UPPER_RAIL_LEN):
                yield RailHole('top_plus', i, section), RailHole('top_plus', i + 1, section)

        # Lower landscape block: section 2, single ungapped 6-row bank.
        for col in range(1, SUNNY11_LOWER_COLS + 1):
            rows = SUNNY11_LOWER_ROWS
            for i in range(len(rows) - 1):
                yield TieHole(col, rows[i], 2), TieHole(col, rows[i + 1], 2)

        # V3/V4: two independent plus rails, each covering half the lower block.
        for name in ('lower_plus_left', 'lower_plus_right'):
            for i in range(1, SUNNY11_LOWER_RAIL_LEN):
                yield RailHole(name, i, 2), RailHole(name, i + 1, 2)

        # Shared minus rails: one continuous net under V1+V2, one under V3+V4.
        for i in range(1, 2 * SUNNY11_UPPER_RAIL_LEN):
            yield RailHole('sunny_top_minus', i), RailHole('sunny_top_minus', i + 1)
        for i in range(1, 2 * SUNNY11_LOWER_RAIL_LEN):
            yield RailHole('sunny_bot_minus', i), RailHole('sunny_bot_minus', i + 1)

    def _build_static_proto(self):
        """Copper that is part of the bare board: stripboard strips (optionally
        pre-segmented) and perfboard bus strips. Plain perfboard pads are
        isolated, so they contribute nothing here."""
        spec = self.proto
        if self.layout == 'stripboard':
            seg = spec.segment
            if spec.strip_dir == 'h':
                for row in range(1, spec.rows + 1):
                    for col in range(1, spec.cols):
                        if seg and col % seg == 0:
                            continue   # factory break between pre-cut segments
                        yield GridHole(col, row), GridHole(col + 1, row)
            else:
                for col in range(1, spec.cols + 1):
                    for row in range(1, spec.rows):
                        if seg and row % seg == 0:
                            continue
                        yield GridHole(col, row), GridHole(col, row + 1)
            return
        # perfboard: optional bus strips along the top and bottom edges
        for row in self.bus_rows():
            for col in range(1, spec.cols):
                yield GridHole(col, row), GridHole(col + 1, row)

    def bus_rows(self) -> List[int]:
        """Perfboard rows that are continuous bus strips (outermost first,
        top edge then bottom edge)."""
        if self.proto is None or self.layout != 'perfboard':
            return []
        n = self.proto.bus_rows
        rows = self.proto.rows
        top = list(range(1, n + 1))
        bot = [r for r in range(rows, rows - n, -1) if r not in top]
        return top + bot

    def set_rail_split(self, value: bool) -> None:
        """Toggle the mid-rail electrical disconnect and rebuild the static topology."""
        self.rail_split = value
        self._static = list(self._build_static())

    # ------------------------------------------------------------------
    # Dynamic state: components
    # ------------------------------------------------------------------

    def place(self, component: PlacedComponent) -> None:
        self._placements[component.ref] = component

    def remove(self, ref: str) -> Optional[PlacedComponent]:
        self._module_positions.pop(ref, None)
        return self._placements.pop(ref, None)

    def get_placement(self, ref: str) -> Optional[PlacedComponent]:
        return self._placements.get(ref)

    @property
    def placements(self) -> Dict[str, PlacedComponent]:
        return dict(self._placements)

    # ------------------------------------------------------------------
    # Dynamic state: wires
    # ------------------------------------------------------------------

    def add_wire(self, h1: Hole, h2: Hole, color: str = '#e8c020',
                 style: str = 'jumper') -> Wire:
        w = Wire(h1, h2, color, style=style if style in WIRE_STYLES else 'jumper')
        self._wires.append(w)
        return w

    def remove_wire(self, wire: Wire) -> bool:
        try:
            self._wires.remove(wire)
            return True
        except ValueError:
            return False

    def wire_at(self, h1: Hole, h2: Hole) -> Optional[Wire]:
        for w in self._wires:
            if (w.h1 == h1 and w.h2 == h2) or (w.h1 == h2 and w.h2 == h1):
                return w
        return None

    @property
    def wires(self) -> List[Wire]:
        return list(self._wires)

    # ------------------------------------------------------------------
    # Connectivity
    # ------------------------------------------------------------------

    def _static_connectivity(self) -> UnionFind:
        """UnionFind of the bare board (static strips/rails minus track cuts),
        cached per cut-set — re-unioning a few thousand stripboard links on
        every repaint was the dominant cost of the live ratsnest preview."""
        key = frozenset(self._cuts)
        cached = getattr(self, '_static_uf_cache', None)
        if cached is not None and cached[0] == key and cached[1] is self._static:
            return cached[2]
        uf = UnionFind()
        broken = self._broken_links() if self._cuts else None
        for h1, h2 in self._static:
            if broken and frozenset((h1, h2)) in broken:
                continue
            uf.union(h1, h2)
        for x in list(uf._parent):   # flatten so later finds are O(1)
            uf.find(x)
        self._static_uf_cache = (key, self._static, uf)
        return uf

    def build_connectivity(self) -> UnionFind:
        """Build full connectivity graph from current state."""
        base = self._static_connectivity()
        uf = UnionFind()
        uf._parent = dict(base._parent)
        uf._rank = dict(base._rank)
        for w in self._wires:
            uf.union(w.h1, w.h2)
        return uf

    # ------------------------------------------------------------------
    # Stripboard track cuts
    # ------------------------------------------------------------------

    def strip_axis(self) -> str:
        """Direction strips run in: 'h' or 'v'. Perfboard bus strips are 'h'."""
        if self.proto is not None and self.layout == 'stripboard':
            return self.proto.strip_dir
        return 'h'

    def strip_next(self, hole: GridHole) -> GridHole:
        if self.strip_axis() == 'h':
            return GridHole(hole.col + 1, hole.row)
        return GridHole(hole.col, hole.row + 1)

    def strip_prev(self, hole: GridHole) -> Optional[GridHole]:
        if self.strip_axis() == 'h':
            return GridHole(hole.col - 1, hole.row) if hole.col > 1 else None
        return GridHole(hole.col, hole.row - 1) if hole.row > 1 else None

    def is_strip_hole(self, hole: Hole) -> bool:
        """True if the hole sits on factory copper strip (where cuts make sense)."""
        return hole in self._strip_holes

    def has_strip_link(self, h1: Hole, h2: Hole) -> bool:
        """True if bare-board copper joins h1 to h2 directly (ignoring cuts)."""
        if not (isinstance(h1, GridHole) and isinstance(h2, GridHole)):
            return False
        if h1 not in self._strip_holes or h2 not in self._strip_holes:
            return False
        a, b = (h1, h2) if (h1.col, h1.row) < (h2.col, h2.row) else (h2, h1)
        if self.strip_next(a) != b:
            return False
        seg = self.proto.segment if (self.proto and self.layout == 'stripboard') else 0
        if seg:
            pos = a.col if self.strip_axis() == 'h' else a.row
            if pos % seg == 0:
                return False
        return True

    def _broken_links(self) -> Set[frozenset]:
        broken: Set[frozenset] = set()
        for cut in self._cuts:
            h = GridHole(cut.col, cut.row)
            nxt = self.strip_next(h)
            broken.add(frozenset((h, nxt)))
            if cut.at_hole:
                prv = self.strip_prev(h)
                if prv is not None:
                    broken.add(frozenset((prv, h)))
        return broken

    def add_cut(self, cut: StripCut) -> bool:
        if cut in self._cuts:
            return False
        self._cuts.add(cut)
        return True

    def remove_cut(self, cut: StripCut) -> bool:
        if cut in self._cuts:
            self._cuts.discard(cut)
            return True
        return False

    def toggle_cut(self, cut: StripCut) -> bool:
        """Add the cut if absent, remove it if present. Returns True if it now exists."""
        if cut in self._cuts:
            self._cuts.discard(cut)
            return False
        self._cuts.add(cut)
        return True

    def clear_cuts(self) -> None:
        self._cuts.clear()

    @property
    def cuts(self) -> Set[StripCut]:
        return set(self._cuts)

    # ------------------------------------------------------------------
    # Terminal net assignments
    # ------------------------------------------------------------------

    def assign_terminal(self, terminal_name: str, net_name: str) -> None:
        """Assign a schematic net to a physical binding post terminal.
        Pass net_name='' to clear the assignment."""
        assert terminal_name in TERMINAL_NAMES, f"Unknown terminal {terminal_name!r}"
        if net_name:
            self._terminal_nets[terminal_name] = net_name
        else:
            self._terminal_nets.pop(terminal_name, None)

    def get_terminal_net(self, terminal_name: str) -> Optional[str]:
        return self._terminal_nets.get(terminal_name)

    @property
    def terminal_nets(self) -> Dict[str, str]:
        return dict(self._terminal_nets)

    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Instrument probes
    # ------------------------------------------------------------------

    def place_probe(self, name: str, hole: Hole) -> None:
        if name in PROBE_NAMES:
            self._probe_holes[name] = hole

    def remove_probe(self, name: str) -> None:
        if name in self._probe_holes:
            self._probe_holes[name] = None
            self._probe_offsets[name] = (0, 0)

    def get_probe_hole(self, name: str) -> Optional[Hole]:
        return self._probe_holes.get(name)

    def assign_probe_net(self, name: str, net: str) -> None:
        if name in PROBE_NAMES:
            self._probe_nets[name] = net

    def get_probe_net(self, name: str) -> str:
        return self._probe_nets.get(name, '')

    def set_probe_label_offset(self, name: str, dx: int, dy: int) -> None:
        if name in PROBE_NAMES:
            self._probe_offsets[name] = (dx, dy)

    def get_probe_label_offset(self, name: str) -> Tuple[int, int]:
        return self._probe_offsets.get(name, (0, 0))

    @property
    def probe_holes(self) -> Dict[str, Optional[Hole]]:
        return dict(self._probe_holes)

    @property
    def probe_nets(self) -> Dict[str, str]:
        return dict(self._probe_nets)

    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Module positions (free-floating PCB boards)
    # ------------------------------------------------------------------

    def set_module_position(self, ref: str, mx: int, my: int) -> None:
        self._module_positions[ref] = (mx, my)

    def get_module_position(self, ref: str) -> Optional[Tuple[int, int]]:
        return self._module_positions.get(ref)

    @property
    def module_positions(self) -> Dict[str, Tuple[int, int]]:
        return dict(self._module_positions)

    # ------------------------------------------------------------------

    def hole_for_pin(self, ref: str, pin: int) -> Optional[Hole]:
        p = self._placements.get(ref)
        return p.pin_holes.get(pin) if p else None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def is_hole_occupied(self, hole: Hole) -> bool:
        """True if any placed component has a pin at this hole."""
        for p in self._placements.values():
            if hole in p.pin_holes.values():
                return True
        return False

    def occupied_holes(self) -> Set[Hole]:
        holes: Set[Hole] = set()
        for p in self._placements.values():
            holes.update(p.pin_holes.values())
        return holes
