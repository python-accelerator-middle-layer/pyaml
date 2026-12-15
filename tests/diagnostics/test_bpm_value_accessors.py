"""
A BPM and a BPM array expose the same accessors: position, h, v, offset and tilt.

``get()`` returns the value of one BPM, or one value per BPM for an array:
- position and offset: (h, v) for one BPM, shape (n, 2) for an array,
- h, v and tilt: one number for one BPM, shape (n,) for an array.
"""

import numpy as np
import pytest

from pyaml.accelerator import Accelerator
from pyaml.common.exception import PyAMLException

TANGO_DUMMY = [{"name": "tango-pyaml", "path": "tests/dummy_cs/tango-pyaml"}]


def load_bpms():
    """Return the BPM BPM_C04-01 and the array BPMS (BPM_C04-01 and BPM_C04-02) of the design mode."""
    sr = Accelerator.load("tests/config/sr.yaml")
    return sr.design.diagnostic.bpm.get("BPM_C04-01"), sr.design.diagnostic.bpm.get_array("BPMS")


def read_everything(source):
    """Code written once, used on a BPM and on a BPM array."""
    return {
        "position": source.position.get(),
        "h": source.h.get(),
        "v": source.v.get(),
        "offset": source.offset.get(),
        "tilt": source.tilt.get(),
    }


@pytest.mark.parametrize("install_test_package", TANGO_DUMMY, indirect=True)
def test_same_code_reads_one_bpm_or_an_array(install_test_package):
    bpm, bpms = load_bpms()

    # One BPM: (h, v) pairs and single numbers
    one = read_everything(bpm)
    assert np.shape(one["position"]) == (2,)
    assert np.ndim(one["h"]) == 0 and np.ndim(one["v"]) == 0
    assert np.shape(one["offset"]) == (2,)
    assert np.ndim(one["tilt"]) == 0

    # An array of 2 BPMs: one value per BPM
    many = read_everything(bpms)
    assert np.shape(many["position"]) == (2, 2)
    assert np.shape(many["h"]) == (2,) and np.shape(many["v"]) == (2,)
    assert np.shape(many["offset"]) == (2, 2)
    assert np.shape(many["tilt"]) == (2,)

    # h and v are the two columns of position
    assert one["h"] == pytest.approx(one["position"][0])
    assert one["v"] == pytest.approx(one["position"][1])
    assert np.allclose(many["h"], many["position"][:, 0])
    assert np.allclose(many["v"], many["position"][:, 1])

    # h and v of one BPM are in metres, like position
    assert bpm.h.unit() == "m"
    assert bpm.v.unit() == "m"

    # The plural name does not exist anymore
    assert not hasattr(bpm, "positions")
    assert not hasattr(bpms, "positions")


@pytest.mark.parametrize("install_test_package", TANGO_DUMMY, indirect=True)
def test_array_writes_the_offset_and_tilt_of_each_bpm(install_test_package):
    bpm, bpms = load_bpms()

    # One (h, v) offset pair per BPM, one tilt per BPM
    bpms.offset.set([[1e-4, 2e-4], [3e-4, 4e-4]])
    bpms.tilt.set([0.01, 0.02])

    # Each BPM of the array got its own values
    assert np.allclose(bpm.offset.get(), [1e-4, 2e-4])
    assert bpm.tilt.get() == pytest.approx(0.01)
    assert np.allclose(bpms.offset.get(), [[1e-4, 2e-4], [3e-4, 4e-4]])
    assert np.allclose(bpms.tilt.get(), [0.01, 0.02])

    # A single number is written to every BPM, like on magnet arrays
    bpms.offset.set(0.0)
    bpms.tilt.set(0.0)
    assert np.allclose(bpms.offset.get(), 0.0)
    assert np.allclose(bpms.tilt.get(), 0.0)


@pytest.mark.parametrize(
    "accessor, wrong_value",
    [
        ("offset", [1e-4, 2e-4]),  # one pair for 2 BPMs
        ("offset", [[1e-4, 2e-4, 3e-4]] * 2),  # three values per BPM
        ("tilt", [0.01, 0.02, 0.03]),  # 3 tilts for 2 BPMs
    ],
)
@pytest.mark.parametrize("install_test_package", TANGO_DUMMY, indirect=True)
def test_array_write_with_a_wrong_shape_raises_and_writes_nothing(install_test_package, accessor, wrong_value):
    bpm, bpms = load_bpms()

    with pytest.raises(PyAMLException, match="per BPM is expected"):
        getattr(bpms, accessor).set(wrong_value)

    # Nothing was written
    assert np.allclose(bpms.offset.get(), 0.0)
    assert np.allclose(bpms.tilt.get(), 0.0)
