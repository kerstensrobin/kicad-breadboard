"""Read-only KiCad 11 IPC adapter for Breadboard Builder."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from kipy.kicad import KiCad, DocumentType
from kipy.schematic_types import ElectricalPinType

from breadboard.model.netlist import Net, Netlist, NetlistComponent, NetlistPin, parse


def read_schematic(schematic):
    symbols = schematic.get_symbols()
    nets = []
    by_id = {}
    for code, source in enumerate(schematic.get_netlist(), 1):
        net = Net(code, source.name)
        nets.append(net)
        for sheet in source.sheets:
            # Repeated hierarchical sheets share item IDs, but have distinct paths.
            path = str(sheet.path)
            for item in sheet.items:
                by_id[path, item.value] = net

    components = {}
    units = set()
    connected = {}
    for sym in symbols:
        ref = sym.reference
        if ref.startswith('#') or sym.attributes.exclude_from_board:
            continue
        if not ref or '?' in ref or (ref, sym.unit) in units:
            raise ValueError(f'Annotate the schematic before importing. Check reference {ref!r}.')
        units.add((ref, sym.unit))
        if ref not in components:
            components[ref] = NetlistComponent(
                ref, sym.value, sym.lib_id.name, sym.lib_id.library,
                description=sym.description_field.text.value,
                footprint=sym.footprint_field.text.value,
                properties={f.name: f.text.value for f in sym.user_fields})
        path = str(sym.path)
        for pin in sym.definition.pins:
            # Definitions include other units. Only pins present on this sheet
            # instance contribute to the connectivity graph.
            net = by_id.get((path, pin.id.value))
            if net is None:
                continue
            key = ref, pin.number
            if key in connected:
                if connected[key] is not net:
                    raise ValueError(f'Conflicting connections for {ref} pin {pin.number}.')
                continue
            connected[key] = net
            kind = ElectricalPinType.Name(pin.electrical_type)[4:].lower()
            kind = {'power_input': 'power_in', 'power_output': 'power_out',
                    'tristate': 'tri_state'}.get(kind, kind)
            number = int(pin.number) if pin.number.isdecimal() else 0
            net.pins.append(NetlistPin(ref, number, kind, pin.name))
            components[ref].pin_count += 1
    return Netlist(components, [net for net in nets if net.pins])


class ProjectSource:
    """Bind the window to the launching instance and project for its lifetime."""

    def __init__(self):
        self.api = KiCad(timeout_ms=5000)
        self.version = self.api.get_version().full_version
        self.schematic = self._schematic()
        editor = self.schematic or self.api.get_board()
        project = editor.get_project()
        self.directory = project.path
        self.name = project.name
        self.label = ''

    def _schematic(self):
        docs = self.api.get_open_documents(DocumentType.DOCTYPE_SCHEMATIC)
        if len(docs) > 1:
            raise ValueError('Multiple schematics are open. Open the desired project separately.')
        return self.api.get_schematic() if docs else None

    def read(self):
        schematic = self._schematic()
        if schematic is not None:
            project = schematic.get_project()
            if (Path(project.path), project.name) != (Path(self.directory), self.name):
                raise ValueError('The active project changed. Launch Breadboard Builder again.')
            result = read_schematic(schematic)
            self.schematic = schematic
            self.label = f'{self.name} (live schematic)'
            return result
        if self.schematic is not None:
            raise ValueError('Reopen the schematic in KiCad and try Update again.')

        # PCB-only launch. Never overwrite an existing project netlist.
        path = Path(self.directory) / (self.name + '.kicad_sch')
        if not self.directory or not path.is_file():
            raise ValueError('Open the schematic in KiCad first, then click Update.')
        with TemporaryDirectory() as temp:
            target = Path(temp) / 'board.net'
            cli = Path.home() / '.local/bin/kicad-cli11'
            run = subprocess.run([cli, 'sch', 'export', 'netlist', '--format', 'kicadsexpr',
                                  '-o', target, path], capture_output=True, text=True, timeout=30)
            if run.returncode:
                raise RuntimeError(run.stderr or 'KiCad 11 could not export the saved schematic.')
            self.label = f'{self.name} (saved schematic)'
            return parse(str(target))
