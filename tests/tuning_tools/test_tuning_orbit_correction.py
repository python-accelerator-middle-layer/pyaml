import logging
from pathlib import Path

import numpy as np
import pytest

from pyaml.accelerator import Accelerator
from pyaml.common.constants import Action
from pyaml.common.exception import PyAMLConfigException, PyAMLException
from pyaml.configuration.factory import Factory


def test_tuning_orbit_correction():
    logging.getLogger("pyaml.tuning_tools").setLevel(logging.WARNING)

    parent_folder = Path(__file__).parent
    config_path = parent_folder.joinpath("..", "config", "EBSOrbit.yaml").resolve()
    sr = Accelerator.load(config_path)
    element_holder = sr.design

    ## generate some orbit
    np.random.seed(42)
    std_kick = 1e-6
    hcorr = element_holder.magnet.get_array("HCorr")
    vcorr = element_holder.magnet.get_array("VCorr")
    bpms = element_holder.diagnostic.bpm.get_array("BPM")

    # for callback testing
    actions = []

    def callback(action, data):
        actions.append(action)
        return True

    x, y = bpms.position.get().T  # get reference orbit
    reference = np.concat((x, y))
    # there should be nothing to correct, but still work
    element_holder.tool.orbit.correct(reference=reference, callback=callback)

    assert Action.BEFORE_BPM_READING in actions

    h_strengths = hcorr.strength.get() + std_kick * np.random.normal(size=len(hcorr))
    v_strengths = vcorr.strength.get() + std_kick * np.random.normal(size=len(vcorr))

    # mangle orbit
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)

    positions_bc = bpms.position.get()
    std_bc = np.std(positions_bc, axis=0)
    original_H = 6.667876984477872e-05
    original_V = 4.596925753632764e-05
    assert np.isclose(std_bc[0], original_H, rtol=0, atol=1e-14)
    assert np.isclose(std_bc[1], original_V, rtol=0, atol=1e-14)

    element_holder.tool.orbit.correct(reference=None)

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.054093306546607e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.789271163619949e-07, rtol=0, atol=1e-14)

    # mangle orbit again, test gain_h/gain_v
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    element_holder.tool.orbit.correct(gain_h=0.5, gain_v=0.1)

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 3.35697276761084e-05, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.134022877212121e-05, rtol=0, atol=1e-14)

    # mangle orbit again, test gain/gain_v
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    element_holder.tool.orbit.correct(gain=1, gain_v=0.1)

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.119687659921698e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.1314729706686444e-05, rtol=0, atol=1e-14)

    # mangle orbit again, test singular_values_h
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    element_holder.tool.orbit.correct(singular_values_h=100)

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 1.407498808433106e-06, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.790103697644036e-07, rtol=0, atol=1e-14)

    # mangle orbit again, test singular_values_v
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    element_holder.tool.orbit.correct(singular_values_v=50)

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.054514402135771e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 2.7648819443570936e-06, rtol=0, atol=1e-14)

    # mangle orbit again, test plane=H
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    element_holder.tool.orbit.correct(plane="H")

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.25813506653942e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.5908728774474065e-05, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], original_V, rtol=1e-2, atol=1e-14)

    # mangle orbit again, test plane=V
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    element_holder.tool.orbit.correct(plane="V")

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 6.65117255381606e-05, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.845815082760313e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[0], original_H, rtol=1e-2, atol=1e-14)

    # mangle orbit again, corrector weight
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)

    element_holder.tool.orbit.set_weight("SJ2A-C04-H", 2)
    element_holder.tool.orbit.correct()

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.057265926153962e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.78927471675123e-07, rtol=0, atol=1e-14)
    element_holder.tool.orbit.set_weight("SJ2A-C04-H", 1)

    # mangle orbit again, test bpm weight
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)

    element_holder.tool.orbit.set_weight("BPM_C04-05", 2)
    element_holder.tool.orbit.correct()

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.056719006414065e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.790610352466602e-07, rtol=0, atol=1e-14)
    element_holder.tool.orbit.set_weight("BPM_C04-05", 1)

    # mangle orbit again, test virtual weight
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)

    element_holder.tool.orbit.set_virtual_weight(2)
    element_holder.tool.orbit.correct()

    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 5.05398857685373e-07, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.789270969888965e-07, rtol=0, atol=1e-14)
    element_holder.tool.orbit.set_virtual_weight(1000)

    # mangle orbit again, test virtual target
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)

    virtual_target = 1e-8
    element_holder.tool.orbit.correct(virtual_target=virtual_target)

    delta_h_strengths = hcorr.strength.get() - h_strengths
    delta_h_strengths_sum = -np.sum(delta_h_strengths)
    assert np.isclose(delta_h_strengths_sum - virtual_target, 0, rtol=0, atol=1e-13)
    element_holder.tool.orbit.set_virtual_weight(1)

    # mangle orbit again, test reference
    hcorr.strength.set(h_strengths)
    vcorr.strength.set(v_strengths)
    reference = np.concatenate((positions_bc[:, 0], positions_bc[:, 1]))
    element_holder.tool.orbit.correct(reference=reference)
    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], original_H, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], original_V, rtol=0, atol=1e-14)

    # no need to mangle orbit again, test reference/plane=H
    element_holder.tool.orbit.correct(reference=reference / 2, plane="H")
    positions_ac = bpms.position.get()
    std_ac = np.std(positions_ac, axis=0)
    assert np.isclose(std_ac[0], 3.360429728849497e-05, rtol=0, atol=1e-14)
    assert np.isclose(std_ac[1], 4.5937430373721725e-05, rtol=0, atol=1e-14)

    # no need to mangle orbit again, test rf
    x, y = bpms.position.get().T  # get reference orbit
    reference_before_rf = np.concat((x, y))

    frf = element_holder.rf.frequency.get()
    element_holder.rf.frequency.set(frf + 100)
    for _ in range(3):
        element_holder.tool.orbit.correct(
            reference=reference_before_rf,
            plane="H",
            rf=True,
            gain_rf=1,
            gain_h=0,
        )

    frf_after = element_holder.rf.frequency.get()
    assert np.isclose(frf, frf_after, rtol=0, atol=1e-16)

    # no need to mangle orbit again, test rf
    x, y = bpms.position.get().T  # get reference orbit
    reference_before_rf = np.concat((x, y))

    rf_weight = element_holder.tool.orbit.get_rf_weight()
    element_holder.tool.orbit.set_rf_weight(1.1 * rf_weight)
    frf = element_holder.rf.frequency.get()
    element_holder.rf.frequency.set(frf + 100)
    for _ in range(8):
        element_holder.tool.orbit.correct(
            reference=reference_before_rf,
            plane="H",
            rf=True,
            gain_rf=1,
            gain_h=0,
        )

    frf_after = element_holder.rf.frequency.get()
    assert np.isclose(frf, frf_after, rtol=0, atol=1e-16)
    element_holder.tool.orbit.set_rf_weight(rf_weight)

    # test getters of weights
    assert np.isclose(element_holder.tool.orbit.get_weight("BPM_C04-05", plane="H"), 1, rtol=0, atol=1e-16)
    assert np.isclose(element_holder.tool.orbit.get_virtual_weight(), 1, rtol=0, atol=1e-16)
    assert np.isclose(element_holder.tool.orbit.get_rf_weight(), rf_weight, rtol=0, atol=1e-16)


def test_tuning_orbit_correction_config():
    # test orbit config
    config_dict = {
        "type": "pyaml.tuning_tools.orbit",
        "bpm_array_name": "BPM",
        "hcorr_array_name": "HCorr",
        "vcorr_array_name": "VCorr",
        "name": "TEST_ORBIT_CORRECTION",
        "singular_values": "162",
        "response_matrix": "file:does_not_exist.json",
    }
    orbit_cor = Factory.build(config_dict, ignore_external=False)
    Factory.clear()

    config_dict = {
        "type": "pyaml.tuning_tools.orbit",
        "bpm_array_name": "BPM",
        "hcorr_array_name": "HCorr",
        "vcorr_array_name": "VCorr",
        "name": "TEST_ORBIT_CORRECTION",
        "singular_values_h": "162",
        "response_matrix": "file:does_not_exist.json",
    }
    try:
        orbit_cor = Factory.build(config_dict, ignore_external=False)
    except PyAMLConfigException as exc:
        # failed successfully!
        Factory.clear()

    config_dict = {
        "type": "pyaml.tuning_tools.orbit",
        "bpm_array_name": "BPM",
        "hcorr_array_name": "HCorr",
        "vcorr_array_name": "VCorr",
        "name": "TEST_ORBIT_CORRECTION",
        "singular_values_h": "162",
        "singular_values_v": "162",
        "response_matrix": "file:does_not_exist.json",
    }
    orbit_cor = Factory.build(config_dict, ignore_external=False)
    Factory.clear()

    config_dict = {
        "type": "pyaml.tuning_tools.orbit",
        "bpm_array_name": "BPM",
        "hcorr_array_name": "HCorr",
        "vcorr_array_name": "VCorr",
        "name": "TEST_ORBIT_CORRECTION",
        "singular_values_H": "162",
        "singular_values_V": "162",
        "response_matrix": "file:does_not_exist.json",
    }
    with pytest.raises(PyAMLConfigException):
        Factory.build(config_dict, ignore_external=False)
    Factory.clear()


def test_tuning_orbit_compute_correction():
    parent_folder = Path(__file__).parent
    config_path = parent_folder.joinpath("..", "config", "EBSOrbit.yaml").resolve()
    sr = Accelerator.load(config_path)
    element_holder = sr.design
    orbit = element_holder.tool.orbit

    np.random.seed(42)
    hcorr = element_holder.magnet.get_array("HCorr")
    vcorr = element_holder.magnet.get_array("VCorr")
    hcorr.strength.set(hcorr.strength.get() + 1e-6 * np.random.normal(size=len(hcorr)))
    vcorr.strength.set(vcorr.strength.get() + 1e-6 * np.random.normal(size=len(vcorr)))
    h_before = hcorr.strength.get()
    v_before = vcorr.strength.get()
    frf = element_holder.rf.frequency.get()

    trims = orbit.compute_correction(rf=True)

    # nothing was sent
    assert np.array_equal(hcorr.strength.get(), h_before)
    assert np.array_equal(vcorr.strength.get(), v_before)
    assert element_holder.rf.frequency.get() == frf
    assert set(trims) == set(hcorr.names()) | set(vcorr.names()) | {"rf"}

    # a callback abort returns None without raising and sends nothing
    received = []

    def abort(action, data):
        received.append((action, data["mode"], data["source"]))
        return False

    assert orbit.compute_correction(rf=True, callback=abort) is None
    assert orbit.correct(rf=True, callback=abort) is None
    assert received == 2 * [(Action.BEFORE_BPM_READING, orbit.attached_to(), orbit)]

    # other exceptions reach the caller
    def fail(action, data):
        raise RuntimeError("callback failed")

    with pytest.raises(RuntimeError, match="callback failed"):
        orbit.correct(rf=True, callback=fail)

    assert np.array_equal(hcorr.strength.get(), h_before)
    assert np.array_equal(vcorr.strength.get(), v_before)
    assert element_holder.rf.frequency.get() == frf

    # correct() sends the same changes and returns them
    applied = orbit.correct(rf=True)
    assert applied.keys() == trims.keys()
    np.testing.assert_allclose(hcorr.strength.get() - h_before, [trims[n] for n in hcorr.names()], rtol=0, atol=1e-15)
    np.testing.assert_allclose(vcorr.strength.get() - v_before, [trims[n] for n in vcorr.names()], rtol=0, atol=1e-15)
    assert np.isclose(element_holder.rf.frequency.get() - frf, trims["rf"], rtol=0, atol=1e-6)

    # measurements that read the orbit through the same interface stop on a false
    # result before a BPM reading too
    def abort_on_bpm_reading(action, data):
        return action != Action.BEFORE_BPM_READING

    assert element_holder.tool.orm.measure(callback=abort_on_bpm_reading) is False
    assert element_holder.tool.dispersion.measure(callback=abort_on_bpm_reading) is False


def test_tuning_orbit_apply_correction():
    parent_folder = Path(__file__).parent
    config_path = parent_folder.joinpath("..", "config", "EBSOrbit.yaml").resolve()
    sr = Accelerator.load(config_path)
    element_holder = sr.design
    orbit = element_holder.tool.orbit

    np.random.seed(42)
    hcorr = element_holder.magnet.get_array("HCorr")
    vcorr = element_holder.magnet.get_array("VCorr")
    hcorr.strength.set(hcorr.strength.get() + 1e-6 * np.random.normal(size=len(hcorr)))
    vcorr.strength.set(vcorr.strength.get() + 1e-6 * np.random.normal(size=len(vcorr)))
    h_before = hcorr.strength.get()
    v_before = vcorr.strength.get()
    frf = element_holder.rf.frequency.get()

    # compute, then apply the held changes
    trims = orbit.compute_correction(rf=True)
    orbit.apply_correction(trims)
    h_applied = hcorr.strength.get()
    v_applied = vcorr.strength.get()
    frf_applied = element_holder.rf.frequency.get()

    # same machine state, correct() in one call gives the same result
    hcorr.strength.set(h_before)
    vcorr.strength.set(v_before)
    element_holder.rf.frequency.set(frf)
    orbit.correct(rf=True)
    np.testing.assert_allclose(hcorr.strength.get(), h_applied, rtol=0, atol=1e-15)
    np.testing.assert_allclose(vcorr.strength.get(), v_applied, rtol=0, atol=1e-15)
    assert np.isclose(element_holder.rf.frequency.get(), frf_applied, rtol=0, atol=1e-6)


@pytest.mark.parametrize(
    "bad_trims",
    [
        {"NOT_A_CORRECTOR": 1e-6},
        {"rf": float("nan")},
    ],
)
def test_tuning_orbit_apply_correction_refuses(bad_trims):
    parent_folder = Path(__file__).parent
    config_path = parent_folder.joinpath("..", "config", "EBSOrbit.yaml").resolve()
    sr = Accelerator.load(config_path)
    element_holder = sr.design
    orbit = element_holder.tool.orbit

    hcorr = element_holder.magnet.get_array("HCorr")
    vcorr = element_holder.magnet.get_array("VCorr")
    h_before = hcorr.strength.get()
    v_before = vcorr.strength.get()
    frf = element_holder.rf.frequency.get()

    # a valid change next to the bad entry must not be sent either
    with pytest.raises(PyAMLException):
        orbit.apply_correction({**bad_trims, hcorr.names()[0]: 1e-6})

    assert np.array_equal(hcorr.strength.get(), h_before)
    assert np.array_equal(vcorr.strength.get(), v_before)
    assert element_holder.rf.frequency.get() == frf

    # nothing to correct sends nothing
    orbit.apply_correction({})
    assert np.array_equal(hcorr.strength.get(), h_before)
    assert np.array_equal(vcorr.strength.get(), v_before)
    assert element_holder.rf.frequency.get() == frf
