"""Check electrical markers follow the pads without re-running validation."""
from unittest.mock import patch

import harness
import wx
from breadboard.model import GridHole, PlacedComponent
from breadboard.model.netlist import Net, Netlist, NetlistPin

for layout in ('perfboard', 'stripboard'):
    win = harness.make_window(board_layout=layout, proto_cols=20, proto_rows=12)
    c = win.canvas
    win.netlist = c.netlist = Netlist({}, [
        Net(1, 'A', [NetlistPin('U1', 1), NetlistPin('U1', 2)]),
        Net(2, 'B', [NetlistPin('U1', 3)]),
    ])
    pins = {1: GridHole(3, 3), 2: GridHole(3, 4), 3: GridHole(3, 5)}
    c.board.place(PlacedComponent('U1', 'LM317', pins))
    c.board.add_wire(pins[2], pins[3])
    with patch('wx.MessageBox', return_value=wx.OK):
        win._on_validate(None)
    front = c.layout.grid_xy(3, 3)
    mirrored = c.layout.grid_xy(18, 3)
    dc = wx.MemoryDC(wx.Bitmap(c.layout.total_width(), c.layout.total_height))
    for back in (False, True, False):
        assert c.layout.solder_side == back
        with patch.object(dc, 'DrawCircle', wraps=dc.DrawCircle) as draw:
            c._draw_validation_icons(dc)
            x, y = mirrored if back else front
            markers = [call.args for call in draw.call_args_list if call.args[-1] == 11]
            assert markers == [(x, y - 14, 11)] * 2, markers
        win._on_flip_board(None)
    dc.SelectObject(wx.NullBitmap)
    win.Destroy()
print('Validation marker flip checks passed')
