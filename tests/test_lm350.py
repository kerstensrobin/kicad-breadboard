"""Run with: python3 -m unittest discover -s tests -v"""
import tempfile
import unittest
from pathlib import Path

from plugins.breadboard.model.breadboard import TieHole
from plugins.breadboard.model.components import ALL_DEFS, guess_type_id
from plugins.breadboard.model.netlist import parse


class LM350Tests(unittest.TestCase):
    def test_kicad_symbol_and_part_values(self):
        for value, symbol in [
            ('LM350_TO220', 'LM350_TO220'),
            ('9V regulator', 'LM350_TO220'),
            ('LM350T', ''), ('LM350AT', ''),
            ('LM350T/NOPB', 'LM350T_NOPB'),
            ('LM350AT/NOPB', ''), ('lm350', ''),
        ]:
            with self.subTest(value=value, symbol=symbol):
                self.assertEqual(guess_type_id('U2', value, symbol,
                                              pin_count=3), 'LM350')

    def test_different_packages_and_unrelated_parts_are_not_mapped(self):
        for value, symbol in [
            ('LM350', 'LM350_TO3'), ('LM350', 'LM350_TO-3'),
            ('LM350K', 'LM350_TO220'), ('LM350K', ''),
            ('LM3509', 'LM3509'),
            ('unknown', 'unknown'),
        ]:
            with self.subTest(value=value, symbol=symbol):
                self.assertIsNone(guess_type_id('U2', value, symbol,
                                               pin_count=3))
        self.assertEqual(guess_type_id('U1', 'TL071', 'TL071',
                                       pin_count=8), 'TL081')
        self.assertEqual(guess_type_id('U1', 'unknown', 'unknown',
                                       pin_count=8), 'DIP8')

    def test_front_view_pin_order_and_rotation(self):
        component = ALL_DEFS['LM350']
        self.assertEqual(component.pin_names, {1: 'ADJ', 2: 'OUT', 3: 'IN'})
        self.assertFalse(component.is_dip)
        for rotation, expected in enumerate([
            [(10, 'c'), (11, 'c'), (12, 'c')],
            [(10, 'c'), (10, 'd'), (10, 'e')],
            [(10, 'c'), (9, 'c'), (8, 'c')],
            [(10, 'c'), (10, 'b'), (10, 'a')],
        ]):
            with self.subTest(rotation=rotation):
                pins = component.place(TieHole(10, 'c'), flipped=rotation)
                self.assertEqual([(pins[n].col, pins[n].row)
                                  for n in (1, 2, 3)], expected)

    def test_import_between_supply_nets_retains_three_distinct_pins(self):
        text = '''(export (version "E")
          (components (comp (ref "U2") (value "LM350_TO220")
            (libsource (lib "Regulator_Linear") (part "LM350_TO220"))))
          (nets
            (net (code "1") (name "REG_ADJ") (node (ref "U2") (pin "1")))
            (net (code "2") (name "+9V_AUDIO") (node (ref "U2") (pin "2")))
            (net (code "3") (name "+13V") (node (ref "U2") (pin "3")))))'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'regulator.net'
            path.write_text(text)
            netlist = parse(path)
        part = netlist.components['U2']
        self.assertEqual(guess_type_id(part.ref, part.value, part.symbol,
                                       part.lib, part.description,
                                       part.pin_count, part.properties), 'LM350')
        self.assertEqual({pin: net.name for pin, net in
                          netlist.nets_for_ref('U2').items()},
                         {1: 'REG_ADJ', 2: '+9V_AUDIO', 3: '+13V'})



if __name__ == '__main__':
    unittest.main()
