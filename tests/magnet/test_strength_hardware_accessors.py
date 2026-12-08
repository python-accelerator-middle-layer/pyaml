"""
Every magnet object reads and writes its values through ``strength`` and ``hardware``.

``get()`` returns a scalar or a vector depending on the object, not on the name of the accessor:
- a magnet, or a serialized family used as one magnet, gives one value,
- a combined-function magnet gives one value per multipole,
- a magnet array, including ``family.magnets``, gives one value per magnet.
"""

import numpy as np
import pytest

from pyaml.accelerator import Accelerator

TANGO_DUMMY = [{"name": "tango-pyaml", "path": "tests/dummy_cs/tango-pyaml"}]


@pytest.mark.parametrize("install_test_package", TANGO_DUMMY, indirect=True)
def test_magnet_cfm_and_arrays_use_strength_and_hardware(install_test_package):
    sr = Accelerator.load("tests/config/sr.yaml")

    # One magnet: one value
    corrector = sr.design.magnet.get("SH1A-C01-H")
    assert np.ndim(corrector.strength.get()) == 0

    # A combined-function magnet: one value per multipole (H, V and skew quadrupole)
    cfm = sr.live.combined_function_magnet.get("SH1A-C01")
    assert np.shape(cfm.strength.get()) == (3,)
    assert np.shape(cfm.hardware.get()) == (3,)

    # A magnet array: one value per magnet
    hcorr = sr.design.magnet.get_array("HCORR")
    assert np.shape(hcorr.strength.get()) == (len(hcorr),)

    # An array of combined-function magnets: the multipoles of every magnet, one after the other
    cfms = sr.design.combined_function_magnet.get_array("CFM")
    assert np.shape(cfms.strength.get()) == (6,)

    # The plural names do not exist anymore
    for obj in [cfm, hcorr, cfms]:
        assert not hasattr(obj, "strengths")
        assert not hasattr(obj, "hardwares")


def test_serialized_family_gives_one_value_and_its_magnets_one_value_each():
    sr = Accelerator.load("tests/config/sr_serialized_magnets.yaml", include_locations=False, ignore_external=True)
    family = sr.design.serialized_magnet.get("QF1A")
    family.hardware.set(80.0)

    # The family is one magnet: one value, the average strength and the current of its power supply
    assert np.ndim(family.strength.get()) == 0
    assert family.hardware.get() == pytest.approx(80.0)

    # family.magnets is the magnet array of its series: one value per magnet
    assert np.shape(family.magnets.strength.get()) == (family.get_nb_magnets(),)
    assert np.allclose(family.magnets.hardware.get(), 80.0)

    # The plural names do not exist anymore
    assert not hasattr(family, "strengths")
    assert not hasattr(family, "hardwares")
