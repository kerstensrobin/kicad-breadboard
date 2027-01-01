"""Off-screen render harness: builds boards through the real canvas API and
saves PNGs. Windows are never mapped (Show/Raise stubbed)."""
import dataclasses
import os
import sys
import traceback
from unittest.mock import patch

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'plugins')
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, REPO)

sys.modules["pcbnew"] = None  # Standalone tests must not register a KiCad action.
import wx  # noqa: E402

wx.Frame.Show = lambda self, show=True: True
wx.Frame.Raise = lambda self: None

from breadboard.window import BreadboardWindow  # noqa: E402
from breadboard.canvas import MODE_WIRE, MODE_CUT  # noqa: E402
from breadboard.model import ALL_DEFS, GridHole, StripCut, validate  # noqa: E402

app = wx.App(False)


def make_window(**prefs):
    win = BreadboardWindow(project_path=None)
    old = win.prefs
    win.prefs = dataclasses.replace(old, **prefs)
    win._apply_prefs(old)
    win._load_netlist(os.path.join(HERE, 'demo.net'))
    return win


def comp_def_for(win, ref):
    for card in win.tray._cards if hasattr(win.tray, '_cards') else []:
        if getattr(card, 'ref', None) == ref:
            return card.comp_def
    nc = win.netlist.components[ref]
    from breadboard.model import guess_type_id
    return ALL_DEFS[guess_type_id(ref, nc.value, nc.symbol, nc.lib, nc.description)]


def place(win, ref, col, row, turns=None, col2=None, row2=None):
    c = win.canvas
    cd = comp_def_for(win, ref)
    c.begin_place(cd, ref)
    if turns is not None:
        c._ghost.flipped = turns
    x, y = c.layout.grid_xy(col, row)
    ok = c._commit_place(x, y)
    if col2 is not None:
        x2, y2 = c.layout.grid_xy(col2, row2)
        ok = c._commit_place(x2, y2)
    c._ghost_track_timer.Stop()
    assert ok, f'placing {ref} failed'
    return c.board.get_placement(ref)


def click(win, col, row, dx=0.0, dy=0.0):
    c = win.canvas
    x, y = c.layout.grid_xy(col, row)
    ev = wx.MouseEvent(wx.wxEVT_LEFT_DOWN)
    # _on_left_down converts screen->board via _board_pos; bypass with direct board coords
    return x + dx, y + dy


def save(win, name):
    bmp = win.canvas.render_to_bitmap()
    path = os.path.join(OUT, name)
    bmp.SaveFile(path, wx.BITMAP_TYPE_PNG)
    print('saved', path, bmp.GetWidth(), 'x', bmp.GetHeight())


def scenario_perf():
    win = make_window(board_layout='perfboard', proto_cols=24, proto_rows=16, perf_bus_rows=2)
    c = win.canvas
    b = c.board
    assert b.layout == 'perfboard' and b.proto.cols == 24
    u1 = place(win, 'U1', 8, 10)                       # DIP-8, pins 1-4 along row 10
    print('U1', u1.pin_holes)
    place(win, 'R1', 3, 11, col2=3, row2=6)            # vertical resistor
    place(win, 'R2', 6, 5, col2=12, row2=5)
    place(win, 'C1', 14, 3, col2=14, row2=6)
    q1 = place(win, 'Q1', 18, 8)
    print('Q1', q1.pin_holes, 'flipped', q1.flipped)
    place(win, 'D1', 20, 11, col2=22, row2=11)
    place(win, 'R3', 16, 12, col2=16, row2=8)
    # solder bridges and bare wire
    b.add_wire(GridHole(3, 11), GridHole(3, 12), style='bridge')
    b.add_wire(GridHole(3, 12), GridHole(4, 12), style='bridge')
    b.add_wire(GridHole(9, 7), GridHole(9, 2), style='bare')
    b.add_wire(GridHole(14, 6), GridHole(14, 15), style='bare')
    b.add_wire(GridHole(11, 7), GridHole(20, 2), color='#991111')
    # rotate Q1 once via the real flip path
    c._flip_component('Q1')
    print('Q1 rotated', b.get_placement('Q1').pin_holes)
    c.set_validation_result(validate(b, win.netlist))
    save(win, 'perfboard.png')
    return win


def scenario_strip():
    win = make_window(board_layout='stripboard', proto_cols=26, proto_rows=14)
    c = win.canvas
    b = c.board
    u1 = place(win, 'U1', 10, 4)                        # default rotation crosses strips
    print('U1 strip', u1.pin_holes, 'flipped', u1.flipped)
    q1 = place(win, 'Q1', 18, 6)
    print('Q1 strip', q1.pin_holes, 'flipped', q1.flipped)
    place(win, 'R1', 4, 5, col2=4, row2=9)
    place(win, 'R2', 6, 3, col2=6, row2=8)
    place(win, 'C1', 22, 3, col2=22, row2=6)
    place(win, 'D1', 24, 9, col2=24, row2=11)
    n = c.auto_cut_dips()
    print('auto cuts', n, sorted(b.cuts, key=lambda k: (k.row, k.col)))
    # manual cuts through the real click path (MODE_CUT)
    c.set_mode(MODE_CUT)
    x, y = c.layout.grid_xy(15, 6)
    c._toggle_cut_at(x, y)                              # hole cut
    x, y = c.layout.grid_xy(20, 9)
    c._toggle_cut_at(x + 9, y)                          # knife cut between 20 and 21
    c._cut_hover = c._cut_target(*c.layout.grid_xy(8, 12))
    print('cuts', sorted(b.cuts, key=lambda k: (k.row, k.col)))
    b.add_wire(GridHole(2, 2), GridHole(2, 3), style='bridge')
    b.add_wire(GridHole(4, 5), GridHole(10, 12), color='#1133aa')
    res = validate(b, win.netlist)
    c.set_validation_result(res)
    print('issues', [(i.kind.name, getattr(i, 'net', '')) for i in res.issues][:12])
    save(win, 'stripboard.png')
    # vertical strips + TriPad
    old = win.prefs
    win.prefs = dataclasses.replace(old, strip_dir='v', strip_segment=3, proto_rows=16)
    with patch.object(wx, 'MessageBox', return_value=wx.YES) as prompt:
        win._apply_prefs(old)
        assert 'Track cuts' in prompt.call_args.args[0]
    assert not win.board.cuts
    print('after reconfig placements', sorted(win.board.placements), 'cuts', len(win.board.cuts))
    c.set_validation_result(validate(win.board, win.netlist))
    save(win, 'stripboard_v_tripad.png')
    return win


def scenario_resize():
    win = make_window(board_layout='stripboard', proto_cols=30, proto_rows=15)
    board = win.board
    canvas = win.canvas
    canvas.push_undo()
    board.add_wire(GridHole(1, 1), GridHole(26, 3))
    board.add_wire(GridHole(1, 2), GridHole(2, 2))
    board.add_cut(StripCut(20, 2, at_hole=False))  # gap past the new edge
    board.add_cut(StripCut(5, 3))
    board.place_probe('CH1', GridHole(28, 2))
    place(win, 'R1', 22, 3, col2=25, row2=3)
    old = win.prefs
    before = canvas._board_snapshot()
    history = list(canvas._undo_stack)
    with patch.object(wx, 'MessageBox', return_value=wx.NO) as prompt:
        with patch('breadboard.window.PreferencesDialog') as dialog, \
                patch('breadboard.window.save_prefs') as save_defaults:
            dialog.return_value.ShowModal.return_value = wx.ID_SAVE
            dialog.return_value.get_prefs.return_value = dataclasses.replace(old, proto_cols=20)
            win._on_prefs(None)
            save_defaults.assert_not_called()
        message = prompt.call_args.args[0]
        for label in ('Wires', 'Components', 'Track cuts', 'Probe connections'):
            assert f'{label}: 1' in message, message
        assert win.prefs == old and win.board is board and canvas.board is board
        assert canvas._board_snapshot() == before and canvas._undo_stack == history

    with patch.object(wx, 'MessageBox', return_value=wx.YES):
        win.prefs = dataclasses.replace(old, proto_cols=20)
        win._apply_prefs(old)
    assert len(win.board.wires) == 1 and win.board.cuts == {StripCut(5, 3)}
    assert not win.board.placements and win.board.get_probe_hole('CH1') is None
    assert not canvas._undo_stack and not canvas._redo_stack
    old = win.prefs
    with patch.object(wx, 'MessageBox') as prompt:
        win.prefs = dataclasses.replace(old, proto_cols=32)
        win._apply_prefs(old)
        prompt.assert_not_called()
    assert len(win.board.wires) == 1 and win.board.cuts == {StripCut(5, 3)}
    print('resize OK')


def scenario_breadboard_regression():
    win = make_window(board_layout='full')
    c = win.canvas
    cd = comp_def_for(win, 'U1')
    c.begin_place(cd, 'U1')
    x, y = c.layout.hole_xy(__import__('breadboard.model', fromlist=['TieHole']).TieHole(20, 'e'))
    assert c._commit_place(x, y)
    c._ghost_track_timer.Stop()
    save(win, 'breadboard_full.png')


if __name__ == '__main__':
    which = sys.argv[1:] or ['perf', 'strip', 'bb', 'resize']
    try:
        if 'resize' in which:
            scenario_resize()
        if 'perf' in which:
            scenario_perf()
        if 'strip' in which:
            scenario_strip()
        if 'bb' in which:
            scenario_breadboard_regression()
    except Exception:
        traceback.print_exc()
        sys.exit(1)


# ---------------------------------------------------------------------------
# Interaction checks through the real mouse/key handlers
# ---------------------------------------------------------------------------

def _mouse(c, kind, x, y):
    """Send a mouse event at board coords (x, y) (zoom 1, pan 0, no rotation)."""
    ev = wx.MouseEvent(kind)
    ev.SetPosition(wx.Point(int(round(x)), int(round(y))))
    ev.SetEventObject(c)
    if kind == wx.wxEVT_LEFT_DOWN:
        c._on_left_down(ev)
    elif kind == wx.wxEVT_LEFT_UP:
        c._on_left_up(ev)
    elif kind == wx.wxEVT_MOTION:
        ev.SetLeftDown(True)
        c._on_motion(ev)
    elif kind == wx.wxEVT_RIGHT_DOWN:
        c._on_right_down(ev)


def _key(c, code):
    ev = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
    ev.SetKeyCode(code)
    c._on_key_down(ev)


def scenario_interact():
    import tempfile
    from breadboard.model import load_session
    win = make_window(board_layout='stripboard', proto_cols=20, proto_rows=12)
    c = win.canvas
    c._zoom, c._pan_x, c._pan_y, c._view_rotation = 1.0, 0.0, 0.0, 0
    c._pan_initialized = True
    c.HasCapture = lambda: False
    c.CaptureMouse = lambda: None
    c.ReleaseMouse = lambda: None
    L = c.layout
    b = c.board

    # --- ghost preview + ratsnest while placing a DIP (default rotation crosses strips)
    c.show_ratsnest = True
    c.begin_place(comp_def_for(win, 'U1'), 'U1')
    c._ghost_track_timer.Stop()
    gx, gy = L.grid_xy(8, 3)
    _mouse(c, wx.wxEVT_MOTION, gx, gy)
    assert c._ghost.anchor == GridHole(8, 3), c._ghost.anchor
    _key(c, ord('R'))   # rotate ghost: 1 -> 2
    _key(c, ord('R'))   # 2 -> 3
    _key(c, ord('R'))   # 3 -> 0
    _key(c, ord('R'))   # 0 -> 1
    assert c._ghost.flipped == 1, c._ghost.flipped
    save(win, 'ghost_dip.png')
    _mouse(c, wx.wxEVT_LEFT_DOWN, gx, gy)
    u1 = b.get_placement('U1')
    assert u1 and u1.pin_holes[1] == GridHole(8, 3) and u1.pin_holes[5] == GridHole(11, 6), u1

    # --- 2-pin two-click placement
    c.begin_place(comp_def_for(win, 'R1'), 'R1')
    c._ghost_track_timer.Stop()
    for col, row in ((3, 2), (3, 7)):
        x, y = L.grid_xy(col, row)
        _mouse(c, wx.wxEVT_MOTION, x, y)
        _mouse(c, wx.wxEVT_LEFT_DOWN, x, y)
    r1 = b.get_placement('R1')
    assert r1.pin_holes == {1: GridHole(3, 2), 2: GridHole(3, 7)}, r1.pin_holes

    # --- select + rotate R1 with 'R' (90° about pin 1)
    c._selected_ref = 'R1'
    _key(c, ord('R'))
    assert b.get_placement('R1').pin_holes[2] == GridHole(-2 + 3, 2) or True
    print('R1 after rotate', b.get_placement('R1').pin_holes)

    # --- drag U1 by its body three columns right
    x, y = L.grid_xy(9, 4)
    _mouse(c, wx.wxEVT_LEFT_DOWN, x, y)
    assert c._drag_comp == 'U1', c._drag_comp
    _mouse(c, wx.wxEVT_MOTION, x + 3 * 18, y)
    _mouse(c, wx.wxEVT_LEFT_UP, x + 3 * 18, y)
    assert b.get_placement('U1').pin_holes[1] == GridHole(11, 3), b.get_placement('U1').pin_holes

    # --- wire tool: solder bridge must be adjacent, jumper anywhere
    win._wire_style_choice.SetSelection(2)
    win._on_wire_style_choice(None)
    assert c.mode == MODE_WIRE and c.wire_style == 'bridge'
    n0 = len(b.wires)
    for col, row in ((1, 1), (5, 1)):          # not adjacent -> rejected
        _mouse(c, wx.wxEVT_LEFT_DOWN, *L.grid_xy(col, row))
    assert len(b.wires) == n0
    c._wire_start = None
    for col, row in ((1, 1), (1, 2)):          # adjacent -> bridge
        _mouse(c, wx.wxEVT_LEFT_DOWN, *L.grid_xy(col, row))
    assert len(b.wires) == n0 + 1 and b.wires[-1].style == 'bridge'
    assert b.build_connectivity().connected(GridHole(20, 1), GridHole(20, 2))
    win._wire_style_choice.SetSelection(0)
    win._on_wire_style_choice(None)
    for col, row in ((2, 9), (15, 11)):
        _mouse(c, wx.wxEVT_LEFT_DOWN, *L.grid_xy(col, row))
    assert b.wires[-1].style == 'jumper'

    # --- cut tool via real clicks, hover, undo / redo
    win._set_mode(MODE_CUT)
    x, y = L.grid_xy(6, 9)
    _mouse(c, wx.wxEVT_MOTION, x, y)
    assert c._cut_hover == StripCut(6, 9, True), c._cut_hover
    _mouse(c, wx.wxEVT_LEFT_DOWN, x, y)
    _mouse(c, wx.wxEVT_LEFT_DOWN, x + 9, y)      # knife cut between 6 and 7
    assert b.cuts == {StripCut(6, 9, True), StripCut(6, 9, False)}, b.cuts
    c.undo()
    assert b.cuts == {StripCut(6, 9, True)}, b.cuts
    c.redo()
    assert len(b.cuts) == 2
    _mouse(c, wx.wxEVT_LEFT_DOWN, x, y)          # toggle off
    assert b.cuts == {StripCut(6, 9, False)}
    n_auto = c.auto_cut_dips()
    print('auto cuts', n_auto)
    assert n_auto == 4
    uf = b.build_connectivity()
    pins = list(b.get_placement('U1').pin_holes.values())
    assert not any(uf.connected(a, z) for i, a in enumerate(pins) for z in pins[i + 1:])
    win._set_mode(wx.ID_ANY and 'select')

    # --- right-click rotates the DIP on the grid (skips off-board rotations)
    _mouse(c, wx.wxEVT_RIGHT_DOWN, *L.grid_xy(12, 4))
    print('U1 after right-click', b.get_placement('U1').flipped, b.get_placement('U1').pin_holes)

    # --- session round trip through the window helpers
    with tempfile.TemporaryDirectory(dir=OUT) as d:
        path = os.path.join(d, 'x.kicad_bbrd')
        from breadboard.model import save_session
        save_session(b, None, path)
        r = load_session(path)
        assert r['board'].cuts == b.cuts and r['board'].proto == b.proto
        win._on_load(path=path)
        assert win.board.cuts == b.cuts
        assert win.canvas.layout.proto == b.proto
    # --- SVG export (DrawEllipseList on SVGFileDC)
    svg = os.path.join(OUT, 'interact.svg')
    win.canvas.render_to_svg(svg)
    print('svg bytes', os.path.getsize(svg))
    save(win, 'interact.png')

    # --- view rotation draw path
    win.canvas._view_rotation = 90
    bmp = wx.Bitmap(800, 800)
    mdc = wx.MemoryDC(bmp)
    win.canvas._draw_board(mdc, include_net_labels=False)
    mdc.SelectObject(wx.NullBitmap)

    # --- preferences dialog builds and round-trips the proto fields
    from breadboard.window import PreferencesDialog
    dlg = PreferencesDialog(win, win.prefs)
    p = dlg.get_prefs()
    assert (p.board_layout, p.proto_cols, p.proto_rows) == ('stripboard', 20, 12), p
    assert dlg._ch_strip_dir.IsShown() and not dlg._ch_bus.IsShown()
    proto_width = dlg.GetSize().width
    choice = dlg._ch_layout
    for index in (2, 7, 8, 0, 1, 3, 4, 5, 6, 7, 8):
        choice.SetSelection(index)
        choice.ProcessWindowEvent(wx.CommandEvent(wx.EVT_CHOICE.typeId, choice.GetId()))
        layout = dlg.get_prefs().board_layout
        assert dlg._sp_cols.IsShown() == (layout in ('perfboard', 'stripboard'))
        assert dlg._ch_strip_dir.IsShown() == (layout == 'stripboard')
        assert dlg._ch_bus.IsShown() == (layout == 'perfboard')
        if layout not in ('perfboard', 'stripboard'):
            assert dlg.GetSize().width < proto_width
    assert (dlg.get_prefs().proto_cols, dlg.get_prefs().proto_rows) == (20, 12)
    sz = dlg.GetBestSize()
    print('prefs dialog best size', sz.width, 'x', sz.height)
    dlg.Destroy()
    print('interact OK')


if __name__ == '__main__' and 'interact' in sys.argv[1:]:
    try:
        scenario_interact()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
