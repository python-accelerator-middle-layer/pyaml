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

import at
import numpy as np
from numpy.typing import NDArray
from scipy.constants import speed_of_light

from ..common import abstract
from ..common.abstract_aggregator import ScalarAggregator
from ..common.exception import PyAMLException
from ..common.units import SI_ANGLE, SI_FREQUENCY, SI_POSITION, SI_TUNE, SI_VOLTAGE, common_unit
from ..magnet.model import MagnetModel
from .polynom_info import PolynomInfo

# TODO handle serialized magnets for magnet array

# ------------------------------------------------------------------------------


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


class RWStrengthTuple:
    """Control two contributions whose sum is written to one scalar strength.

    Parameters
    ----------
    total_accessor : abstract.ReadWriteFloatScalar
        Accessor for the total integrated strength. It owns the conversion to
        lattice coefficients, including signs, lengths, and bending angles.
    initial_main : float
        Initial main contribution in the underlying accessor's unit.
        Construction does not read or write the lattice.

    Notes
    -----
    Only the main contribution is stored. ``get()`` reads the total from the
    lattice and computes trim = total - main. Direct lattice changes are thus
    attributed to the trim contribution, leaving the main strength unchanged.

    A successful write stores the new main only after the underlying write
    returns. On failure the stored main is unchanged; any partial effects of a
    failing underlying accessor remain visible through the total readback.
    """

    def __init__(self, total_accessor: abstract.ReadWriteFloatScalar, initial_main: float):
        self._total_accessor = total_accessor
        self._main = initial_main

    def get(self) -> tuple[float, float]:
        """Return the stored main contribution and the trim derived from the lattice."""
        return self._main, self._total_accessor.get() - self._main

    def set(self, values: tuple[float, float]):
        """Write the sum of the supplied pair (main, trim), then store the main."""
        main, trim = values
        self._total_accessor.set(main + trim)
        self._main = main

    def unit(self) -> str:
        """Return the shared physical unit of both contributions."""
        return self._total_accessor.unit()

    def set_and_wait(self, values: tuple[float, float]):
        """Waiting for lattice strength convergence is not implemented."""
        raise NotImplementedError("Not implemented yet.")


# ------------------------------------------------------------------------------


class RWStrengthTrim(abstract.ReadWriteFloatScalar):
    """Expose the trim contribution of a simulated main/trim strength pair.

    Reads and writes address only the second contribution of ``strengths``.
    No current conversion is performed; the tuple writes the summed strength
    through its underlying lattice accessor.
    """

    def __init__(self, strengths: RWStrengthTuple):
        self._strengths = strengths

    def get(self) -> float:
        """Return the trim strength derived from the lattice."""
        return self._strengths.get()[1]

    def set(self, value: float):
        """Update the trim strength while preserving the main contribution."""
        main, _ = self._strengths.get()
        self._strengths.set((main, value))

    def unit(self) -> str:
        return self._strengths.unit()

    def set_and_wait(self, value: float):
        raise NotImplementedError("Not implemented yet.")


class RWStrengthMain(RWStrengthTrim):
    """Expose the main contribution of a simulated main/trim pair."""

    def get(self) -> float:
        return self._strengths.get()[0]

    def set(self, value: float):
        _, trim = self._strengths.get()
        self._strengths.set((value, trim))


class RWHardwareTrim(abstract.ReadWriteFloatScalar):
    """Expose physical trim current for a simulated main/trim strength pair.

    Parameters
    ----------
    strengths : RWStrengthTuple
        Main and incremental trim strengths sharing one lattice component.
    model : MagnetModel
        Single-magnet excitation model, including its inverse conversion.
    trim_factor : float
        Nonzero signed factor converting physical trim current to equivalent
        main-coil current. Defaults to 1.0.
    hardware_unit : str or None
        Trim supply unit, defaulting to the main member's hardware unit.

    Notes
    -----
    For excitation curve ``f``, readback is
    ``(inverse_f(main + trim) - inverse_f(main)) / trim_factor``.
    Writes preserve the main strength and set the trim contribution to
    ``f(inverse_f(main) + trim_factor * current) - main``.
    Like RWHardwareScalar, readback follows the model's inverse convention;
    currents are not independently retained for non-unique inverses.

    The family must preserve trim currents explicitly when changing the shared
    main supply: read the trim currents before updating the main contributions,
    then reapply them at the new operating point.
    """

    def __init__(
        self, strengths: RWStrengthTuple, model: MagnetModel, trim_factor: float = 1.0, hardware_unit: str | None = None
    ):
        if trim_factor == 0:
            raise ValueError("trim_factor must be nonzero")
        self._strengths = strengths
        self._model = model
        self._trim_factor = trim_factor
        self._hardware_unit = hardware_unit

    def get(self) -> float:
        main, trim = self._strengths.get()
        main_current = self._model.compute_hardware_values([main])[0]
        total_current = self._model.compute_hardware_values([main + trim])[0]
        return (total_current - main_current) / self._trim_factor

    def set(self, value: float):
        main, _ = self._strengths.get()
        main_current = self._model.compute_hardware_values([main])[0]
        total = self._model.compute_strengths([main_current + self._trim_factor * value])[0]
        self._strengths.set((main, total - main))

    def unit(self) -> str:
        return self._model.get_hardware_units()[0] if self._hardware_unit is None else self._hardware_unit

    def get_model(self) -> MagnetModel:
        return self._model

    def set_and_wait(self, value: float):
        raise NotImplementedError("Not implemented yet.")


class RWHardwareMainWithTrim(abstract.ReadWriteFloatScalar):
    """Convert main strength to current, preserving trim current on writes."""

    def __init__(self, strength: RWStrengthMain, trim_hardware: RWHardwareTrim, model: MagnetModel):
        self._strength = strength
        self._trim_hardware = trim_hardware
        self._model = model

    def get(self) -> float:
        return self._model.compute_hardware_values([self._strength.get()])[0]

    def set(self, value: float):
        trim_current = self._trim_hardware.get()
        self._strength.set(self._model.compute_strengths([value])[0])
        self._trim_hardware.set(trim_current)

    def unit(self) -> str:
        return self._model.get_hardware_units()[0]

    def get_model(self) -> MagnetModel:
        return self._model

    def set_and_wait(self, value: float):
        raise NotImplementedError("Not implemented yet.")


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
