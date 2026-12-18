import logging
import tempfile
from pathlib import Path

import numpy as np

from pyaml.accelerator import Accelerator
from pyaml.common.constants import Action


def test_tuning_orm():
    logging.getLogger("pyaml.tuning_tools").setLevel(logging.WARNING)

    parent_folder = Path(__file__).parent
    config_path = parent_folder.joinpath("..", "config", "EBSOrbit.yaml").resolve()
    sr = Accelerator.load(config_path)
    element_holder = sr.design

    orm = element_holder.tool.orm

    bpms = element_holder.diagnostic.bpm.get_array("BPM")
    hcorr_names = element_holder.magnet.get_array("HCorr").names()[:4]
    vcorr_names = element_holder.magnet.get_array("VCorr").names()[:4]

    # for callback testing
    actions = []

    def callback(action, data):
        actions.append(action)
        return True

    orm.measure(corrector_names=hcorr_names + vcorr_names, callback=callback)

    orm_data = orm.get()
    orm_shape = np.array(orm_data["matrix"]).shape
    assert orm_shape == (2 * len(bpms), 8)
    assert orm_data["variable_deltas"] == [orm.corrector_delta] * orm_shape[1]
    assert orm_data["bipolar"] is True

    # check callback actions:
    assert Action.BEFORE_BPM_READING in actions
    assert Action.APPLY in actions
    assert Action.MEASURE in actions
    assert Action.INIT in actions
    assert Action.RESTORE in actions

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", prefix="orm_") as f:
        # save file
        orm.save(save_path=f.name)

        # load saved file
        element_holder.tool.orbit.load(f.name)
        loaded_data = element_holder.tool.orbit.response_matrix
        assert loaded_data.variable_deltas == orm_data["variable_deltas"]
        assert loaded_data.bipolar is orm_data["bipolar"]
    # Check that cancellation restores the perturbed corrector.
    corrector_name = hcorr_names[0]
    corrector = element_holder.magnet.get(name=corrector_name)
    initial_strength = corrector.strength.get()
    applied_strengths = []

    def cancel_after_apply(action, data):
        if action == Action.APPLY:
            applied_strengths.append(corrector.strength.get())
            return False
        return True

    completed = orm.measure(corrector_names=[corrector_name], callback=cancel_after_apply)

    assert completed is False
    assert len(applied_strengths) == 1
    assert applied_strengths[0] != initial_strength
    assert corrector.strength.get() == initial_strength
