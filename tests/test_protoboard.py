"""Model-level tests for the perfboard / stripboard additions.

Run from the repo root:  python3 -m pytest tests  (or: python3 tests/test_protoboard.py)
No wxPython needed — only the model package is imported.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'plugins'))

from breadboard.model import (  # noqa: E402
    Breadboard, PlacedComponent, GridHole, ProtoSpec, StripCut, ALL_DEFS,
    grid_place, grid_anchor_pin, auto_dip_cuts, dip_row_span, default_turns,
    save_session, load_session, grid_row_label,
)


def connected(board, a, b):
    return board.build_connectivity().connected(a, b)


def test_row_labels():
    assert grid_row_label(1) == 'A'
    assert grid_row_label(26) == 'Z'
    assert grid_row_label(27) == 'AA'
    assert repr(GridHole(12, 3)) == 'C12'


def test_perfboard_pads_are_isolated():
    b = Breadboard('perfboard', proto=ProtoSpec(10, 8))
    assert not connected(b, GridHole(1, 1), GridHole(2, 1))
    b.add_wire(GridHole(1, 1), GridHole(2, 1), style='bridge')
    assert connected(b, GridHole(1, 1), GridHole(2, 1))


def test_perfboard_bus_rows():
    b = Breadboard('perfboard', proto=ProtoSpec(10, 8, bus_rows=2))
    assert b.bus_rows() == [1, 2, 8, 7]
    assert connected(b, GridHole(1, 1), GridHole(10, 1))
    assert connected(b, GridHole(1, 7), GridHole(10, 7))
    assert not connected(b, GridHole(1, 1), GridHole(1, 2))
    assert not connected(b, GridHole(1, 3), GridHole(2, 3))


def test_stripboard_strips_and_cuts():
    b = Breadboard('stripboard', proto=ProtoSpec(12, 6))
    a, c = GridHole(1, 2), GridHole(12, 2)
    assert connected(b, a, c)
    assert not connected(b, GridHole(1, 2), GridHole(1, 3))
    # knife cut between 5 and 6
    b.add_cut(StripCut(5, 2, at_hole=False))
    assert not connected(b, a, c)
    assert connected(b, GridHole(1, 2), GridHole(5, 2))
    assert connected(b, GridHole(6, 2), GridHole(12, 2))
    # spot-face cut at hole 9 isolates it
    b.add_cut(StripCut(9, 2, at_hole=True))
    assert not connected(b, GridHole(8, 2), GridHole(9, 2))
    assert not connected(b, GridHole(9, 2), GridHole(10, 2))
    assert connected(b, GridHole(6, 2), GridHole(8, 2))
    # toggle removes
    assert b.toggle_cut(StripCut(5, 2, at_hole=False)) is False
    assert connected(b, GridHole(1, 2), GridHole(8, 2))


def test_vertical_strips_and_segments():
    b = Breadboard('stripboard', proto=ProtoSpec(6, 9, strip_dir='v', segment=3))
    assert connected(b, GridHole(2, 1), GridHole(2, 3))
    assert not connected(b, GridHole(2, 3), GridHole(2, 4))   # TriPad break
    assert not connected(b, GridHole(2, 1), GridHole(3, 1))
    assert b.has_strip_link(GridHole(2, 1), GridHole(2, 2))
    assert not b.has_strip_link(GridHole(2, 3), GridHole(2, 4))


def test_dip_placement_and_rotation():
    spec = ProtoSpec(20, 20)
    dip8 = ALL_DEFS['TL081']
    assert grid_anchor_pin(dip8) == 1
    pins = grid_place(dip8, GridHole(5, 10), 0, spec)
    assert pins[1] == GridHole(5, 10) and pins[4] == GridHole(8, 10)
    assert pins[5] == GridHole(8, 7) and pins[8] == GridHole(5, 7)
    pins = grid_place(dip8, GridHole(5, 5), 1, spec)       # 90° CW: pins run down
    assert pins[1] == GridHole(5, 5) and pins[4] == GridHole(5, 8)
    assert pins[5] == GridHole(8, 8) and pins[8] == GridHole(8, 5)
    try:
        grid_place(dip8, GridHole(19, 10), 0, spec)
        assert False, 'should not fit'
    except IndexError:
        pass
    assert len(grid_place(dip8, GridHole(19, 10), 0, spec, lenient=True)) == 4


def test_dip_span_from_footprint():
    dip8 = ALL_DEFS['TL081']
    assert dip_row_span(dip8, 'Package_DIP:DIP-8_W7.62mm') == 3
    assert dip_row_span(dip8, 'Package_DIP:DIP-40_W15.24mm') == 6
    assert dip_row_span(dip8, '') == 3


def test_auto_dip_cuts_isolate_pins():
    b = Breadboard('stripboard', proto=ProtoSpec(20, 12))
    dip8 = ALL_DEFS['TL081']
    turns = default_turns(b, dip8)
    assert turns == 1
    pins = grid_place(dip8, GridHole(5, 3), turns, b.proto)
    b.place(PlacedComponent('U1', 'TL081', pins, flipped=turns))
    for cut in auto_dip_cuts(b, pins):
        b.add_cut(cut)
    uf = b.build_connectivity()
    holes = list(pins.values())
    for i, h1 in enumerate(holes):
        for h2 in holes[i + 1:]:
            assert not uf.connected(h1, h2), (h1, h2)
    # outer strip ends are still connected to their pin
    assert uf.connected(pins[1], GridHole(1, 3))
    assert uf.connected(pins[8], GridHole(20, 3))


def test_session_roundtrip():
    b = Breadboard('stripboard', proto=ProtoSpec(25, 15, strip_dir='v', segment=4))
    b.add_cut(StripCut(3, 4, True))
    b.add_cut(StripCut(7, 1, False))
    b.place(PlacedComponent('R1', 'R', {1: GridHole(2, 2), 2: GridHole(2, 7)}))
    b.add_wire(GridHole(1, 1), GridHole(2, 1), style='bridge')
    b.add_wire(GridHole(4, 4), GridHole(9, 4), style='bare')
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 's.kicad_bbrd')
        save_session(b, None, path)
        r = load_session(path)
    b2 = r['board']
    assert r['board_layout'] == 'stripboard'
    assert b2.proto == b.proto
    assert b2.cuts == b.cuts
    assert b2.placements['R1'].pin_holes == {1: GridHole(2, 2), 2: GridHole(2, 7)}
    assert sorted(w.style for w in b2.wires) == ['bare', 'bridge']


def test_breadboard_rail_split_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'rails.kicad_bbrd')
        for split in (False, True):
            save_session(Breadboard(layout='half', rail_split=split), None, path)
            restored = load_session(path)['board']
            assert restored.rail_split is split
            assert restored.proto is None


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print('ok', name)
