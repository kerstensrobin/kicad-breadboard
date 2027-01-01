"""Regression tests for regulator detection and SPICE pin ordering."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'plugins'))

from breadboard.model.components import guess_type_id
from breadboard.model.simulation import _element_line


def test_unrelated_values_preserve_symbol_type():
    assert guess_type_id('R1', '7805', 'R', pin_count=2) == 'R'
    assert guess_type_id('J1', 'LM317', 'Conn_01x03', pin_count=3) is None
    assert guess_type_id('Q1', 'LM317', 'Q_NPN_CBE', pin_count=3) == 'NPN'


def test_reject_ambiguous_or_incompatible_regulators():
    for value, symbol in [('LM317', 'L7805'), ('LM338', 'LM317T'),
                          ('7812', 'L7805'), ('LM317', 'LM317_TO-3'),
                          ('LM317', 'LM317_SOT-223'), ('78L05', '78L05')]:
        assert guess_type_id('U1', value, symbol, pin_count=3) is None
    for count in (1, 2, 4):
        assert guess_type_id('U1', '7805', 'L7805', pin_count=count) is None


def test_regulator_pin_mapping():
    pins = {1: 'one', 2: 'two', 3: 'three'}
    for family in ('LM317', 'LM338', 'LM350'):
        assert guess_type_id('U1', family, family + '_TO-220', pin_count=3) == family
        line = _element_line('U1', family, pins, family)
        assert line.split()[:6] == ['XU1', 'three', 'two', 'one', 'BB_REG', 'SET=1.25']
    assert guess_type_id('U1', '7805', 'L7805CV', pin_count=3) == '78xx'
    line = _element_line('U1', '78xx', pins, '7812', 'L7812CV')
    assert line.split()[:6] == ['XU1', 'one', 'three', 'two', 'BB_REG', 'SET=12']
    assert _element_line('U1', '78xx', pins, '7805', 'L7812') is None
    assert _element_line('U1', '78xx', pins, 'LM317', 'L7812') is None
