"""
BPM Array module.

This module provides bpm array functionality for the PyAML accelerator middle layer.
"""

import numpy as np

from pyaml.diagnostics.bpm import BPM

from ..common.abstract import ReadFloatArray, ReadWriteFloatArray
from ..common.exception import PyAMLException
from ..common.units import common_unit, per_value_units
from ..control.deviceaccesslist import DeviceAccessList
from .element_array import ElementArray


class RWBPMPosition(ReadFloatArray):
    """
    Read/write access to BPM positions (horizontal and vertical).

    This class provides access to both horizontal and vertical positions
    of a list of BPMs. It supports both individual access and aggregated
    access through a device access list for improved performance.

    Parameters
    ----------
    name : str
        Name of the position accessor
    bpms : list[pyaml.diagnostics.bpm.BPM]
        List of BPM objects to access

    Methods
    -------
    get()
        Get BPM positions.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get().
    control_system_unit()
        Return the control-system unit for this quantity.
    set_aggregator(agg)
        Set the device access list aggregator for improved performance.
    """

    def __init__(self, name: str, bpms: list[BPM]):
        """
        Initialize the RWBPMPosition.
        """
        self.__bpms = bpms
        self.__name = name
        self.__aggregator: DeviceAccessList = None

    # Gets the values
    def get(self) -> np.array:
        """
        Get BPM positions.

        Returns
        -------
        np.array
            Array of shape (n_bpms, 2) containing horizontal and vertical
            positions for each BPM
        """
        if not self.__aggregator:
            return np.array([b.position.get() for b in self.__bpms])
        else:
            return self.__aggregator.get().reshape(len(self.__bpms), 2)

    # Gets the unit of the values
    def unit(self) -> str | list[list[str]]:
        """
        Return the pyAML unit for this quantity, i.e. returned by get().

        Returns
        -------
        str or list[list[str]]
            Unit label, or one per value (shaped like get()) if they differ.
        """
        return common_unit([per_value_units(b.position.unit(), 2) for b in self.__bpms])

    def control_system_unit(self) -> str | list[list[str | None]] | None:
        """Return the control-system unit for this quantity."""
        return common_unit([per_value_units(b.position.control_system_unit(), 2) for b in self.__bpms])

    # Set the aggregator (Control system only)
    def set_aggregator(self, agg: DeviceAccessList):
        """
        Set the device access list aggregator for improved performance.

        Parameters
        ----------
        agg : DeviceAccessList
            Device access list for aggregated reads
        """
        self.__aggregator = agg


class RWBPMSinglePosition(ReadFloatArray):
    """
    Read/write access to single axis BPM positions.

    This class provides access to either horizontal or vertical positions
    of a list of BPMs. It supports both individual access and aggregated
    access through a device access list for improved performance.

    Parameters
    ----------
    name : str
        Name of the position accessor
    bpms : list[pyaml.diagnostics.bpm.BPM]
        List of BPM objects to access
    idx : int
        Index for the position axis (0 for horizontal, 1 for vertical)

    Methods
    -------
    get()
        Get single axis BPM positions.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get().
    control_system_unit()
        Return the control-system unit for this quantity.
    set_aggregator(agg)
        Set the device access list aggregator for improved performance.
    """

    def __init__(self, name: str, bpms: list[BPM], idx: int):
        """
        Initialize the RWBPMSinglePosition.
        """
        self.__bpms = bpms
        self.__name = name
        self.__idx = idx
        self.__aggregator: DeviceAccessList = None

    # Gets the values
    def get(self) -> np.array:
        """
        Get single axis BPM positions.

        Returns
        -------
        np.array
            Array of positions for the specified axis (horizontal or vertical)
        """
        if not self.__aggregator:
            return np.array([b.position.get()[self.__idx] for b in self.__bpms])
        else:
            return self.__aggregator.get()

    # Gets the unit of the values
    def unit(self) -> str | list[str]:
        """
        Return the pyAML unit for this quantity, i.e. returned by get().

        Returns
        -------
        str or list[str]
            Unit label, or one per value if they differ.
        """
        return common_unit([per_value_units(b.position.unit(), 2)[self.__idx] for b in self.__bpms])

    def control_system_unit(self) -> str | list[str | None] | None:
        """Return the control-system unit for this quantity."""
        return common_unit([per_value_units(b.position.control_system_unit(), 2)[self.__idx] for b in self.__bpms])

    # Set the aggregator (Control system only)
    def set_aggregator(self, agg: DeviceAccessList):
        """
        Set the device access list aggregator for improved performance.

        Parameters
        ----------
        agg : DeviceAccessList
            Device access list for aggregated reads
        """
        self.__aggregator = agg


class RWBPMOffset(ReadWriteFloatArray):
    """
    Read/write access to the horizontal and vertical offsets of a list of BPMs.

    Parameters
    ----------
    name : str
        Name of the offset accessor
    bpms : list[pyaml.diagnostics.bpm.BPM]
        List of BPM objects to access

    Methods
    -------
    get()
        Get the BPM offsets.
    set(value)
        Set the BPM offsets.
    set_and_wait(value)
        Set the BPM offsets and wait for convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    control_system_unit()
        Return the control-system unit for this quantity.
    """

    def __init__(self, name: str, bpms: list[BPM]):
        """
        Initialize the RWBPMOffset.
        """
        self.__bpms = bpms
        self.__name = name

    def get(self) -> np.ndarray:
        """
        Get the BPM offsets.

        Returns
        -------
        np.ndarray
            Array of shape (n_bpms, 2) containing the horizontal and vertical offset of each BPM
        """
        return np.array([b.offset.get() for b in self.__bpms], dtype=float).reshape(len(self.__bpms), 2)

    def set(self, value: np.ndarray):
        """
        Set the BPM offsets.

        Parameters
        ----------
        value : np.ndarray
            Array of shape (n_bpms, 2) holding the horizontal and vertical offset of each BPM. A scalar is written to
            both offsets of every BPM.

        Raises
        ------
        PyAMLException
            If ``value`` is neither a scalar nor of shape (n_bpms, 2). Nothing is written.
        """
        nb = len(self.__bpms)
        if np.ndim(value) == 0:
            values = np.full((nb, 2), float(value))
        else:
            values = np.asarray(value, dtype=float)
            if values.shape != (nb, 2):
                raise PyAMLException(
                    f"BPMArray {self.__name} : one (h, v) offset pair per BPM is expected (shape {(nb, 2)}), "
                    f"got {np.shape(value)}"
                )
        for b, offset in zip(self.__bpms, values, strict=True):
            b.offset.set(offset)

    def set_and_wait(self, value: np.ndarray):
        """
        Set the BPM offsets and wait for convergence.

        Parameters
        ----------
        value : np.ndarray
            Requested offsets.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str | list[list[str]]:
        """
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().

        Returns
        -------
        str or list[list[str]]
            Unit label, or one per value (shaped like get()) if they differ.
        """
        return common_unit([per_value_units(b.offset.unit(), 2) for b in self.__bpms])

    def control_system_unit(self) -> str | list[list[str | None]] | None:
        """Return the control-system unit for this quantity."""
        return common_unit([per_value_units(b.offset.control_system_unit(), 2) for b in self.__bpms])


class RWBPMTilt(ReadWriteFloatArray):
    """
    Read/write access to the tilt of a list of BPMs.

    Parameters
    ----------
    name : str
        Name of the tilt accessor
    bpms : list[pyaml.diagnostics.bpm.BPM]
        List of BPM objects to access

    Methods
    -------
    get()
        Get the BPM tilts.
    set(value)
        Set the BPM tilts.
    set_and_wait(value)
        Set the BPM tilts and wait for convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    control_system_unit()
        Return the control-system unit for this quantity.
    """

    def __init__(self, name: str, bpms: list[BPM]):
        """
        Initialize the RWBPMTilt.
        """
        self.__bpms = bpms
        self.__name = name

    def get(self) -> np.ndarray:
        """
        Get the BPM tilts.

        Returns
        -------
        np.ndarray
            Tilt of each BPM
        """
        return np.array([b.tilt.get() for b in self.__bpms], dtype=float)

    def set(self, value: np.ndarray):
        """
        Set the BPM tilts.

        Parameters
        ----------
        value : np.ndarray
            Tilt of each BPM, ordered like the array. A scalar is written to every BPM.

        Raises
        ------
        PyAMLException
            If ``value`` is neither a scalar nor one value per BPM. Nothing is written.
        """
        nb = len(self.__bpms)
        if np.ndim(value) == 0:
            values = np.full(nb, float(value))
        else:
            values = np.asarray(value, dtype=float)
            if values.shape != (nb,):
                raise PyAMLException(
                    f"BPMArray {self.__name} : one tilt per BPM is expected ({nb} values), got {np.shape(value)}"
                )
        for b, tilt in zip(self.__bpms, values, strict=True):
            b.tilt.set(float(tilt))

    def set_and_wait(self, value: np.ndarray):
        """
        Set the BPM tilts and wait for convergence.

        Parameters
        ----------
        value : np.ndarray
            Requested tilts.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str | list[str]:
        """
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().

        Returns
        -------
        str or list[str]
            Unit label, or one per value if they differ.
        """
        return common_unit([b.tilt.unit() for b in self.__bpms])

    def control_system_unit(self) -> str | list[str | None] | None:
        """Return the control-system unit for this quantity."""
        return common_unit([b.tilt.control_system_unit() for b in self.__bpms])


class BPMArray(ElementArray):
    """
    Class that implements access to a BPM array.

    Parameters
    ----------
    arrayName : str
        Array name
    bpms : list[pyaml.diagnostics.bpm.BPM]
        BPM list, all elements must be attached to the same instance of
        either a (:py:class:`~pyaml.lattice.simulator.Simulator`
        or a :py:class:`~pyaml.control.controlsystem.ControlSystem`).
    use_aggregator : bool
        Use aggregator to increase performance by using parallel
        access to underlying devices.

    Attributes
    ----------
    position
        Returns position of each bpm of this array
    h
        Returns horizontal position of each bpm of this array
    v
        Returns vertical position of each bpm of this array
    offset
        Returns horizontal and vertical offset of each bpm of this array
    tilt
        Returns tilt of each bpm of this array

    Examples
    --------

    An array can be retrieved from the configuration as in the following
    example:

    .. code-block:: python

        >>> sr = Accelerator.load("acc.yaml")                 # Load the accelerator
        >>> bpms = sr.design.diagnostic.bpm.get_array("BPM")  # Retrieve BPM array
        >>> orbit = bpms.position.get()                       # Get the orbit

    or can be created by code using :py:class:`pyaml.arrays.bpm.BPM`.
    """

    def __init__(self, arrayName: str, bpms: list[BPM], use_aggregator=True):
        """
        Initialize the BPMArray.
        """
        super().__init__(arrayName, bpms, use_aggregator)

        self.__hvpos = RWBPMPosition(arrayName, bpms)
        self.__hpos = RWBPMSinglePosition(arrayName, bpms, 0)
        self.__vpos = RWBPMSinglePosition(arrayName, bpms, 1)
        self.__offset = RWBPMOffset(arrayName, bpms)
        self.__tilt = RWBPMTilt(arrayName, bpms)

        if use_aggregator and len(bpms) > 0:
            aggs = self.get_peer().create_bpm_aggregators(bpms)
            self.__hvpos.set_aggregator(aggs[0])
            self.__hpos.set_aggregator(aggs[1])
            self.__vpos.set_aggregator(aggs[2])

    @property
    def position(self) -> RWBPMPosition:
        """
        Returns position of each bpm of this array
        """
        return self.__hvpos

    @property
    def h(self) -> RWBPMSinglePosition:
        """
        Returns horizontal position of each bpm of this array
        """
        return self.__hpos

    @property
    def v(self) -> RWBPMSinglePosition:
        """
        Returns vertical position of each bpm of this array
        """
        return self.__vpos

    @property
    def offset(self) -> RWBPMOffset:
        """
        Returns horizontal and vertical offset of each bpm of this array
        """
        return self.__offset

    @property
    def tilt(self) -> RWBPMTilt:
        """
        Returns tilt of each bpm of this array
        """
        return self.__tilt
