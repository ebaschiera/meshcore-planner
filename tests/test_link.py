import math

import numpy as np

from mcplan import link
from mcplan.antennas import EU_869_MAX_ERP_DBM, compliant_tx_dbm, erp_dbm
from mcplan.link import _knife_J, bullington_db, fspl_db, vertical_pattern_loss


def test_fspl_reference():
    # 868 MHz, 10 km ~ 111.2 dB
    assert abs(fspl_db(10_000, 868) - 111.2) < 0.1


def test_knife_edge_grazing_is_6db():
    assert abs(_knife_J(0.0) - 6.0) < 0.1
    assert _knife_J(-1.0) == 0.0


def test_bullington_flat_short_path_no_loss():
    d = np.linspace(0, 5000, 101)
    z = np.zeros_like(d)
    assert bullington_db(d, z, 30.0, 30.0, 869.6) < 0.5


def test_bullington_blocking_ridge_adds_loss():
    d = np.linspace(0, 20000, 401)
    z = np.zeros_like(d)
    z[200] = 200.0                       # 200 m ridge mid-path, antennas at 10 m
    assert bullington_db(d, z, 10.0, 10.0, 869.6) > 25


def test_verdict_thresholds():
    assert link.verdict(15) == "reliable"
    assert link.verdict(5) == "marginal"
    assert link.verdict(-1) == "no"


def test_vertical_pattern_is_3db_down_at_half_full_beamwidth():
    assert vertical_pattern_loss(0, 40) == 0
    assert abs(vertical_pattern_loss(20, 40) - 3.0) < 1e-9
    assert vertical_pattern_loss(30, None) == 0


def test_erp_limiter_reduces_conducted_power_when_needed():
    tx = compliant_tx_dbm(22, gain_dbi=9, loss_db=0.5)
    assert tx < 22
    assert abs(erp_dbm(tx, 9, 0.5) - EU_869_MAX_ERP_DBM) < 1e-9
