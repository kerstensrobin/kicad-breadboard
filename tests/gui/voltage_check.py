"""Adjacent OP labels, mouse dragging and session round-trip."""
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import harness
import wx
from breadboard.model import ALL_DEFS, PlacedComponent, TieHole, save_session
from breadboard.model.netlist import Netlist, NetlistComponent, Net, NetlistPin

win = harness.make_window(board_layout='full', binding_post_side='top_center',
                          num_terminals=4, show_binding_posts=True)
c = win.canvas
c._zoom, c._pan_x, c._pan_y, c._view_rotation = 1., 0., 0., 0
c._pan_initialized = True
pins = ALL_DEFS['LM317'].place(TieHole(15, 'c'))
c.board.place(PlacedComponent('U1', 'LM317', pins))
values = {'ADJ': 9.36, 'OUT': 10.61, 'IN': 14.0}
c.netlist = win.netlist = Netlist(
    {'U1': NetlistComponent('U1', 'LM317', 'LM317', 'Regulator_Linear')},
    [Net(i, name, [NetlistPin('U1', i)]) for i, name in enumerate(values, 1)])
result = SimpleNamespace(net_voltages=values)
c.set_simulation_result(result)
harness.save(win, 'op.png')
assert len(c._voltage_rects) == 3
for (a, _), (b, _) in combinations(c._voltage_rects.values(), 2):
    assert not a.Intersects(b)
r, _ = c._voltage_rects['OUT']
x, y = r.x + 5, r.y + 5
harness._mouse(c, wx.wxEVT_LEFT_DOWN, x, y)
harness._mouse(c, wx.wxEVT_MOTION, x + 80, y + 20)
harness._mouse(c, wx.wxEVT_LEFT_UP, x + 80, y + 20)
assert c.board.placements['U1'].pin_holes == pins
c.clear_simulation()
assert not c._voltage_rects
c.set_simulation_result(result)
c.render_to_bitmap()
assert c._voltage_rects['OUT'][0].Position == (r.x + 80, r.y + 20)
# Mouse events arrive in window pixels, but offsets belong to the board.
c._zoom, c._pan_x, c._pan_y = 2., -180, -70
moved = c._voltage_rects['OUT'][0]
sx, sy = 2 * (moved.x + 5) - 180, 2 * (moved.y + 5) - 70
harness._mouse(c, wx.wxEVT_LEFT_DOWN, sx, sy)
harness._mouse(c, wx.wxEVT_MOTION, sx - 40, sy - 20)
harness._mouse(c, wx.wxEVT_LEFT_UP, sx - 40, sy - 20)
c.render_to_bitmap()
assert c._voltage_rects['OUT'][0].Position == (moved.x - 20, moved.y - 10)
posts = c.layout._term_pos.copy()
assert len(posts) == 4
offsets = c.voltage_offsets.copy()
with TemporaryDirectory() as tmp:
    path = str(Path(tmp) / 'test.kicad_bbrd')
    with patch('wx.FileDialog') as dialog:
        d = dialog.return_value.__enter__.return_value
        d.ShowModal.return_value = wx.ID_OK
        d.GetPath.return_value = path
        win._on_save(None)
    win.prefs.binding_post_side = 'left'
    win.prefs.num_terminals = 2
    win.prefs.show_binding_posts = False
    c.layout = win._make_layout()
    c.show_binding_posts = False
    win._on_load(path=path)
    assert c.layout._term_pos == posts and c.show_binding_posts
    assert c.voltage_offsets == offsets
    c.set_simulation_result(result)
    c.render_to_bitmap()
    assert c._voltage_rects['OUT'][0].Position == (moved.x - 20, moved.y - 10)
    save_session(c.board, None, path)
    win._on_load(path=path)
    assert not c.voltage_offsets and c.layout._term_pos == posts
print('OP label and binding post checks passed')
