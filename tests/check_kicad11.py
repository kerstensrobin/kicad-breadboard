"""Run with /usr/bin/python3 -B tests/check_kicad11.py on the local Linux setup."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'kicad11'), str(ROOT / 'plugins'),
                str(Path.home() / '.local/opt/breadboard-kicad11/runtime')]
os.environ['BREADBOARD_IPC'] = '1'

from source import KiCad, read_schematic
from breadboard.model.netlist import parse


def pins(netlist):
    return {(pin.ref, pin.pin): net.name for net in netlist.nets for pin in net.pins}


def check(demo, name):
    cli = str(Path.home() / '.local/bin/kicad-cli11')
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / demo
        shutil.copytree(Path('/usr/share/kicad/demos') / demo, folder)
        path = folder / (name + '.kicad_sch')
        original = path.read_bytes()
        with KiCad(headless=True, file_path=str(path), kicad_cli_path=cli,
                   timeout_ms=10000) as api:
            sch = api.get_schematic()
            live = read_schematic(sch)
            resistor = next(sym for sym in sch.get_symbols() if sym.reference.startswith('R'))
            resistor.value = '999k'
            sch.for_sheet(resistor.path).update_items([resistor])
            assert read_schematic(sch).components[resistor.reference].value == '999k'
            assert path.read_bytes() == original
        # The exported file is solely an independent reference for the test.
        output = Path(tmp) / 'reference.net'
        subprocess.run([cli, 'sch', 'export', 'netlist', '--format', 'kicadsexpr',
                        '-o', output, path], check=True, timeout=30)
        saved = parse(str(output))
        assert saved.components.keys() == live.components.keys()
        assert pins(saved) == pins(live)
        print(f'{name}: {len(live.components)} components, {len(pins(live))} pins and unsaved edit OK')


if __name__ == '__main__':
    check('ecc83', 'ecc83-pp')
    check('complex_hierarchy', 'complex_hierarchy')
