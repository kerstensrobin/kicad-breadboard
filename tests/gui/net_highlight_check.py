"""Reversed nonpolar capacitor between two unconnected copper strips."""
import sys
import harness
import wx
from breadboard.canvas import MODE_NET_HIGHLIGHT
from breadboard.model import GridHole, PlacedComponent, Terminal, validate
from breadboard.model.netlist import Net, Netlist, NetlistPin

win = harness.make_window(board_layout='stripboard', proto_cols=30, proto_rows=20,
                          strip_dir='h', binding_post_side='top_left')
c = win.canvas
vcc, gnd = GridHole(5, 2), GridHole(5, 4)
if len(sys.argv) == 3:
    # Optional integration fixture: session and corresponding schematic netlist.
    win._load_netlist(sys.argv[2])
    win._on_load(path=sys.argv[1])
else:
    win.netlist = c.netlist = Netlist({}, [
        Net(1, '/Vcc', [NetlistPin('C3', 2)]),
        Net(2, '0', [NetlistPin('C3', 1)]),
    ])
    win.board.place(PlacedComponent('C3', 'C', {1: vcc, 2: gnd}))
    win.board.assign_terminal('GND', '0')
    win.board.add_wire(Terminal('GND'), GridHole(1, 4))

b = win.board
assert validate(b, win.netlist).ok
assert not b.build_connectivity().connected(vcc, gnd)
c._zoom, c._pan_x, c._pan_y = 1., 0., 0.
c._pan_initialized = True
win._set_mode(MODE_NET_HIGHLIGHT)
c.render_to_bitmap()
for name, expected, other in [('0', gnd, vcc), ('/Vcc', vcc, gnd)]:
    x, y, w, h, _ = next(row for row in c._net_label_rows if row[-1] == name)
    harness._mouse(c, wx.wxEVT_LEFT_DOWN, x + 5, y + 5)
    assert c._net_hl_name == name
    assert expected in c._net_hl_holes and other not in c._net_hl_holes
    assert win._net_at_hole(expected) == name
    assert b.build_connectivity().connected(win._find_probe_hole_for_net(name), expected)
    if len(sys.argv) == 3:
        harness.save(win, 'highlight-' + ('GND' if name == '0' else 'Vcc') + '.png')

# Move the screen overlay away so we can click the actual pads on both sides.
c._net_label_rows = []
for back in (False, True):
    c.layout.solder_side = back
    for hole, name, other in [(Terminal('GND'), '0', vcc), (gnd, '0', vcc), (vcc, '/Vcc', gnd)]:
        harness._mouse(c, wx.wxEVT_LEFT_DOWN, *c.layout.hole_xy(hole))
        assert c._net_hl_name == name and other not in c._net_hl_holes
        assert hole in c._net_hl_holes
# A physical short must still highlight both strips. Never save the fixture.
b.add_wire(vcc, gnd)
c._highlight_net_by_name('0')
assert {vcc, gnd} <= c._net_hl_holes
print('GND/Vcc net highlight checks passed')
