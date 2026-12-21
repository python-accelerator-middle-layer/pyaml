import numpy as np
import pytest

from pyaml.accelerator import Accelerator


def test_tune():
    sr: Accelerator = Accelerator.load("tests/config/EBSTune.yaml", ignore_external=True)
    sr.design.get_lattice().disable_6d()

    quadForTuneDesign = sr.design.magnet.get_array("QForTune")

    # Build tune response matrix (hardware units)

    tune_monitor = sr.design.diagnostic.get("BETATRON_TUNE")
    tune = tune_monitor.tune.get()
    print(tune)
    tunemat = np.zeros((len(quadForTuneDesign), 2))

    idx = 0
    for m in quadForTuneDesign:
        current = m.hardware.get()
        m.hardware.set(current + 1e-6)
        dq = tune_monitor.tune.get() - tune
        tunemat[idx] = dq * 1e6
        m.hardware.set(current)
        idx += 1

    # Compute correction matrix
    correctionmat = np.linalg.pinv(tunemat.T)

    # Correct tune
    currents = quadForTuneDesign.hardware.get()
    currents += np.matmul(correctionmat, [0.1, 0.05])  # Ask for correction [dqx,dqy]
    quadForTuneDesign.hardware.set(currents)
    newTune = tune_monitor.tune.get()
    units = quadForTuneDesign.hardware.unit()
    diffTune = newTune - tune
    assert np.abs(diffTune[0] - 0.1) < 1e-3
    assert np.abs(diffTune[1] - 0.05) < 1.1e-3
    assert np.isclose(currents[0], 88.04522942, rtol=1e-8, atol=0)
    assert np.isclose(currents[1], 88.26677735, rtol=1e-8, atol=0)
    assert units == "A"
