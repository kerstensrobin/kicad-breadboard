"""
Component placement on prototype-board grids (perfboard / stripboard).

The breadboard layouts place parts relative to tie-strip rows 'a'–'j' and the
centre gap (see components.PinOffset.resolve). A prototype board has neither:
it is a plain cols x rows grid of GridHole addresses. This module maps every
ComponentDef onto that grid:

  * Each pin gets a grid offset (dx, dy) from an anchor pin at (0, 0).
      - single-bank parts (TO-92, POT, switches …): (col_delta, row_delta)
      - DIP ICs: pins 1..n/2 (cross_gap=True) run along the anchor row,
        pins n/2+1..n (cross_gap=False) run back along the row `span` rows
        above — so pin 1 sits lower-left, exactly as on the breadboard view.
  * The offsets are rotated in 90° clockwise steps (turns 0–3, screen
    coordinates with y pointing down), the same convention PinOffset.resolve
    uses for its quad_rotate mode — so the existing TO-92 / POT / slider
    renderers, which read `PlacedComponent.flipped` as turns, draw correctly.

The anchor pin is whichever pin has offset (0, 0): pin 1 for DIPs and most
parts, but e.g. pin 3 for an E-B-C transistor variant.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from .breadboard import GridHole, ProtoSpec, StripCut

_FP_WIDTH_RE = re.compile(r'_W(\d+(?:\.\d+)?)mm', re.IGNORECASE)


def dip_row_span(comp_def, footprint: str = '') -> int:
    """Rows between the two pin rows of a DIP (0.1" grid units).

    Uses the KiCad footprint's row width when present (DIP-8_W7.62mm -> 3,
    DIP-40_W15.24mm -> 6); otherwise 0.3" for up to 28 pins and 0.6" above.
    """
    m = _FP_WIDTH_RE.search(footprint or '')
    if m:
        span = int(round(float(m.group(1)) / 2.54))
        if 2 <= span <= 12:
            return span
    return 6 if comp_def.pin_count > 28 else 3


def grid_offsets(comp_def, span: int = 3) -> Dict[int, Tuple[int, int]]:
    """Unrotated (dx, dy) grid offset of every pin, anchor pin at (0, 0)."""
    if comp_def.is_dip:
        return {pin: (off.col_delta, 0 if off.cross_gap else -span)
                for pin, off in comp_def.pin_offsets.items()}
    return {pin: (off.col_delta, off.row_delta)
            for pin, off in comp_def.pin_offsets.items()}


def rotate_offset(dx: int, dy: int, turns: int) -> Tuple[int, int]:
    """Rotate (dx, dy) by `turns` x 90° clockwise on screen (y down)."""
    for _ in range(turns % 4):
        dx, dy = -dy, dx
    return dx, dy


def default_turns(board, comp_def) -> int:
    """Initial rotation for a part placed on a grid board. On stripboard the
    pins of a multi-pin part should cross the strips (otherwise they'd all be
    shorted together), so start rotated when strips run horizontally."""
    if board.layout == 'stripboard' and board.strip_axis() == 'h' \
            and not comp_def.is_module and comp_def.pin_count >= 3:
        return 1
    return 0


def grid_anchor_pin(comp_def) -> Optional[int]:
    """The pin whose unrotated offset is (0, 0) — the hole the mouse snaps to."""
    for pin, off in comp_def.pin_offsets.items():
        if off.col_delta == 0 and off.row_delta == 0 and (
                not comp_def.is_dip or off.cross_gap):
            return pin
    return min(comp_def.pin_offsets) if comp_def.pin_offsets else None


def grid_place(comp_def, anchor: GridHole, turns: int, spec: ProtoSpec,
               span: int = 3, lenient: bool = False) -> Dict[int, GridHole]:
    """Resolve every pin of comp_def onto the grid with the anchor pin at
    `anchor`, rotated `turns` x 90° CW. Raises IndexError if a pin falls off
    the board (unless lenient, which just omits that pin)."""
    result: Dict[int, GridHole] = {}
    for pin, (dx, dy) in grid_offsets(comp_def, span).items():
        rx, ry = rotate_offset(dx, dy, turns)
        col, row = anchor.col + rx, anchor.row + ry
        if not (1 <= col <= spec.cols and 1 <= row <= spec.rows):
            if lenient:
                continue
            raise IndexError(f'pin {pin} lands off the board at ({col}, {row})')
        result[pin] = GridHole(col, row)
    return result


def auto_dip_cuts(board, pin_holes: Dict[int, GridHole]) -> List[StripCut]:
    """Track cuts that isolate the two pin rows of a DIP sitting across
    stripboard strips: for every strip that carries a pin from each side, cut
    it midway between every pair of pins on it (a knife cut for an odd gap such
    as the usual 3-hole 0.3" span or two adjacent pins, a spot-face cut on the
    middle hole for an even gap)."""
    if board.proto is None:
        return []
    axis = board.strip_axis()
    by_strip: Dict[int, List[int]] = {}
    for hole in pin_holes.values():
        if not isinstance(hole, GridHole) or not board.is_strip_hole(hole):
            continue
        strip, pos = (hole.row, hole.col) if axis == 'h' else (hole.col, hole.row)
        by_strip.setdefault(strip, []).append(pos)
    cuts: List[StripCut] = []
    for strip, positions in by_strip.items():
        positions = sorted(set(positions))
        for a, b in zip(positions, positions[1:]):
            mid2 = a + b          # twice the midpoint
            if mid2 % 2 == 0:     # even gap → hole cut on the middle hole
                pos, at_hole = mid2 // 2, True
            else:                 # odd gap → knife cut between the two middle holes
                pos, at_hole = mid2 // 2, False
            col, row = (pos, strip) if axis == 'h' else (strip, pos)
            cuts.append(StripCut(col, row, at_hole))
    return cuts
