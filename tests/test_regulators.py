"""TO-220 regulator detection and package/pinout regression coverage."""
import unittest

from plugins.breadboard.model.breadboard import TieHole
from plugins.breadboard.model.components import ALL_DEFS, guess_type_id


class RegulatorTests(unittest.TestCase):
    def test_adjustable_families(self):
        for family in ('LM317', 'LM338', 'LM350'):
            for suffix in ('', 'A', 'T', 'AT', 'T/NOPB', 'AT/NOPB', 'T_NOPB',
                           '_TO220', '_TO-220'):
                name = family + suffix
                with self.subTest(name=name):
                    self.assertEqual(guess_type_id('U2', name, name,
                                                   pin_count=3), family)
            self.assertEqual(guess_type_id('U2', 'adjustable supply',
                                           family + '_TO-220', pin_count=3), family)

    def test_fixed_positive_families(self):
        for voltage in ('05', '06', '08', '09', '10', '12', '15', '18', '24'):
            for prefix in ('', 'L', 'LM', 'MC'):
                for suffix in ('', 'C', 'CT', 'CV', 'T', 'ACV', '/NOPB', '_TO220'):
                    name = prefix + '78' + voltage + suffix
                    with self.subTest(name=name):
                        self.assertEqual(guess_type_id('U2', name, name,
                                                       pin_count=3), '78xx')
        self.assertEqual(guess_type_id('U2', 'LM7805CT', 'L7805',
                                       pin_count=3), '78xx')

    def test_explicit_package_is_not_overridden_by_generic_value(self):
        for family in ('LM317', 'LM338', 'LM350', 'L7805'):
            for package in ('TO3', 'TO-3', 'TO92', 'SOT-223', 'TO-252', 'TO-263'):
                with self.subTest(family=family, package=package):
                    self.assertIsNone(guess_type_id('U2', family,
                                                    family + '_' + package,
                                                    pin_count=3))
            self.assertIsNone(guess_type_id('U2', family, family, pin_count=4))
        for value in ('LM317K', 'LM338K', 'LM350K', 'LM317MP'):
            self.assertIsNone(guess_type_id('U2', value, value[:5] + '_TO220',
                                            pin_count=3))

    def test_other_regulators_and_similar_names_are_not_misidentified(self):
        for name in ('78L05', 'L78L05_TO92', '78M05', 'LM7905', 'L7909',
                     'LM317L_TO92', 'LM3170', 'LM3389', 'LM3509',
                     'L78050', 'L7805CDT', 'LM1117'):
            with self.subTest(name=name):
                self.assertIsNone(guess_type_id('U2', name, name, pin_count=3))

    def test_each_family_has_correct_physical_order(self):
        for family in ('LM317', 'LM338', 'LM350', '78xx'):
            with self.subTest(family=family):
                part = ALL_DEFS[family]
                expected = ({1: 'IN', 2: 'GND', 3: 'OUT'} if family == '78xx'
                            else {1: 'ADJ', 2: 'OUT', 3: 'IN'})
                self.assertEqual(part.pin_names, expected)
                self.assertEqual(part.place(TieHole(10, 'c')),
                                 {1: TieHole(10, 'c'), 2: TieHole(11, 'c'),
                                  3: TieHole(12, 'c')})
                self.assertFalse(part.is_dip)



if __name__ == '__main__':
    unittest.main()
