#!/usr/bin/python3 -I
"""Local Linux entrypoint. Keep KiCad's embedded legacy Python out of this process."""
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(Path.home() / '.local/opt/breadboard-kicad11/runtime')]
sys.dont_write_bytecode = True
os.environ['BREADBOARD_IPC'] = '1'


def main():
    import wx
    app = wx.App(False)
    try:
        from source import ProjectSource
        from breadboard.window import BreadboardWindow

        if not os.environ.get('KICAD_API_SOCKET'):
            raise RuntimeError('Launch Breadboard Builder from the KiCad 11 editor toolbar.')
        source = ProjectSource()
        window = BreadboardWindow(source=source)
        app.SetTopWindow(window)
        app.MainLoop()
    except Exception as exc:
        traceback.print_exc()
        wx.MessageBox(str(exc), 'Breadboard Builder — KiCad 11', wx.OK | wx.ICON_ERROR)
        return 1


if __name__ == '__main__':
    sys.exit(main())
