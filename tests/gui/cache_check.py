"""Compare cached vs uncached proto paints on 1x and 2x (HiDPI) targets."""
import os, sys, time
sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness, wx  # noqa

def target(scale, w=1400, h=900):
    bmp = wx.Bitmap(); bmp.CreateWithDIPSize(wx.Size(w, h), scale)
    return bmp

def paint(c, bmp, cache_ok):
    mdc = wx.MemoryDC(bmp)
    mdc.SetBackground(wx.Brush(wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE))); mdc.Clear()
    mdc.SetUserScale(1.3, 1.3); mdc.SetDeviceOrigin(17, 11)
    t = time.perf_counter()
    c._draw_board(mdc, include_net_labels=False, cache_ok=cache_ok)
    dt = (time.perf_counter() - t) * 1000
    size = mdc.GetSize()
    mdc.SelectObject(wx.NullBitmap)
    return dt, size

def diff(a, b):
    ia, ib = a.ConvertToImage(), b.ConvertToImage()
    da, db = ia.GetData(), ib.GetData()
    assert len(da) == len(db), (len(da), len(db))
    bad = sum(1 for i in range(0, len(da), 3) if abs(da[i] - db[i]) + abs(da[i+1] - db[i+1]) + abs(da[i+2] - db[i+2]) > 24)
    return bad / (len(da) // 3)

for layout in ('perfboard', 'stripboard'):
    win = harness.make_window(board_layout=layout, proto_cols=63, proto_rows=39, perf_bus_rows=2)
    c = win.canvas
    harness.place(win, 'U1', 10, 10); harness.place(win, 'R1', 3, 3, col2=3, row2=8)
    c.auto_cut_dips()
    c.board.toggle_cut(harness.StripCut(30, 5, True))
    c._net_hl_holes = {harness.GridHole(3, 3), harness.GridHole(3, 4)}
    for scale in (1.0, 2.0):
        ref = target(scale); paint(c, ref, False)
        got = target(scale); paint(c, got, True)          # builds cache
        times = [paint(c, target(scale), True)[0] for _ in range(5)]
        dt_unc = sum(paint(c, target(scale), False)[0] for _ in range(3)) / 3
        frac = diff(ref, got)
        ok = frac < 0.002
        print(f'{layout} scale {scale}: px size {got.GetWidth()}x{got.GetHeight()} '
              f'uncached {dt_unc:.1f} ms, cached {sum(times) / len(times):.1f} ms, '
              f'differing pixels {frac * 100:.3f}% {"OK" if ok else "MISMATCH"}')
        if not ok or scale == 2.0:
            got.SaveFile(os.path.join(harness.OUT, f'cache_{layout}_{int(scale)}x.png'), wx.BITMAP_TYPE_PNG)
            ref.SaveFile(os.path.join(harness.OUT, f'nocache_{layout}_{int(scale)}x.png'), wx.BITMAP_TYPE_PNG)
