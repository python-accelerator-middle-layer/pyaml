"""
BPM module.

This module provides BPM functionality for the PyAML accelerator middle layer.
"""

from ..common.holders.element_holder import ElementHolder
from ..validation import DynamicValidation, register_schema
from .array import ArrayConfig

# Define the main class name for this module
PYAMLCLASS = "BPM"


@register_schema
class BPM(ArrayConfig, DynamicValidation):
    """
    :py:class:`.BPMArray` configuration.

    Parameters
    ----------
    name : str
        Name under which the array is registered and later looked up.
    elements : list[str]
        Element name patterns making up the array: literal names, ``fnmatch`` wildcards, or ``re:`` regular
        expressions.

    Methods
    -------
    fill_array(holder)
        Fill the :py:class:`.BPMArray` using element holder (:py:class:`~pyaml.lattice.simulator.Simulator` or
        :py:class:`~pyaml.control.controlsystem.ControlSystem`) and add the array to the holder. This method is
        called when an :py:class:`~pyaml.accelerator.Accelerator` is loaded but can be used to create arrays by
        code as shown bellow:

    Examples
    --------
    Here is an example using a yaml configuration file:

    .. code-block:: yaml

        arrays:                    # Global array section
        - type: pyaml.arrays.bpm   # Type of array
            name: BPM              # Name of the array
            elements:              # Element names
            - BPM_C04-01
            - BPM_C04-02
            - BPM_C04-03

    A :py:class:`.BPMArray` configuration can also be created by code using the
    following example:

    .. code-block:: python

        >>>  from pyaml.arrays.bpm import BPM,ConfigModel as BPMArrayConfigModel
        >>>  bpm_cfg = BPM(BPMArrayConfigModel(
                        name="BPM",
                        elements=["BPM_C04-01","BPM_C04-02","BPM_C04-03"]
                       ))
    """

    def __init__(self, name: str, elements: list[str]):
        """
        Initialize the BPM.
        """
        super().__init__(name, elements)

    def fill_array(self, holder: ElementHolder):
        """
        Fill the :py:class:`.BPMArray` using element holder
        (:py:class:`~pyaml.lattice.simulator.Simulator`
        or :py:class:`~pyaml.control.controlsystem.ControlSystem`)
        and add the array to the holder. This method is called when an
        :py:class:`~pyaml.accelerator.Accelerator` is loaded but can be
        used to create arrays by code as shown bellow:

        .. code-block:: python

            >>> bpm_cfg.fill_array(sr.design) # For arrays created on the fly
            >>> orbit = sr.design.diagnostic.bpm.get_array("BPM").position.get()
            >>> print(orbit)
            [[ 6.02736506e-10  0.00000000e+00]
             [-3.06292158e-08  0.00000000e+00]
             [-2.80366116e-08  0.00000000e+00]]

        Parameters
        ----------
        holder : ElementHolder
            The element holder to populate the :py:class:`.BPMArray` with.
        """
        holder.diagnostic.bpm.add_array(self._name, self._elements)
