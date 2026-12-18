import json
import logging
from pathlib import Path

from pyaml.accelerator import Accelerator
from pyaml.common.constants import Action


def test_tuning_orm(tmp_path):
    logging.getLogger("pyaml.tuning_tools").setLevel(logging.WARNING)

    parent_folder = Path(__file__).parent
    config_path = parent_folder.joinpath("..", "config", "EBSOrbit.yaml").resolve()
    sr = Accelerator.load(config_path)
    element_holder = sr.design

    dispersion = element_holder.tool.dispersion

    # for callback testing
    actions = []

    def callback(action, data):
        actions.append(action)
        return True

    reference_frequency = dispersion.rf_plant.frequency.get()
    dispersion.measure(callback=callback)

    # check callback actions:
    assert Action.BEFORE_BPM_READING in actions
    assert Action.APPLY in actions
    assert Action.MEASURE in actions
    assert Action.INIT in actions
    assert Action.RESTORE in actions

    dispersion_data = dispersion.get()

    bpms = element_holder.diagnostic.bpm.get_array("BPM")

    assert len(dispersion_data["frequency_response_x"]) == len(bpms)
    assert len(dispersion_data["frequency_response_y"]) == len(bpms)
    assert dispersion_data["reference_frequency"] == reference_frequency
    assert dispersion_data["observable_names"] == bpms.names()

    save_path = tmp_path / "dispersion.json"
    dispersion.save(save_path)
    saved_data = json.loads(save_path.read_text())
    assert saved_data["reference_frequency"] == reference_frequency
    assert saved_data["observable_names"] == bpms.names()

    # Check that cancellation restores the perturbed RF frequency.
    initial_frequency = dispersion.rf_plant.frequency.get()
    applied_frequencies = []

    def cancel_after_apply(action, data):
        if action == Action.APPLY:
            applied_frequencies.append(dispersion.rf_plant.frequency.get())
            return False
        return True

    completed = dispersion.measure(callback=cancel_after_apply)

    assert completed is False
    assert len(applied_frequencies) == 1
    assert applied_frequencies[0] != initial_frequency
    assert dispersion.rf_plant.frequency.get() == initial_frequency
