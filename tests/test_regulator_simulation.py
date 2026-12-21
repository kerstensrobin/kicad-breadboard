"""Builder checks plus electrical regression tests using ngspice when available."""
import shutil
import unittest

from plugins.breadboard.model.breadboard import Breadboard, PlacedComponent
from plugins.breadboard.model.netlist import Net, Netlist, NetlistComponent, NetlistPin
from plugins.breadboard.model.simulation import (
    _NgSpiceLib, _build_netlist, _element_line, _fixed_regulator_voltage,
    simulate, simulate_transient,
)


def circuit(family='LM350', value=None, load='1k', capacitor=False):
    board = Breadboard()
    board.assign_terminal('GND', 'GND')
    board.assign_terminal('V1', 'VIN')
    components, by_name = {}, {}

    def add(ref, tid, value, pins, symbol=None, placed=True, properties=None):
        components[ref] = NetlistComponent(ref, value, symbol or value, '',
                                          properties=properties or {})
        for pin, name in pins.items():
            if name not in by_name:
                by_name[name] = Net(len(by_name) + 1, name)
            by_name[name].pins.append(NetlistPin(ref, pin))
        if placed:
            board.place(PlacedComponent(ref, tid, {}))

    if family == '78xx':
        add('U2', family, value or 'L7809CV', {1: 'VIN', 2: 'GND', 3: 'OUT'})
    else:
        add('U2', family, value or family + 'T', {1: 'ADJ', 2: 'OUT', 3: 'VIN'})
        add('R1', 'R', '120', {1: 'OUT', 2: 'ADJ'})
        add('R2', 'R', '740', {1: 'ADJ', 2: 'GND'})
    add('RL', 'R', load, {1: 'OUT', 2: 'GND'})
    if capacitor:
        add('C1', 'C_POL', '10u', {1: 'OUT', 2: 'GND'})
    return board, Netlist(components, list(by_name.values())), add


class RegulatorBuilderTests(unittest.TestCase):
    def test_fixed_voltage_from_value_or_symbol_and_conflicts(self):
        for voltage in (5, 6, 8, 9, 10, 12, 15, 18, 24):
            with self.subTest(voltage=voltage):
                self.assertEqual(_fixed_regulator_voltage(f'LM78{voltage:02}CT'), voltage)
                self.assertEqual(_fixed_regulator_voltage('supply', f'L78{voltage:02}'), voltage)
        self.assertIsNone(_fixed_regulator_voltage('78xx'))
        self.assertIsNone(_fixed_regulator_voltage('L7805', 'L7812'))
        self.assertIsNone(_fixed_regulator_voltage('L78L05_TO92'))

    def test_missing_pin_does_not_create_shared_nc_node(self):
        for family in ('LM317', 'LM338', 'LM350', '78xx'):
            self.assertIsNone(_element_line('U2', family, {1: 'in', 2: 'out'}, 'L7805'))

    def test_unknown_fixed_rating_is_skipped_with_reason(self):
        board, netlist, _ = circuit('78xx', value='78xx')
        text, error, warnings = _build_netlist(board, netlist, {'V1': 13})
        self.assertIsNone(error)  # The load resistor is still simulatable.
        self.assertNotIn('XU2 ', text)
        self.assertTrue(any('unknown or conflicting 78xx output rating' in w for w in warnings))

    def test_builder_maps_fixed_pins_and_warns_about_model_limits(self):
        board, netlist, _ = circuit('78xx')
        text, error, warnings = _build_netlist(board, netlist, {'V1': 13})
        self.assertIsNone(error)
        self.assertIn('XU2  VIN  OUT  0  BB_REG SET=9', text)
        self.assertIn('.subckt BB_REG', text)
        self.assertTrue(any('simplified regulator model' in w for w in warnings))
        self.assertFalse(any('skipped' in w for w in warnings))

    def test_external_model_is_not_silently_replaced(self):
        board, netlist, _ = circuit()
        netlist.components['U2'].properties['Sim.Model'] = 'manufacturer_lm350'
        _, error, _ = _build_netlist(board, netlist, {'V1': 13})
        self.assertIn('manufacturer_lm350', error)


class RegulatorElectricalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if _NgSpiceLib.get() is None and shutil.which('ngspice') is None:
            raise unittest.SkipTest('ngspice shared library or executable required')

    def run_dc(self, family, vin=13, **kwargs):
        board, netlist, _ = circuit(family, **kwargs)
        result = simulate(board, netlist, {'V1': vin})
        self.assertIsNone(result.error, result.spice_output)
        return result

    def test_adjustable_divider_regulates_and_draws_input_current(self):
        for family in ('LM317', 'LM338', 'LM350'):
            with self.subTest(family=family):
                result = self.run_dc(family)
                self.assertAlmostEqual(result.net_voltages['OUT'], 9.0, delta=.02)
                # Load current plus divider current plus the model's ADJ bias.
                out, adj = result.net_voltages['OUT'], result.net_voltages['ADJ']
                expected = out / 1000 + (out - adj) / 120 + 50e-6
                self.assertAlmostEqual(-result.branch_currents['v_bb_v1'], expected, delta=1e-6)

    def test_fixed_regulator_output_and_input_current(self):
        for voltage in (5, 6, 8, 9, 10, 12, 15, 18, 24):
            with self.subTest(voltage=voltage):
                result = self.run_dc('78xx', vin=voltage + 4, value=f'L78{voltage:02}CV')
                self.assertAlmostEqual(result.net_voltages['OUT'], voltage, delta=.002)
                expected = result.net_voltages['OUT'] / 1000 + .005
                self.assertAlmostEqual(-result.branch_currents['v_bb_v1'], expected, delta=1e-6)

    def test_dropout_and_unpowered_output(self):
        for family in ('LM317', 'LM338', 'LM350', '78xx'):
            with self.subTest(family=family):
                self.assertAlmostEqual(self.run_dc(family, vin=7).net_voltages['OUT'], 5, delta=.01)
                self.assertAlmostEqual(self.run_dc(family, vin=0).net_voltages['OUT'], 0, delta=.001)

    def test_family_current_clamps(self):
        for family, limit in [('LM317', 1.5), ('LM338', 5), ('LM350', 3), ('78xx', 1)]:
            with self.subTest(family=family):
                result = self.run_dc(family, load='.1')
                self.assertAlmostEqual(result.net_voltages['OUT'] / .1, limit, delta=.002)

    def test_fixed_ground_is_relative_to_its_pin(self):
        board, netlist, _ = circuit('78xx')
        for net in netlist.nets:
            # Lift only the regulator's GND pin, not the external load ground.
            net.pins[:] = [p for p in net.pins if not (p.ref == 'U2' and p.pin == 2)]
        netlist.nets.append(Net(99, 'REF', [NetlistPin('U2', 2)]))
        board.assign_terminal('V2', 'REF')
        result = simulate(board, netlist, {'V1': 18, 'V2': 5})
        self.assertIsNone(result.error)
        self.assertAlmostEqual(result.net_voltages['OUT'], 14, delta=.003)

    def test_externally_driven_output_is_not_sunk_or_backfed(self):
        for family in ('LM317', 'LM338', 'LM350', '78xx'):
            with self.subTest(family=family):
                board, netlist, _ = circuit(family)
                board.assign_terminal('V2', 'OUT')
                result = simulate(board, netlist, {'V1': 0, 'V2': 10})
                self.assertIsNone(result.error)
                self.assertAlmostEqual(result.net_voltages['OUT'], 10, delta=1e-6)
                # Only the externally supplied load/divider draws current;
                # the pass element cannot source or sink with VIN removed.
                self.assertAlmostEqual(result.branch_currents['v_bb_v1'], 0, delta=1e-8)

    def test_transient_with_output_capacitor(self):
        for family in ('LM317', 'LM338', 'LM350', '78xx'):
            with self.subTest(family=family):
                board, netlist, add = circuit(family, capacitor=True)
                add('Vsig', '', 'VSIN', {1: 'VIN', 2: 'GND'}, placed=False,
                    properties={'Sim.Params': 'dc=13 ampl=1 f=100'})
                result = simulate_transient(board, netlist, {'V1': 13}, ['OUT'])
                self.assertIsNone(result.error, result.spice_output)
                values = result.transient_traces['OUT'].values
                self.assertGreater(len(values), 100)
                self.assertTrue(all(abs(v - 9) < .03 for v in values))

    def test_transient_drops_out_when_input_headroom_is_lost(self):
        board, netlist, add = circuit('78xx', capacitor=True)
        add('Vsig', '', 'VSIN', {1: 'VIN', 2: 'GND'}, placed=False,
            properties={'Sim.Params': 'dc=11 ampl=4 f=10'})
        result = simulate_transient(board, netlist, {'V1': 11}, ['OUT'])
        self.assertIsNone(result.error, result.spice_output)
        values = result.transient_traces['OUT'].values
        self.assertGreater(max(values), 8.9)
        self.assertLess(min(values), 7)
        self.assertLess(max(values), 9.01)


if __name__ == '__main__':
    unittest.main()
