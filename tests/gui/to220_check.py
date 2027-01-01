"""Render the four regulator families and verify the tab follows pin order."""
import os
import harness
import wx
from breadboard.canvas import MODE_DELETE, MODE_SELECT
from breadboard.model import ALL_DEFS, GridHole, PlacedComponent, TieHole

win = harness.make_window(board_layout='full')
c = win.canvas
c.netlist = None
tabs = []
for turns, name in enumerate(('LM317', 'LM338', 'LM350', '78xx')):
    ref = f'U{turns + 1}'
    part = ALL_DEFS[name]
    pins = part.place(TieHole(6 + 6 * turns, 'c'), flipped=turns)
    c.board.place(PlacedComponent(ref, name, pins, flipped=turns))
    first, mid, last = (c.layout.hole_xy(pins[i]) for i in (1, 2, 3))
    x, y = mid
    dx = (last[0] - first[0]) // 36
    dy = (last[1] - first[1]) // 36
    tabs.append((x + dy * 8, y - dx * 8))
    assert c._comp_at(x + dx * 26, y + dy * 26) == ref

bmp = c.render_to_bitmap()
image = bmp.ConvertToImage()
for x, y in tabs:
    assert image.GetRed(x, y) == 169 and image.GetBlue(x, y) == 181
bmp.SaveFile(os.path.join(harness.OUT, 'to220.png'), wx.BITMAP_TYPE_PNG)
c.render_to_svg(os.path.join(harness.OUT, 'to220.svg'))
c._selected_ref = 'U1'
c.begin_place(ALL_DEFS['LM317'], 'U5')
c._ghost.anchor = TieHole(30, 'c')
c._ghost_track_timer.Stop()
harness.save(win, 'to220-preview.png')
print('TO-220 checks passed')

# Mouse handlers convert window pixels to fractional board coordinates.

win = harness.make_window(board_layout='perfboard', proto_cols=24, proto_rows=16)
c = win.canvas
c._zoom, c._pan_x, c._pan_y = 1.75, -30, -15
c._pan_initialized = True
c.CaptureMouse = lambda: None
c.HasCapture = lambda: False


def mouse(kind, hole):
    x, y = c.layout.hole_xy(hole)
    harness._mouse(c, kind, x * c._zoom + c._pan_x, y * c._zoom + c._pan_y)


def place_at(hole):
    c.begin_place(ALL_DEFS['LM317'], 'U1')
    c._ghost_track_timer.Stop()
    mouse(wx.wxEVT_MOTION, hole)
    mouse(wx.wxEVT_LEFT_DOWN, hole)
    assert c.board.get_placement('U1')


place_at(GridHole(6, 5))
c.set_mode(MODE_SELECT)
original = c.board.get_placement('U1').pin_holes.copy()
mouse(wx.wxEVT_LEFT_DOWN, original[2])
assert c._drag_comp == 'U1'
target = GridHole(original[2].col + 6, original[2].row + 4)
moved = {n: GridHole(h.col + 6, h.row + 4) for n, h in original.items()}
mouse(wx.wxEVT_MOTION, target)
assert c.board.get_placement('U1').pin_holes == moved
mouse(wx.wxEVT_LEFT_UP, target)
assert c.board.get_placement('U1').pin_holes == moved
c.undo()
assert c.board.get_placement('U1').pin_holes == original
c.redo()
mouse(wx.wxEVT_RIGHT_DOWN, target)
rotated = c.board.get_placement('U1').pin_holes
assert rotated != moved
c.set_mode(MODE_DELETE)
mouse(wx.wxEVT_LEFT_DOWN, rotated[2])
assert not c.board.get_placement('U1')
c.set_mode(MODE_SELECT)
place_at(GridHole(9, 6))
print('Perfboard TO-220 drag, rotate, delete and replacement passed')

# Drag beyond the right edge. The last valid pin locations must survive.
before = c.board.get_placement('U1').pin_holes.copy()
mouse(wx.wxEVT_LEFT_DOWN, before[1])
mouse(wx.wxEVT_MOTION, GridHole(24, 6))
mouse(wx.wxEVT_LEFT_UP, GridHole(24, 6))
assert c.board.get_placement('U1').pin_holes == before

# At each edge the preview should retain its metal tab and red outline,
# even with two pins outside the grid. An invalid click must not commit.
c.begin_place(ALL_DEFS['LM317'], 'U2')
c._ghost_track_timer.Stop()
for turns, (col, row, dx, dy) in enumerate(((24, 9, 1, 0), (12, 16, 0, 1),
                                           (1, 9, -1, 0), (12, 1, 0, -1))):
    c._ghost.flipped = turns
    for distance in (1, 0):
        anchor = GridHole(col - distance * dx, row - distance * dy)
        mouse(wx.wxEVT_MOTION, anchor)
        x, y = c.layout.hole_xy(anchor)
        mx, my = x + dx * 18, y + dy * 18
        image = c.render_to_bitmap().ConvertToImage()
        assert image.GetRed(mx + dy * 8, my - dx * 8) == 214
        assert image.GetRed(mx + dy * 15, my - dx * 15) == 255
        assert image.GetGreen(mx + dy * 15, my - dx * 15) == 68
        mouse(wx.wxEVT_LEFT_DOWN, anchor)
        assert not c.board.get_placement('U2') and c._ghost
c._ghost.flipped = 0
mouse(wx.wxEVT_MOTION, GridHole(22, 9))
mouse(wx.wxEVT_LEFT_DOWN, GridHole(22, 9))
assert c.board.get_placement('U2').pin_holes[3] == GridHole(24, 9)
print('TO-220 edge checks passed')
