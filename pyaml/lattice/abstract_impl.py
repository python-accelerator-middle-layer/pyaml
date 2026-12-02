"""
Read/write interfaces for simulated lattice elements.

This module adapts Accelerator Toolbox lattice elements to PyAML accessors for
magnet strengths, hardware values, BPM readings, RF parameters, and tune data.

For ``PolynomB[0]``, integrated strength is
``sign * coefficient * effective_length + BendingAngle``. The bending angle is
outside the sign conversion and defaults to zero when absent. Writes subtract
the total bending angle before distributing the residual polynomial strength;
they never change the lattice elements' bending angles.
"""

from collections.abc import Callable, Mapping

import at
import numpy as np
from numpy.typing import NDArray
from scipy.constants import speed_of_light

from ..common import abstract
from ..common.abstract_aggregator import ScalarAggregator
from ..common.abstract_impl import RInsertionDeviceModelPoint
from ..common.exception import PyAMLException
from ..common.units import SI_ANGLE, SI_FREQUENCY, SI_POSITION, SI_TUNE, SI_VOLTAGE, common_unit
from ..magnet.model import MagnetModel
from .polynom_info import PolynomInfo

# TODO handle serialized magnets for magnet array

# ------------------------------------------------------------------------------


class InsertionDeviceWorkingPoints:
    """Select named kickmaps and coordinate references for one simulator holder."""

    _tracking_fields = (
        "ActiveKickmap",
        "Filename_in",
        "Normalization_energy",
        "Nslice",
        "Length",
        "xtable",
        "ytable",
        "xkick",
        "ykick",
        "xkick1",
        "ykick1",
        "PassMethod",
        "_enable_passmethod",
    )

    def __init__(
        self,
        name: str,
        kickmaps: list[at.InsertionDeviceKickMap],
        points: Mapping[str, RInsertionDeviceModelPoint],
    ):
        self._name = name
        self._kickmaps = tuple(kickmaps)
        self._points = dict(points)
        for element in self._kickmaps:
            if not callable(getattr(element, "use_kickmap", None)) or not callable(getattr(element, "list_kickmaps", None)):
                raise PyAMLException(f"{name}: named working points require pyAT's multi-kickmap API")
        active = {element.active_kickmap for element in self._kickmaps}
        if len(active) != 1:
            raise PyAMLException(f"{name}: inconsistent active kickmap keys")
        key = active.pop()
        if key is None or key not in self._points:
            raise PyAMLException(f"{name}: active kickmap must match a configured working point")
        for point in self._points:
            self._validate(point)
        self.active = key

    @property
    def point(self) -> RInsertionDeviceModelPoint:
        return self._points[self.active]

    @property
    def maps(self) -> tuple[str | None, ...]:
        return tuple(getattr(element, "Filename_in", None) for element in self._kickmaps)

    def _validate(self, name: str) -> None:
        if not isinstance(name, str) or name not in self._points:
            raise PyAMLException(f"{self._name}: unknown working point {name!r}")
        for element in self._kickmaps:
            if name not in element.list_kickmaps():
                raise PyAMLException(f"{self._name}: kickmap {name!r} is missing from a linked segment")
            candidate = element.deepcopy()
            candidate.use_kickmap(name)
            if candidate.Length != element.Length:
                raise PyAMLException(f"{self._name}: working point {name!r} changes a segment length")

    def use(self, name: str) -> None:
        self._validate(name)
        snapshots = [
            {field: vars(element)[field] for field in self._tracking_fields if field in vars(element)}
            for element in self._kickmaps
        ]
        try:
            for element in self._kickmaps:
                element.use_kickmap(name)
        except Exception as error:
            failures = []
            for element, snapshot in zip(self._kickmaps, snapshots, strict=True):
                try:
                    # Restore tracking data directly: the failing native method cannot be relied on for rollback.
                    for field in self._tracking_fields:
                        vars(element).pop(field, None)
                    vars(element).update(snapshot)
                except Exception as restoration_error:
                    failures.append(restoration_error)
            if failures:
                raise ExceptionGroup(f"{self._name}: working-point restoration failed", [error, *failures]) from error
            raise
        self.active = name


class RWInsertionDeviceControlVariable(abstract.ReadWriteFloatScalar):
    """Expose the shared control-variable interface while rejecting model writes."""

    def __init__(self, name: str, value: float | Callable[[], float], unit: str):
        self._name = name
        self._value = value
        self._unit = unit

    def get(self) -> float:
        return self._value() if callable(self._value) else self._value

    def readback(self) -> float:
        """Return the model reference, not a hardware readback."""
        return self.get()

    def unit(self) -> str:
        return self._unit

    def get_range(self) -> list[float]:
        value = self.get()
        return [value, value]

    def set(self, value: float) -> None:
        raise PyAMLException(f"{self._name}: fixed model operating point does not support writes ({value!r})")

    def set_and_wait(self, value: float) -> None:
        self.set(value)


class RWInsertionDeviceMode(abstract.RWInsertionDeviceMode):
    """Expose the fixed reference mode through the shared mode interface."""

    def __init__(self, name: str, mode: str | Callable[[], str]):
        self._name = name
        self._mode = mode

    def get(self) -> str:
        return self._mode() if callable(self._mode) else self._mode

    def set(self, value: str) -> None:
        if value != self.get():
            raise PyAMLException(f"{self._name}: fixed model operating point does not support mode {value!r}")


class RWInsertionDeviceEnabled(abstract.RWBooleanScalar):
    """Toggle kickmap tracking and retain pyAML's logical enabled state."""

    def __init__(self, name: str, kickmaps: list[at.InsertionDeviceKickMap]):
        self._name = name
        self._kickmaps = tuple(kickmaps)
        states = {element.PassMethod not in ("DriftPass", "IdentityPass") for element in self._kickmaps}
        if len(states) != 1:
            raise PyAMLException(f"{self._name}: inconsistent kickmap enabled states")
        self._enabled = states.pop()

    def get(self) -> bool:
        return self._enabled

    def set(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise PyAMLException(f"{self._name}: expected a boolean enabled state, got {value!r}")
        for element in self._kickmaps:
            if value:
                element.enable()
            else:
                element.disable()
        self._enabled = value


class RWBooleanScalar(abstract.RWBooleanScalar):
    """Maintain an initially disabled boolean state independent of the lattice."""

    def __init__(self, name: str):
        self._name = name
        self._enabled = False

    def get(self) -> bool:
        """Return the simulated boolean state."""
        return self._enabled

    def set(self, value: bool) -> None:
        """Store a boolean without accessing the lattice."""
        if not isinstance(value, bool):
            raise PyAMLException(f"{self._name}: expected a boolean flag, got {value!r}")
        self._enabled = value


def _effective_lengths(elements: list[at.Element]) -> list[float]:
    """
    Return the lengths used to convert between integrated strengths and polynom coefficients.

    AT convention is followed: a zero-length (thin) element stores the *integrated* strength in
    ``PolynomA``/``PolynomB``, so it behaves as a unit-length element for the conversion. When every element of the
    group is thin, each one is given a unit length, so that the integrated strength is shared equally between the
    slices. Otherwise the real lengths are used and any thin slice of the group is left untouched.
    """
    lengths = [float(e.Length) for e in elements]
    if all(L == 0.0 for L in lengths):
        return [1.0] * len(lengths)
    return lengths


def _bending_angle(element: at.Element, polynom: str, index: int) -> float:
    """Return one element's current bend offset for the horizontal dipole component."""
    if polynom == "PolynomB" and index == 0:
        return getattr(element, "BendingAngle", 0.0)
    return 0.0


class RWHardwareScalar(abstract.ReadWriteFloatScalar):
    """
    Provide read/write access to a simulated magnet in hardware units.

    Hardware values are converted through the associated magnet model while
    the underlying lattice polynomial is updated on writes.

    Parameters
    ----------
    elements : list[at.Element]
        Accelerator Toolbox elements making up the magnet; their contributions are summed.
    poly : PolynomInfo
        Polynomial component driven by this accessor: the ``PolynomA``/``PolynomB`` attribute name, its multipole
        index and the sign convention.
    model : MagnetModel
        Magnet model used to convert between physical strength and hardware value.

    Methods
    -------
    get_length()
        Return the total length of the lattice elements.
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    get_model()
        Return the associated magnet model.
    """

    def __init__(self, elements: list[at.Element], poly: PolynomInfo, model: MagnetModel):
        """
        Initialize the RWHardwareScalar.
        """
        self._model = model
        self._elements = elements
        self._poly = [e.__getattribute__(poly.attName) for e in elements]
        self._sign = poly.sign
        self._polyIdx = poly.index
        self._polyName = poly.attName
        self._is_thin = all(e.Length == 0 for e in elements)
        self._lengths = _effective_lengths(elements)
        self._length: float = sum(self._lengths)

    def get_length(self) -> float:
        """Return the total effective length of the lattice elements (1.0 per element when they are all thin)."""
        return self._length

    def is_thin(self) -> bool:
        """Return True when every lattice element of this magnet has zero length."""
        return self._is_thin

    def get(self) -> float:
        """Return the current value."""
        s = sum(_bending_angle(e, self._polyName, self._polyIdx) for e in self._elements)
        for idx, _ in enumerate(self._elements):
            s += self._poly[idx][self._polyIdx] * self._sign * self._lengths[idx]
        return self._model.compute_hardware_values([s])[0]

    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Hardware value to apply, in the unit reported by the magnet model.
        """
        s = self._model.compute_strengths([value])[0]
        s -= sum(_bending_angle(e, self._polyName, self._polyIdx) for e in self._elements)
        for idx, _ in enumerate(self._elements):
            self._poly[idx][self._polyIdx] = s / (self._length * self._sign)

    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Hardware value to apply, in the unit reported by the magnet model.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return self._model.get_hardware_units()[0]

    def get_model(self) -> MagnetModel:
        """Return the associated magnet model."""
        return self._model


# ------------------------------------------------------------------------------


class RWStrengthScalar(abstract.ReadWriteFloatScalar):
    """
    Provide read/write access to a simulated magnet strength.

    The accessor aggregates the selected lattice polynomial over all mapped
    elements and distributes writes across those elements.

    Parameters
    ----------
    elements : list[at.Element]
        Accelerator Toolbox elements making up the magnet; their contributions are summed.
    poly : PolynomInfo
        Polynomial component driven by this accessor: the ``PolynomA``/``PolynomB`` attribute name, its multipole
        index and the sign convention.
    model : MagnetModel
        Magnet model used to convert between physical strength and hardware value.

    Methods
    -------
    get_element_length()
        Return the total length of the represented element.
    get(polynom=None, polyidx=None)
        Return the current value.
    set(value, polynom=None, polyidx=None)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    get_model()
        Return the associated magnet model.
    """

    def __init__(self, elements: list[at.Element], poly: PolynomInfo, model: MagnetModel):
        """
        Initialize the RWStrengthScalar.
        """
        self._model = model
        self._elements = elements
        self._poly = [e.__getattribute__(poly.attName) for e in elements]
        self._sign = poly.sign
        self._polyIdx = poly.index
        self._polyName = poly.attName
        self._lengths = _effective_lengths(elements)
        self._length: float = sum(self._lengths)

    def get_element_length(self) -> float:
        """Return the total length of the represented element."""
        return self._length

    # Gets the value
    def get(self, polynom: str = None, polyidx: int = None) -> float:
        """
        Return the current value.

        Parameters
        ----------
        polynom : str
            Lattice polynomial to address, ``"PolynomA"`` or ``"PolynomB"``. Defaults to the component configured for
            this accessor.
        polyidx : int
            Multipole index within ``polynom``. Only used when ``polynom`` is given.

        Returns
        -------
        float
            Integrated strength summed over the lattice elements.
        """
        if polynom is None:
            pIdx = self._polyIdx
            poly = self._poly
            polynom = self._polyName
        else:
            # Override strength access
            pIdx = polyidx
            poly = [e.__getattribute__(polynom) for e in self._elements]

        s = sum(_bending_angle(e, polynom, pIdx) for e in self._elements)
        for idx, _ in enumerate(self._elements):
            s += poly[idx][pIdx] * self._sign * self._lengths[idx]
        return s

    # Sets the value
    def set(self, value: float, polynom: str = None, polyidx: int = None):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Integrated strength to apply, distributed over the lattice elements.
        polynom : str
            Lattice polynomial to address, ``"PolynomA"`` or ``"PolynomB"``. Defaults to the component configured for
            this accessor.
        polyidx : int
            Multipole index within ``polynom``. Only used when ``polynom`` is given.
        """
        if polynom is None:
            pIdx = self._polyIdx
            poly = self._poly
            polynom = self._polyName
        else:
            # Override strength access
            pIdx = polyidx
            poly = [e.__getattribute__(polynom) for e in self._elements]

        value -= sum(_bending_angle(e, polynom, pIdx) for e in self._elements)
        for idx, _ in enumerate(self._elements):
            poly[idx][pIdx] = value / (self._length * self._sign)

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Integrated strength to apply, distributed over the lattice elements.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return self._model.get_strength_units()[0]

    # ------------------------------------------------------------------------------
    def get_model(self) -> MagnetModel:
        """Return the associated magnet model."""
        return self._model


# ------------------------------------------------------------------------------


class RWSerializedHardware(abstract.ReadWriteFloatScalar):
    """
    Hardware value of one magnet of a serialized group.

    All the magnets of the group share one power supply: writing the hardware
    value of one magnet writes it to every magnet of the group.

    Parameters
    ----------
    elements : list[RWHardwareScalar]
        Hardware accessors of the magnets sharing the serialized power supply.
    element_index : int
        Index of the magnet this accessor represents within the serialized group.

    Methods
    -------
    index()
        Return the position of the magnet in the serialized group.
    get()
        Return the current value.
    set(value)
        Set the current value of the whole serialized group.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    get_model()
        Return the submodel of the magnet.
    set_magnet_rigidity(brho)
        Set the magnetic rigidity used for conversion.
    """

    def __init__(self, elements: list[RWHardwareScalar], element_index: int):
        """
        Initialize the RWSerializedHardware.
        """
        self.__elements = elements
        self.__element_index = element_index

    def index(self) -> int:
        """Return the position of the magnet in the serialized group."""
        return self.__element_index

    # Gets the value
    def get(self) -> float:
        """Return the current value."""
        return self.__elements[self.__element_index].get()

    # Sets the value
    def set(self, value: float):
        """
        Set the current value of the whole serialized group.

        Parameters
        ----------
        value : float
            Hardware value to apply to the whole serialized group.
        """
        [element.set(value) for element in self.__elements]

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Hardware value to apply to the whole serialized group.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return self.__elements[self.__element_index].unit()

    def get_model(self) -> MagnetModel:
        """Return the submodel of the magnet."""
        return self.__elements[self.__element_index].get_model()

    def set_magnet_rigidity(self, brho: np.double):
        """
        Set the magnetic rigidity used for conversion.

        Parameters
        ----------
        brho : np.double
            Magnetic rigidity in tesla metres, used to convert strengths to hardware values.
        """
        [element.get_model().set_magnet_rigidity(brho) for element in self.__elements]


class RWSerializedStrength(abstract.ReadWriteFloatScalar):
    """
    Strength of one magnet of a serialized group.

    All the magnets of the group share one power supply. Writing the strength
    ``x`` of magnet ``i`` sets the shared hardware value ``I`` solving
    ``f_i(I) = x``, and the other magnets follow as ``f_j(I)``. With the model of
    the series, the solution starts from the present hardware value, so that the
    power supply does not move when it already gives ``x`` (for example on a
    plateau of the excitation curve).

    Parameters
    ----------
    elements_strength : list[RWStrengthScalar]
        Strength accessors of the magnets sharing the serialized power supply.
    elements_hardware : list[RWHardwareScalar]
        Hardware accessors of the same magnets, used to apply the shared setpoint.
    element_index : int
        Index of the magnet this accessor represents within the serialized group.
    series_model : MagnetModel, optional
        Model of the series, used to convert the strength of the magnet to the shared hardware value. If omitted, the
        submodel of the magnet is inverted.

    Methods
    -------
    index()
        Return the position of the magnet in the serialized group.
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    set_magnet_rigidity(brho)
        Set the magnetic rigidity used for conversion.
    """

    def __init__(
        self,
        elements_strength: list[RWStrengthScalar],
        elements_hardware: list[RWHardwareScalar],
        element_index: int,
        series_model: MagnetModel | None = None,
    ):
        """
        Initialize the RWSerializedStrength.
        """
        self.__element = elements_strength[element_index]
        self.__elements_hardware = elements_hardware
        self.__element_index = element_index
        self.__series_model = series_model

    def index(self) -> int:
        """Return the position of the magnet in the serialized group."""
        return self.__element_index

    # Gets the value
    def get(self) -> float:
        """Return the current value."""
        return self.__element.get()

    # Sets the value
    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Strength to apply to the magnet, converted to the shared hardware setpoint.
        """
        hardware = self.__elements_hardware[self.__element_index]
        if self.__series_model is None:
            hardware_value = hardware.get_model().compute_hardware_values([value])[0]
        else:
            current_hardware = np.array([hardware.get()])
            hardware_value = self.__series_model.compute_hardware_values_partial(
                current_hardware, {self.__element_index: value}
            )[0]
        [element.set(hardware_value) for element in self.__elements_hardware]

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Strength to apply to the magnet, converted to the shared hardware setpoint.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return self.__element.unit()

    def set_magnet_rigidity(self, brho: np.double):
        """
        Set the magnetic rigidity used for conversion.

        Parameters
        ----------
        brho : np.double
            Magnetic rigidity in tesla metres, used to convert strengths to hardware values.
        """
        pass


class RWHardwareArray(abstract.ReadWriteFloatArray):
    """
    Class providing read write access to a magnet of a simulator in hardware units.
    Hardware units are converted from strengths using the magnet model

    Parameters
    ----------
    elements : list[at.Element]
        Accelerator Toolbox elements of every magnet in the array.
    poly : list[PolynomInfo]
        Polynomial component for each magnet, giving the ``PolynomA``/``PolynomB`` attribute name, multipole index
        and sign convention.
    model : MagnetModel
        Magnet model used to convert between physical strength and hardware value.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, elements: list[at.Element], poly: list[PolynomInfo], model: MagnetModel):
        """
        Initialize the RWHardwareArray.
        """
        self.__elements = elements
        self.__poly = []
        self.__polyIdx = []
        self.__polyName = []
        self.__sign = []
        self.__model = model
        self.__length = _effective_lengths(elements[:1])[0]
        for p in poly:
            self.__poly.append(elements[0].__getattribute__(p.attName))
            self.__polyIdx.append(p.index)
            self.__polyName.append(p.attName)
            self.__sign.append(p.sign)

    # Gets the value
    def get(self) -> np.array:
        """Return the current value."""
        nbStrength = len(self.__poly)
        s = np.zeros(nbStrength)
        for i in range(nbStrength):
            s[i] = self.__poly[i][self.__polyIdx[i]] * self.__sign[i] * self.__length
            s[i] += _bending_angle(self.__elements[0], self.__polyName[i], self.__polyIdx[i])
        return self.__model.compute_hardware_values(s)

    # Sets the value
    def set(self, value: np.array):
        """
        Set the current value.

        Parameters
        ----------
        value : np.array
            Hardware values to apply, one per magnet and ordered like the array.
        """
        nbStrength = len(self.__poly)
        s = self.__model.compute_strengths(value)
        for i in range(nbStrength):
            offset = _bending_angle(self.__elements[0], self.__polyName[i], self.__polyIdx[i])
            self.__poly[i][self.__polyIdx[i]] = (s[i] - offset) / (self.__length * self.__sign[i])

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: np.array):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : np.array
            Hardware values to apply, one per magnet and ordered like the array.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str | list[str]:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return common_unit(self.__model.get_hardware_units())


# ------------------------------------------------------------------------------


class RWStrengthArray(abstract.ReadWriteFloatArray):
    """
    Class providing read write access to a strength (array) of a simulator

    Parameters
    ----------
    elements : list[at.Element]
        Accelerator Toolbox elements of every magnet in the array.
    poly : list[PolynomInfo]
        Polynomial component for each magnet, giving the ``PolynomA``/``PolynomB`` attribute name, multipole index
        and sign convention.
    model : MagnetModel
        Magnet model used to convert between physical strength and hardware value.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, elements: list[at.Element], poly: list[PolynomInfo], model: MagnetModel):
        """
        Initialize the RWStrengthArray.
        """
        self.__elements = elements
        self.__poly = []
        self.__polyIdx = []
        self.__polyName = []
        self.__sign = []
        self.__model = model
        self.__length = _effective_lengths(elements[:1])[0]
        for p in poly:
            self.__poly.append(elements[0].__getattribute__(p.attName))
            self.__polyIdx.append(p.index)
            self.__polyName.append(p.attName)
            self.__sign.append(p.sign)

    # Gets the value
    def get(self) -> np.array:
        """Return the current value."""
        nbStrength = len(self.__poly)
        s = np.zeros(nbStrength)
        for i in range(nbStrength):
            s[i] = self.__poly[i][self.__polyIdx[i]] * self.__sign[i] * self.__length
            s[i] += _bending_angle(self.__elements[0], self.__polyName[i], self.__polyIdx[i])
        return s

    # Sets the value
    def set(self, value: np.array):
        """
        Set the current value.

        Parameters
        ----------
        value : np.array
            Integrated strengths to apply, one per magnet and ordered like the array.
        """
        nbStrength = len(self.__poly)
        for i in range(nbStrength):
            offset = _bending_angle(self.__elements[0], self.__polyName[i], self.__polyIdx[i])
            self.__poly[i][self.__polyIdx[i]] = (value[i] - offset) / (self.__length * self.__sign[i])

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: np.array):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : np.array
            Integrated strengths to apply, one per magnet and ordered like the array.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str | list[str]:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return common_unit(self.__model.get_strength_units())


# ------------------------------------------------------------------------------


class BPMScalarAggregator(ScalarAggregator):
    """
    BPM simulator aggregator

    Parameters
    ----------
    ring : at.Lattice
        Lattice used to resolve element positions into reference points.

    Methods
    -------
    add_elem(elem)
        Add a lattice element to the aggregate.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    get()
        Return the current value.
    readback()
        Return the current readback value.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, ring: at.Lattice, twiss_in: dict):
        """
        Initialize the BPMScalarAggregator.
        """
        self._lattice = ring
        self._refpts = []
        self._matrices = []
        self._twiss_in = twiss_in

    def add_elem(self, elem: at.Element):
        """
        Add a lattice element to the aggregate.

        Parameters
        ----------
        elem : at.Element
            BPM lattice element to append to the aggregate.
        """
        self._refpts.append(self._lattice.index(elem))
        self._matrices.append(elem._transform)

    def set(self, value: NDArray[np.float64]):
        """
        Set the current value.

        Parameters
        ----------
        value : NDArray[np.float64]
            Ignored. BPM readings derive from the closed orbit and cannot be written.
        """
        pass

    def set_and_wait(self, value: NDArray[np.float64]):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : NDArray[np.float64]
            Ignored. BPM readings derive from the closed orbit and cannot be written.
        """
        pass

    def get(self) -> np.array:
        """Return the current value."""
        return self._transform().flatten()

    def readback(self) -> np.array:
        """Return the current readback value."""
        return self.get()

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_POSITION

    def _transform(self) -> np.array:
        """Transform the configured value for the lattice interface."""
        if self._twiss_in is None:
            _, orbit = at.find_orbit(self._lattice, refpts=self._refpts)
            pts = orbit[:, [0, 2]]  # Extract x,y
        else:
            _, _, elemdata = at.get_optics(self._lattice, refpts=self._refpts, twiss_in=self._twiss_in)
            pts = [e.closed_orbit[[0, 2]] for e in elemdata]

        ones = np.ones(len(self._refpts))
        # Transfom BPM coordinates (offset and tilt)
        # Batch matrices multiplication (homogeneous coordinates)
        return np.matmul(self._matrices, np.column_stack([pts, ones])[:, :, None]).squeeze(-1)


# ------------------------------------------------------------------------------


class BPMHScalarAggregator(BPMScalarAggregator):
    """
    Horizontal BPM simulator aggregator

    Methods
    -------
    get()
        Return the current value.
    """

    def get(self) -> np.array:
        """Return the current value."""
        return self._transform()[:, 0]


# ------------------------------------------------------------------------------


class BPMVScalarAggregator(BPMScalarAggregator):
    """
    Vertical BPM simulator aggregator

    Methods
    -------
    get()
        Return the current value.
    """

    def get(self) -> np.array:
        """Return the current value."""
        return self._transform()[:, 1]


# ------------------------------------------------------------------------------


def update_bpm_transform_matrix(element: at.Element):
    # BPM transformation matrix (homogeneous coordinates)
    """
    Update the coordinate transform for a beam-position monitor.

    The transform combines the BPM element's horizontal and vertical offsets
    with its tilt, allowing measured positions to be expressed in the BPM
    coordinate system.

    Parameters
    ----------
    element : at.Element
        BPM lattice element with ``Offset`` and ``Tilt`` attributes. The
        resulting matrix is stored on the element as ``_transform``.
    """
    tx = element.Offset[0]
    ty = element.Offset[1]
    cos_theta = np.cos(element.Tilt)
    sin_theta = np.sin(element.Tilt)
    if not hasattr(element, "_transform"):
        element._transform = np.empty((2, 3))
    element._transform[:, :] = [[cos_theta, -sin_theta, tx], [sin_theta, cos_theta, ty]]


class RBpmArray(abstract.ReadFloatArray):
    """
    Class providing read access to a BPM position (array) of a simulator.
    Position in pyAT is calculated using find_orbit function, which returns the
    orbit at a specified index. The position is then extracted from the orbit
    array as the first two elements (x, y).

    Parameters
    ----------
    element : at.Element
        BPM lattice element whose position is read.
    lattice : at.Lattice
        Lattice on which the closed orbit is computed.

    Methods
    -------
    get()
        Return the current value.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get().
    """

    def __init__(self, element: at.Element, lattice: at.Lattice, twiss_in: dict):
        """
        Initialize the RBpmArray.
        """
        self._element = element
        self._lattice = lattice
        self._twiss_in = twiss_in

    # Gets the value
    def get(self) -> np.array:
        """Return the current value."""
        index = self._lattice.index(self._element)
        if self._twiss_in is None:
            _, orbit = at.find_orbit(self._lattice, refpts=index)
            pts = orbit[0, [0, 2]]
        else:
            _, _, elemdata = at.get_optics(self._lattice, refpts=index, twiss_in=self._twiss_in)
            pts = elemdata[0].closed_orbit[[0, 2]]
        # Transfom BPM coordinates (offset and tilt)
        return np.dot(self._element._transform, np.hstack([pts, 1]))  # Use homogeneous coordinates

    # Gets the unit of the value
    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get()."""
        return SI_POSITION


# ------------------------------------------------------------------------------


class RWBpmOffsetArray(abstract.ReadWriteFloatArray):
    """
    Class providing read write access to a BPM offset (array) of a simulator.
    Offset in pyAT is defined in Offset attribute as a 2-element array.

    Parameters
    ----------
    element : at.Element
        BPM lattice element whose ``Offset`` attribute is accessed.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, element: at.Element):
        """
        Initialize the RWBpmOffsetArray.
        """
        self._element = element

    # Gets the value
    def get(self) -> np.array:
        """Return the current value."""
        return self._element.Offset

    # Sets the value
    def set(self, value: np.array):
        """
        Set the current value.

        Parameters
        ----------
        value : np.array
            Two-element array with the horizontal and vertical offsets, in metres.
        """
        self._element.Offset = value
        update_bpm_transform_matrix(self._element)

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: np.array):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : np.array
            Two-element array with the horizontal and vertical offsets, in metres.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_POSITION


# ------------------------------------------------------------------------------


class RWBpmTiltScalar(abstract.ReadWriteFloatScalar):
    """
    Provide read/write access to a simulated BPM tilt.

    The value is read from and written to the Accelerator Toolbox ``Tilt``
    attribute. Writing the tilt also refreshes the BPM coordinate transform.

    Parameters
    ----------
    element : at.Element
        BPM lattice element whose ``Tilt`` attribute is accessed.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, element: at.Element):
        """
        Initialize a BPM-tilt accessor.
        """
        self._element = element

    # Gets the value
    def get(self) -> float:
        """Return the current value."""
        return self._element.Tilt

    # Sets the value
    def set(
        self,
        value: float,
    ):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Tilt angle to apply, in radians.
        """
        self._element.Tilt = value
        update_bpm_transform_matrix(self._element)

    # Sets the value and wait that the read value reach the setpoint
    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Tilt angle to apply, in radians.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    # Gets the unit of the value
    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_ANGLE


# ------------------------------------------------------------------------------


class RWRFVoltageScalar(abstract.ReadWriteFloatScalar):
    """
    Class providing read write access to a cavity voltage
    of a simulator for a given RF trasnmitter.

    Parameters
    ----------
    elements : list[at.Element]
        RF cavity elements sharing this voltage setpoint.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, elements: list[at.Element]):
        """
        Initialize the RWRFVoltageScalar.
        """
        self.__elements = elements

    def get(self) -> float:
        """Return the current value."""
        sum = 0
        for _idx, e in enumerate(self.__elements):
            sum += e.Voltage
        return sum

    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Cavity voltage to apply, in volts.
        """
        v = value / len(self.__elements)
        for e in self.__elements:
            e.Voltage = v

    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Cavity voltage to apply, in volts.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_VOLTAGE


# ------------------------------------------------------------------------------


class RWRFPhaseScalar(abstract.ReadWriteFloatScalar):
    """
    Provide read/write access to the phase of simulated RF cavities.

    Accelerator Toolbox represents the phase through each cavity's
    ``TimeLag`` attribute. This accessor uses the first cavity's frequency and
    keeps the phase synchronized across all cavities in the transmitter.

    Parameters
    ----------
    elements : list[at.Element]
        RF cavity elements sharing the transmitter phase.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, elements: list[at.Element]):
        """
        Initialize an RF-cavity phase accessor.
        """
        self.__elements = elements

    def get(self) -> float:
        # Assume that all cavities of this transmitter
        # have the same Time Lag and Frequency
        """Return the current value."""
        wavelength = speed_of_light / self.__elements[0].Frequency
        return (wavelength / self.__elements[0].TimeLag) * 2.0 * np.pi

    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Cavity phase to apply, in radians.
        """
        wavelength = speed_of_light / self.__elements[0].Frequency
        for e in self.__elements:
            e.TimeLag = wavelength * value / (2.0 * np.pi)

    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Cavity phase to apply, in radians.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_ANGLE


# ------------------------------------------------------------------------------


class RWRFFrequencyScalar(abstract.ReadWriteFloatScalar):
    """
    Class providing read write access to RF frequency of a simulator.

    Parameters
    ----------
    elements : list[at.Element]
        RF cavity elements driven by this frequency setpoint.
    harmonics : list[float]
        Multiplier applied to the requested frequency for each cavity.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, elements: list[at.Element], harmonics: list[float]):
        """
        Initialize the RWRFFrequencyScalar.
        """
        self.__elements = elements
        self.__harm = harmonics

    def get(self) -> float:
        # Serialized cavity has the same frequency
        """Return the current value."""
        return self.__elements[0].Frequency

    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Fundamental RF frequency to apply, in hertz.
        """
        for idx, e in enumerate(self.__elements):
            e.Frequency = value * self.__harm[idx]

    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Frequency setpoint. Not implemented by the simulator.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_FREQUENCY


# ------------------------------------------------------------------------------


class RWRFATFrequencyScalar(abstract.ReadWriteFloatScalar):
    """
    Provide read/write access to simulated RF frequency through AT methods.

    The accessor delegates frequency reads and writes to
    ``Lattice.get_rf_frequency`` and ``Lattice.set_rf_frequency``.

    Parameters
    ----------
    ring : at.Lattice
        Accelerator Toolbox lattice whose RF frequency is accessed.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, ring: at.Lattice):
        """
        Initialize an Accelerator Toolbox RF-frequency accessor.
        """
        self.__ring = ring

    def get(self) -> float:
        """Return the current value."""
        return self.__ring.get_rf_frequency()

    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            RF frequency to apply, in hertz.
        """
        self.__ring.set_rf_frequency(value)

    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            RF frequency to apply, in hertz.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_FREQUENCY


# ------------------------------------------------------------------------------


class RWRFATotalVoltageScalar(abstract.ReadWriteFloatScalar):
    """
    Provide read/write access to total simulated RF voltage.

    The accessor delegates to the Accelerator Toolbox lattice methods
    ``get_rf_voltage`` and ``set_rf_voltage``.

    Parameters
    ----------
    ring : at.Lattice
        Accelerator Toolbox lattice whose total RF voltage is accessed.

    Methods
    -------
    get()
        Return the current value.
    set(value)
        Set the current value.
    set_and_wait(value)
        Set the value and wait for readback convergence.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get() and expected by set().
    """

    def __init__(self, ring: at.Lattice):
        """
        Initialize an Accelerator Toolbox RF-voltage accessor.
        """
        self.__ring = ring

    def get(self) -> float:
        """Return the current value."""
        return self.__ring.get_rf_voltage()

    def set(self, value: float):
        """
        Set the current value.

        Parameters
        ----------
        value : float
            Total RF voltage to apply over the whole ring, in volts.
        """
        self.__ring.set_rf_voltage(value)

    def set_and_wait(self, value: float):
        """
        Set the value and wait for readback convergence.

        Parameters
        ----------
        value : float
            Total RF voltage to apply over the whole ring, in volts.

        Raises
        ------
        NotImplementedError
            Waiting for readback convergence is not implemented for this accessor.
        """
        raise NotImplementedError("Not implemented yet.")

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get() and expected by set()."""
        return SI_VOLTAGE


# ------------------------------------------------------------------------------


class RBetatronTuneArray(abstract.ReadFloatArray):
    """
    Class providing read-only access to the betatron tune of a ring.

    Parameters
    ----------
    ring : at.Lattice
        Accelerator Toolbox lattice whose betatron tunes are computed.

    Methods
    -------
    get()
        Return the current value.
    unit()
        Return the pyAML unit for this quantity, i.e. returned by get().
    """

    def __init__(self, ring: at.Lattice):
        """
        Initialize the RBetatronTuneArray.
        """
        self.__ring = ring

    def get(self) -> float:
        """Return the current value."""
        return self.__ring.get_tune()[:2]

    def unit(self) -> str:
        """Return the pyAML unit for this quantity, i.e. returned by get()."""
        return SI_TUNE


# ------------------------------------------------------------------------------
