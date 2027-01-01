"""Check which wiring tools are available when switching board layouts."""
from dataclasses import replace
import harness
import wx
from breadboard.window import ID_CUT, ID_AUTO_CUT, MODE_CUT, MODE_SELECT

win = harness.make_window(board_layout='full')


def switch(**settings):
    old = win.prefs
    win.prefs = replace(old, **settings)
    assert win._apply_prefs(old)
    harness.app.Yield()


def check(solder=False, cuts=False, auto=False):
    assert (win._wire_style_choice is not None) == solder
    assert (win.GetMenuBar().FindMenu('Board') != wx.NOT_FOUND) == solder
    assert (win._flip_button is not None) == solder
    for bar in (win.toolbar, win._vtoolbar):
        assert (bar.GetToolPos(ID_CUT) != wx.NOT_FOUND) == cuts
    assert (win.toolbar.GetToolPos(ID_AUTO_CUT) != wx.NOT_FOUND) == auto
    assert all(w.IsShown() == (cuts and win.prefs.show_hotkeys) for w in win._cut_hotkey)
    if not solder:
        assert win.canvas.wire_style == 'jumper' and win._wire_color_choice.IsEnabled()
    win._set_mode(MODE_SELECT)
    win._on_cut_tool(None)
    assert (win.canvas.mode == MODE_CUT) == cuts


check()
for style in (1, 2):
    switch(board_layout='stripboard')
    check(True, True, True)
    switch(board_layout='perfboard', perf_bus_rows=0)
    check(True)
    switch(perf_bus_rows=1)
    check(True, True)
    win._wire_style_choice.SetSelection(style)
    win._on_wire_style_choice(None)
    assert not win._wire_color_choice.IsEnabled()
    switch(board_layout='full')
    assert win.canvas.mode == MODE_SELECT
    check()
    switch(show_hotkeys=False)
    switch(show_hotkeys=True)
    check()
print('Wiring controls OK')
