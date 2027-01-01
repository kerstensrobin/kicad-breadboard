"""Clear Board must remove both instrument and KiScope probe markers."""
from types import SimpleNamespace
from unittest.mock import patch

import harness
import wx
from breadboard.canvas import DrawText, MODE_SELECT
from breadboard.model import TieHole

win = harness.make_window(board_layout='full')
c = win.canvas
hole = TieHole(10, 'a')
c.board.place_probe('CH1', hole)
c.board.assign_probe_net('CH1', 'Vout')
c._annotations.append(DrawText(100, 100, 'Output'))
c.voltage_offsets['Vout'] = (10, 25)
win._open_waveform_frame({'Vout': SimpleNamespace(times=[0, 1], values=[0, 5])}, [])
scope = win._waveform_frame
scope._on_ch_probe_clicked(0, True)
assert c._scope_probes and scope.probing_channel == 0
with patch('wx.MessageBox', return_value=wx.NO):
    win._on_clear(None)
assert c._scope_probes and c._annotations and scope.probing_channel == 0
with patch('wx.MessageBox', return_value=wx.YES):
    win._on_clear(None)
assert not any(scope.channel_net_names) and scope.probing_channel is None
win._refresh_waveform_probe_markers()
assert not c._scope_probes and c.mode == MODE_SELECT
assert not c._annotations and not c.voltage_offsets
assert c.board.get_probe_hole('CH1') is None
assert not c.board.get_probe_net('CH1')
c.undo()
assert c.board.get_probe_hole('CH1') == hole and c._annotations
assert c.voltage_offsets['Vout'] == (10, 25)
c.redo()
assert c.board.get_probe_hole('CH1') is None and not c._annotations
scope.Destroy()
win._waveform_frame = None
c.set_scope_probe(0, '#ff0000', 'CH1', hole)
c.begin_probe_place('CH2')
with patch('wx.MessageBox', return_value=wx.YES):
    win._on_clear(None)
assert not c._scope_probes and c._placing_probe is None
print('Clear Board checks passed')
