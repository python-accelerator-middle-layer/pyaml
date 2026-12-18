"""Simulator attachment and main/trim writes, without control-system dependencies."""

import at
import numpy as np
import pytest
from scipy.constants import speed_of_light

from pyaml.accelerator import Accelerator
from pyaml.lattice.abstract_impl import RWStrengthScalar
from pyaml.lattice.simulator import Simulator
from pyaml.magnet.inline_curve import InlineCurve
from pyaml.magnet.linear_serialized_with_trims_model import LinearSerializedMagnetWithTrimsModel
from pyaml.magnet.serialized_magnet_trims import SerializedMagnetsWithTrims
from pyaml.magnet.trim_coil import TrimCoil


@pytest.mark.parametrize(
    "initial_d2, different_models, initial_main",
    [(0.01, False, 0.01), (0.03, False, 0.02), (0.03, True, 0.0132)],
)
def test_serialized_trim_simulator_attachment(tmp_path, initial_d2, different_models, initial_main):
    path = tmp_path / "ring.mat"
    at.save_lattice(at.Lattice([at.Dipole("D1", 1, 0.01), at.Dipole("D2", 1, initial_d2)], energy=6e9), path)
    simulator = Simulator("design", str(path))
    curve = InlineCurve([[0, 0], [1, 1], [2, 4], [3, 9]])
    model = LinearSerializedMagnetWithTrimsModel(
        curves=[InlineCurve([[0, 0], [1, 2], [2, 5], [3, 12]]), curve] if different_models else curve,
        calibration_factors=[2, 1] if different_models else 1,
        calibration_offsets=[0.002, 0] if different_models else 0,
        trims=[TrimCoil("D2", "T2", "trim/current", trim_factor=-2, hardware_unit="trim A")],
        powerconverter="main/current",
        unit="rad",
        hardware_unit="A",
    )
    family = SerializedMagnetsWithTrims("series", "B0", ["D1", "D2"], model)
    Accelerator("test", "test", energy=speed_of_light, simulators=[simulator], devices=[family])
    attached = simulator.serialized_magnet["series"]
    trim = simulator.magnet["T2"]
    assert isinstance(attached, SerializedMagnetsWithTrims)
    assert attached.get_trim_magnets() == [trim]
    assert attached.names() == ["D1", "D2"]
    assert len(attached) == 2
    assert trim.peer is simulator
    assert simulator.get_at_elems(trim) == simulator.get_at_elems(attached[1])
    assert trim.hardware.unit() == "trim A"
    # For differing models, the normalized residual is
    # (4*I + 0.002 - 0.01)/24 + (I - 0.03)/9 = 0, giving I = 0.0132.
    np.testing.assert_allclose(attached.magnets.strength.get(), [0.01, initial_main])
    assert trim.strength.get() == pytest.approx(initial_d2 - initial_main)
    total = RWStrengthScalar(simulator.get_at_elems(trim), attached[1].polynom, model.get_sub_model(1))
    assert total.get() == pytest.approx(initial_d2)
    total.set(initial_d2 + 0.005)
    assert attached[1].strength.get() == pytest.approx(initial_main)
    assert trim.strength.get() == pytest.approx(initial_d2 + 0.005 - initial_main)
    attached.hardware.set(1.0)
    trim.hardware.set(-0.25)
    assert trim.strength.get() == pytest.approx(1.5)
    # Main-strength writes currently preserve trim current, not trim strength.
    attached.strength.set(model.compute_mean_strength(2.0))
    assert trim.hardware.get() == pytest.approx(-0.25)
    assert trim.strength.get() == pytest.approx(2.5)
    trim.strength.set(1.0)
    assert attached.hardware.get() == pytest.approx(2.0)
    assert trim.hardware.get() == pytest.approx(-0.1)
    attached.magnets.strength.set(model.compute_strengths([1.0]))
    assert trim.hardware.get() == pytest.approx(-0.1)
    attached[1].strength.set(model.compute_strengths([2.0])[1])
    assert trim.hardware.get() == pytest.approx(-0.1)
    attached.magnets.hardware.set(np.array([1.0, 1.0]))
    assert trim.hardware.get() == pytest.approx(-0.1)
    for index, member in enumerate(attached):
        total = RWStrengthScalar(simulator.get_at_elems(member), member.polynom, model.get_sub_model(index))
        expected = member.strength.get() + (trim.strength.get() if index == 1 else 0)
        assert total.get() == pytest.approx(expected)
