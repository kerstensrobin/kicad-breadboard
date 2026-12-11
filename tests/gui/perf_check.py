"""Time a full canvas repaint on large perf/stripboards (off-screen)."""
import os, sys, time, dataclasses
sys.argv = [sys.argv[0]]
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import harness  # noqa: E402  (stubs Show/Raise, creates the wx.App)
import wx  # noqa: E402
from breadboard.model import GridHole  # noqa: E402

for layout, cols, rows in (('stripboard', 63, 39), ('perfboard', 63, 39), ('stripboard', 120, 120)):
    win = harness.make_window(board_layout=layout, proto_cols=cols, proto_rows=rows, perf_bus_rows=2)
    c = win.canvas
    harness.place(win, 'U1', 10, 10)
    harness.place(win, 'R1', 3, 3, col2=3, row2=8)
    harness.place(win, 'Q1', 20, 20)
    c.auto_cut_dips()
    c.show_ratsnest = True
    c.begin_place(harness.comp_def_for(win, 'R2'), 'R2'); c._ghost_track_timer.Stop()
    c._update_ghost_follow(*c.layout.grid_xy(30, 30))
    w, h = c.layout.total_width(), c.layout.total_height
    bmp = wx.Bitmap(w, h); mdc = wx.MemoryDC(bmp)
    t = time.perf_counter(); n = 10
    for _ in range(n):
        c._draw_board(mdc, include_net_labels=False)
    paint = (time.perf_counter() - t) / n * 1000
    t = time.perf_counter()
    for i in range(200):
        c.layout.nearest_hole(100 + i, 120 + i)
    near = (time.perf_counter() - t) / 200 * 1000
    t = time.perf_counter()
    for _ in range(20):
        c.board.build_connectivity()
    conn = (time.perf_counter() - t) / 20 * 1000
    mdc.SelectObject(wx.NullBitmap)
    print(f'{layout} {cols}x{rows}: paint {paint:.1f} ms (with ratsnest ghost), nearest {near:.3f} ms, connectivity {conn:.1f} ms')

# cached on-screen path: time a paint through _draw_board(cache_ok=True) on a client-sized DC
for layout in ('perfboard', 'stripboard'):
    win = harness.make_window(board_layout=layout, proto_cols=63, proto_rows=39, perf_bus_rows=2)
    c = win.canvas
    harness.place(win, 'U1', 10, 10); harness.place(win, 'R1', 3, 3, col2=3, row2=8)
    c.auto_cut_dips(); c.show_ratsnest = True
    c.begin_place(harness.comp_def_for(win, 'R2'), 'R2'); c._ghost_track_timer.Stop()
    c._update_ghost_follow(*c.layout.grid_xy(30, 30))
    bmp = wx.Bitmap(1600, 1000); mdc = wx.MemoryDC(bmp)
    mdc.SetUserScale(1.4, 1.4); mdc.SetDeviceOrigin(20, 15)
    c._draw_board(mdc, include_net_labels=False, cache_ok=True)   # warm the cache
    t = time.perf_counter()
    for _ in range(10):
        mdc.SetUserScale(1.4, 1.4); mdc.SetDeviceOrigin(20, 15)
        c._draw_board(mdc, include_net_labels=False, cache_ok=True)
    print(f'{layout} 63x39 cached on-screen paint: {(time.perf_counter() - t) / 10 * 1000:.1f} ms '
          f'(cache scale ok: {c._can_cache_static()})')
    mdc.SelectObject(wx.NullBitmap)
    bmp.SaveFile(os.path.join(harness.OUT, f'cached_{layout}.png'), wx.BITMAP_TYPE_PNG)
