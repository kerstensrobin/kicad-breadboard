"""Exercise label and text box placement, rotation, editing and persistence."""
import os
from unittest.mock import patch

import harness
import wx
from breadboard.canvas import MODE_DRAW_TEXT, MODE_DRAW_TEXTBOX, _TextPropsDialog
from breadboard.model import load_session, save_session

win = harness.make_window(board_layout='full')
c = win.canvas
c._zoom, c._pan_x, c._pan_y = 1.0, 0, 0
c._pan_initialized = True


def style(dialog):
    dialog._text.SetValue('Test label')
    dialog._angle.SetValue(30)
    dialog._fill_cb.SetValue(True)
    dialog._fill_color.SetColour('#FFF099')
    dialog._color.SetColour('#321ABC')
    dialog._on_border_color(wx.CommandEvent())
    return wx.ID_OK


with patch.object(_TextPropsDialog, 'ShowModal', style):
    c.set_mode(MODE_DRAW_TEXT)
    harness._mouse(c, wx.wxEVT_LEFT_DOWN, 120, 110)
    c.set_mode(MODE_DRAW_TEXTBOX)
    harness._mouse(c, wx.wxEVT_LEFT_DOWN, 300, 70)
    harness._mouse(c, wx.wxEVT_LEFT_DOWN, 490, 180)

label, box = c._annotations
assert label.border_color == box.color == '#321ABC'
assert label.width == box.width == 1
assert label.fill and box.fill and label.fill_color == box.fill_color == '#FFF099'
harness._mouse(c, wx.wxEVT_RIGHT_DOWN, 120, 110)
assert label.angle == 120
harness._key(c, ord('R'))
assert label.angle == 210
c.undo()
assert c._annotations[0].angle == 120
c.redo()
assert c._annotations[0].angle == 210
with patch.object(_TextPropsDialog, 'ShowModal', style):
    c._edit_annotation(0)
    c._edit_annotation(1)
assert all(a.angle == 30 for a in c._annotations)

path = os.path.join(harness.OUT, 'text.kicad_bbrd')
save_session(c.board, None, path, annotations=[c._ann_to_json(a) for a in c._annotations])
assert [c._ann_from_json(a) for a in load_session(path)['annotations']] == c._annotations
legacy = c._ann_from_json(dict(kind='text', x=0, y=0, text='old'))
assert not legacy.fill and not legacy.width and not legacy.angle

harness.save(win, 'text.png')
svg = os.path.join(harness.OUT, 'text.svg')
c.render_to_svg(svg)
with open(svg) as f:
    data = f.read().lower()
assert '#fff099' in data and '#321abc' in data and 'test label' in data
print('text checks passed')
