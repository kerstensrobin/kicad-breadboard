"""Both views must edit the same holes, cuts and wire bends."""
import os
from unittest.mock import patch
import harness
import wx
from breadboard.model import ALL_DEFS, GridHole, PlacedComponent, StripCut
from breadboard.window import MODE_CUT, MODE_SELECT

def check_side_label(canvas, side):
    # Exercise the actual paint path, including rotation, on an off-screen DC.
    canvas.SetSize((720, 440))
    for angle in (0, 90):
        canvas._view_rotation = angle
        bmp = wx.Bitmap(720, 440)
        dc = wx.MemoryDC(bmp)
        with patch('wx.AutoBufferedPaintDC', return_value=dc), patch.object(
                dc, 'DrawText', wraps=dc.DrawText) as draw:
            canvas._on_paint(None)
            text, x, y = draw.call_args.args
            assert text == side and x > 450 and y > 380
        dc.SelectObject(wx.NullBitmap)
        if not angle:
            bmp.SaveFile(os.path.join(harness.OUT, side.split()[0] + '-view.png'),
                         wx.BITMAP_TYPE_PNG)
    canvas._view_rotation = 0


for layout, axis in [('perfboard', 'h'), ('stripboard', 'h'), ('stripboard', 'v')]:
    win = harness.make_window(board_layout=layout, proto_cols=20, proto_rows=12,
                              strip_dir=axis, perf_bus_rows=0)
    c = win.canvas
    c._zoom, c._pan_x, c._pan_y = 1., 0., 0.
    c._pan_initialized = True
    c.netlist = None  # The fixture uses an LM317 instead of the demo op-amp.
    b, lay = c.board, c.layout
    pins = c._resolve_pin_holes(ALL_DEFS['LM317'], GridHole(5, 5), 0)
    b.place(PlacedComponent('U1', 'LM317', pins))
    # Unequal slopes on opposite diagonals, with the second pin order reversed.
    b.place(PlacedComponent('R1', 'R', {1: GridHole(10, 2), 2: GridHole(15, 5)}))
    b.place(PlacedComponent('R2', 'R', {1: GridHole(19, 6), 2: GridHole(16, 11)}))
    jumper = b.add_wire(GridHole(2, 2), GridHole(6, 2), '#e02020')
    wire = b.add_wire(GridHole(3, 8), GridHole(12, 8), '#888888', style='bare')
    wire.mid_point = lay.grid_xy(5, 10)
    first, last = lay.grid_xy(1, 1), lay.grid_xy(20, 1)
    assert c._visible_wires() == [jumper]
    assert c._wire_at(*lay.grid_xy(5, 10)) is None
    assert c._wire_end_at(*lay.grid_xy(3, 8)) is None
    original = c._board_snapshot()
    c.render_to_bitmap()
    win._wire_style_choice.SetSelection(1)
    win._on_wire_style_choice(None)
    assert c._visible_wires() == [wire]
    assert c._wire_end_at(*lay.grid_xy(2, 2)) is None
    c._try_delete(*lay.grid_xy(4, 2))
    assert c._board_snapshot() == original and c.wire_style == 'bare'
    assert lay.grid_xy(1, 1) == last and lay.grid_xy(20, 1) == first
    assert lay.nearest_hole(*last) == GridHole(1, 1)
    assert c._wire_at(*lay.grid_xy(5, 10)) is wire
    assert not c._wire_at(*lay.grid_xy(4, 2))
    assert not c._comp_at(*lay.grid_xy(6, 5))
    dc = wx.MemoryDC(wx.Bitmap(lay.total_width(), lay.total_height))
    with patch.object(dc, 'DrawPolygon', wraps=dc.DrawPolygon) as outline:
        c._draw_solder_footprints(dc)
        assert outline.call_count == 2
        for ref, call in zip(('R1', 'R2'), outline.call_args_list):
            corners = call.args[0]
            (x1, y1), (x2, y2) = map(lay.hole_xy, b.placements[ref].pin_holes.values())
            # The long edge must be parallel to the mirrored pin axis within rounding.
            (ax, ay), (bx, by) = corners[:2]
            assert abs((bx - ax) * (y2 - y1) - (by - ay) * (x2 - x1)) <= abs(x2 - x1) + abs(y2 - y1)
            assert abs(sum(x for x, _ in corners) / 4 - (x1 + x2) / 2) <= 0.5
            assert abs(sum(y for _, y in corners) / 4 - (y1 + y2) / 2) <= 0.5
    dc.SelectObject(wx.NullBitmap)
    win._wire_style_choice.SetSelection(2)
    win._on_wire_style_choice(None)
    for col in (5, 6):
        harness._mouse(c, wx.wxEVT_LEFT_DOWN, *lay.grid_xy(col, 5))
    assert b.wires[-1].style == 'bridge'
    assert (b.wires[-1].h1, b.wires[-1].h2) == (GridHole(5, 5), GridHole(6, 5))
    if layout == 'stripboard':
        win._set_mode(MODE_CUT)
        for cut in (StripCut(3, 3, False), StripCut(7, 7, True)):
            xy = lay.cut_xy(cut, axis)
            assert lay.nearest_cut(*xy, axis) == cut
            harness._mouse(c, wx.wxEVT_LEFT_DOWN, *xy)
            assert cut in b.cuts
        assert all(w > 0 and h > 0 for x, y, w, h in c._proto_geometry()['strips'])
    win._set_mode(MODE_SELECT)
    assert c._visible_wires() == [wire, b.wires[-1]]
    snapshot = c._board_snapshot()
    if layout == 'perfboard':
        check_side_label(c, 'Solder side (mirrored)')
    harness.save(win, f'{layout}-{axis}-back.png')
    c.render_to_svg(os.path.join(harness.OUT, f'{layout}-{axis}-back.svg'))
    win._on_flip_board(None)
    assert c._visible_wires() == [jumper]
    assert c._wire_at(*lay.grid_xy(5, 5)) is None
    c._try_delete(*lay.grid_xy(5, 10))
    assert snapshot == c._board_snapshot()
    assert c._comp_at(*lay.grid_xy(6, 5)) == 'U1'
    assert lay.grid_xy(1, 1) == first and c.wire_style == 'jumper'
    if layout == 'perfboard':
        check_side_label(c, 'Component side')
    harness.save(win, f'{layout}-{axis}-front.png')
    key = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    key.SetKeyCode(ord('F'))
    win._on_char_hook(key)
    assert lay.solder_side and win._flip_button.GetValue()
    win.tray.on_pick(ALL_DEFS['LM317'], 'U2')
    c._ghost_track_timer.Stop()
    assert c._ghost and not lay.solder_side and not win._flip_button.GetValue()
    win.Destroy()
print('Flip Board checks passed')
