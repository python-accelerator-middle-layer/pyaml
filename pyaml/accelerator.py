"""
Accelerator class
"""

import warnings

from .arrays.array import ArrayConfig
from .common.element import Element, __pyaml_repr__
from .common.exception import PyAMLConfigException, PyAMLException
from .common.holders.element_holder import ElementHolder
from .common.units import to_magnitude
from .configuration import ConfigurationManager, UnsupportedConfigurationRootError
from .configuration.factory import Factory
from .control.controlsystem import ControlSystem
from .lattice.simulator import Simulator
from .validation import DynamicValidation, SchemaValidator, register_schema
from .yellow_pages import YellowPages

# Define the main class name for this module
PYAMLCLASS = "Accelerator"


@register_schema
class Accelerator(DynamicValidation):
    """
    Top-level accelerator object.

    An Accelerator represents a complete accelerator model, including its
    machine-wide properties, devices, arrays, control systems, and simulators.
    It serves as the main entry point for loading, constructing, and interacting
    with an accelerator configuration.

    Parameters
    ----------
    facility : str
        Facility name.
    machine : str
        Accelerator name.
    energy : float
        Nominal accelerator energy.
    alphac : float, optional
        Momentum compaction factor.
    harmonic_number : int, optional
        Harmonic number.
    controls : list[ControlSystem], optional
        Control systems associated with the accelerator.
    simulators : list[Simulator], optional
        Simulators associated with the accelerator.
    arrays : list[ArrayConfig], optional
        Array configurations.
    devices : list[Element], optional
        Accelerator devices.
    data_folder : str, optional
        Path to the accelerator data directory.
    description : str, optional
        Human-readable description of the accelerator.

    Attributes
    ----------
    live
        Control system named ``live``, if one is configured.
    virtual
        Control system named ``virtual`` for the virtual accelerator (digital twin), if one is configured.
    design
        Simulator named ``design``, if one is configured.
    model
        Simulator named ``model``, if one is configured.
    errors
        Simulator named ``errors``, if one is configured.
    yellow_pages
        Discovery service over the arrays, tools and diagnostics of every mode.

    Methods
    -------
    set_energy(E)
        Set the energy for all simulators and control systems.
    set_mcf(alphac)
        Set the moment compaction factor for all simulators and control systems.
    set_harmonic_number(h)
        Set the number of bucket.
    add(element, ignore_external=False)
        Construct an element from a dictionary if needed, then bind and register it in every mode.
    post_init()
        Method triggered after all initialisations are done
    get_description()
        Returns the description of the accelerator
    simulators()
        Return all registered simulator modes.
    controls()
        Return all registered control modes.
    modes()
        Return all registered control and simulator modes.
    from_dict(config_dict, ignore_external=False, validate=False)
        Construct an accelerator from a dictionary.
    load(filename, include_locations=False, ignore_external=False, validate=False)
        Load an accelerator from a config file.

    Notes
    -----
    Control systems and simulators are registered by name and are exposed as
    attributes of the accelerator instance. The control systems named ``"live"``
    and ``"virtual"`` and the simulators named ``"design"``, ``"model"`` and
    ``"errors"`` are available through explicitly declared properties. These
    properties return ``None`` when the corresponding mode is not configured.
    The ``model`` and ``design`` modes are independent; neither aliases the other.
    """

    __pyaml_repr_exclude__ = ("description", "yellow_pages")

    def __init__(
        self,
        facility: str,
        machine: str,
        energy: float,
        alphac: float | None = None,
        harmonic_number: int | None = None,
        controls: list[ControlSystem] | None = None,
        simulators: list[Simulator] | None = None,
        arrays: list[ArrayConfig] | None = None,
        devices: list[Element] | None = None,
        data_folder: str | None = None,
        description: str | None = None,
    ):
        """
        Initialize the Accelerator.
        """
        self.facility = facility
        self.machine = machine
        self._data_folder = data_folder
        self.description = description

        self._energy = float(energy) if energy is not None else None
        self._alphac = float(alphac) if alphac is not None else None
        self._harmonic_number = int(harmonic_number) if harmonic_number is not None else None

        self._arrays = arrays
        self._devices = devices

        self.__design: Simulator | None = None
        self.__model: Simulator | None = None
        self.__live: ControlSystem | None = None
        self.__errors: Simulator | None = None
        self.__virtual: ControlSystem | None = None

        self._controls: dict[str, ElementHolder] = {}
        self._simulators: dict[str, ElementHolder] = {}

        if controls is not None:
            for c in controls:
                if c.name() == "live":
                    self.__live = c
                elif c.name() == "virtual":
                    self.__virtual = c
                else:
                    # Add as dynamic attribute
                    setattr(self, c.name(), c)
                c.fill_device(self._devices)
                c._peer = self
                self._controls[c.name()] = c

        if simulators is not None:
            for s in simulators:
                if s.name() == "design":
                    self.__design = s
                elif s.name() == "model":
                    self.__model = s
                elif s.name() == "errors":
                    self.__errors = s
                else:
                    # Add as dynamic attribute
                    setattr(self, s.name(), s)
                s._peer = self
                s.fill_device(self._devices)
                self._simulators[s.name()] = s

        if arrays is not None:
            for a in self._arrays:
                if self._simulators is not None:
                    for s in self._simulators.values():
                        a.fill_array(s)
                if self._controls is not None:
                    for c in self._controls.values():
                        a.fill_array(c)

        if self._energy is not None:
            self.set_energy(self._energy)

        if self._alphac is not None:
            self.set_mcf(self._alphac)

        if self._harmonic_number is not None:
            self.set_harmonic_number(self._harmonic_number)

        self._yellow_pages = YellowPages(self)

        self.post_init()

    def _set_properties(self, method: str, value):
        # Sets global property
        """
        Propagate a machine-wide property to every element of every mode.

        Parameters
        ----------
        method : str
            Name of the element setter to call, for example ``"set_energy"``.
        value : object
            Value passed to that setter on every element.
        """
        if self._simulators is not None:
            for s in self._simulators.values():
                m = getattr(s, method)
                m(value)
        if self._controls is not None:
            for c in self._controls.values():
                m = getattr(c, method)
                m(value)

    def set_energy(self, E: float):
        """
        Set the energy for all simulators and control systems.

        Parameters
        ----------
        E : float or pint.Quantity
            Energy value to set in eV (a quantity is converted to eV)
        """
        E = to_magnitude(E, "eV")
        self._set_properties("_set_energy", E)
        self._energy = E

    def set_mcf(self, alphac: float):
        """
        Set the moment compaction factor for all simulators and control systems.

        Parameters
        ----------
        alphac : float
            Moment compaction factor
        """
        self._set_properties("_set_mcf", alphac)
        self._alphac = alphac

    def set_harmonic_number(self, h: int):
        """
        Set the number of bucket.

        Parameters
        ----------
        h : int
            Number of bucket
        """
        self._set_properties("_set_harmonic", h)
        self._harmonic_number = h

    def add(self, element: Element | dict, ignore_external: bool = False) -> None:
        """
        Bind and register an element or tool in every mode.

        Use the same backend binding as configured devices, including any
        backend-specific mode restrictions. Newly registered instances receive
        the current accelerator properties and run their post-initialization
        hooks. Existing elements are not reinitialized. If binding or
        initialization fails, all holder element stores are restored to
        their previous state.

        Parameters
        ----------
        element : Element or dict
            Element to add, including tuning and measurement tools, magnets,
            BPMs, RF plants, and diagnostics, or a configuration dictionary
            from which to construct one.
        ignore_external : bool, optional
            When constructing from a dictionary, allow unavailable external
            modules to resolve to ``None``. The resulting top-level object
            must still be an Element. Ignored for an existing Element.

        Raises
        ------
        TypeError
            If the supplied object is neither an Element nor a dictionary.
        PyAMLConfigException
            If the configuration cannot be built or does not produce an Element.
        PyAMLException
            If the element's name is already registered in any mode, or
            backend binding or initialization fails. Binding and initialization
            errors include the element and mode names and preserve the original
            exception as their cause.

        Notes
        -----
        Binding normally creates a separate attached instance in each mode,
        leaving the supplied element reusable. Access these instances through
        their mode's holders or by name, for example ``sr.design["ALTUNE"]``.

        Examples
        --------
        .. code-block:: python

            tune = Tune(
                "ALTUNE",
                quad_array_name="QCORR",
                response_matrix="respmat.json",
                betatron_tune_name="BETATRON_TUNE2",
            )
            sr.add(tune)
            print(sr.design.tool.get("ALTUNE").tune_monitor)
            print(sr.live.tool.get("ALTUNE").tune_monitor)

            sr.add({
                "class_path": "pyaml.diagnostics.tune_monitor.BetatronTuneMonitor",
                "name": "NEW_TUNE",
            })
        """
        if isinstance(element, dict):
            element = Factory.build(element, ignore_external)
            if not isinstance(element, Element):
                raise PyAMLConfigException(
                    f"Invalid device type, Element or sub classes of Element expected but got {type(element).__name__}"
                )
        if not isinstance(element, Element):
            raise TypeError(f"Accelerator.add() expects an Element or dict, got {type(element).__name__}")

        holders = (*self._simulators.values(), *self._controls.values())
        for holder in holders:
            if element.name in holder._ALL:
                raise PyAMLException(f"Duplicate element {element.name} in mode {holder.name()}")

        snapshots = [
            (store, store.copy())
            for holder in holders
            for store in (
                holder._ALL,
                holder._MAGNETS,
                holder._CFM_MAGNETS,
                holder._SERIALIZED_MAGNETS,
                holder._BPMS,
                holder._RFPLANT,
                holder._RFTRANSMITTER,
                holder._DIAG,
                holder._TOOLS,
            )
        ]
        added: list[tuple[ElementHolder, Element]] = []
        try:
            for holder in holders:
                mode_name = holder.name()
                existing_names = set(holder._ALL)
                holder.fill_device([element])
                added.extend((holder, instance) for name, instance in holder._ALL.items() if name not in existing_names)

            for holder, instance in added:
                mode_name = holder.name()
                if self._energy is not None:
                    instance.set_energy(self._energy)
                if self._alphac is not None:
                    instance.set_mcf(self._alphac)
                if self._harmonic_number is not None:
                    instance.set_harmonic(self._harmonic_number)
            for holder, instance in added:
                mode_name = holder.name()
                instance.post_init()
        except Exception as err:
            for store, snapshot in snapshots:
                store.clear()
                store.update(snapshot)
            raise PyAMLException(f"Failed to add element {element.name} in mode {mode_name}: {err}") from err

        if self._devices is None:
            self._devices = []
        self._devices.append(element)

    def post_init(self):
        """
        Method triggered after all initialisations are done
        """
        if self._simulators is not None:
            for s in self._simulators.values():
                s.post_init()
        if self._controls is not None:
            for c in self._controls.values():
                c.post_init()

    def get_description(self) -> str:
        """
        Returns the description of the accelerator
        """
        return self.description

    @property
    def live(self) -> ControlSystem | None:
        """
        Get the live control system.

        Returns
        -------
        ControlSystem | None
            The live control system instance, or None if not configured.
        """
        return self.__live

    @property
    def virtual(self) -> ControlSystem | None:
        """
        Get the virtual control system for the twin.

        Returns
        -------
        ControlSystem | None
            The virtual control system instance, or None if not configured.
        """
        return self.__virtual

    @property
    def design(self) -> Simulator | None:
        """
        Get the design simulator.

        Returns
        -------
        Simulator | None
            The design simulator instance, or None if not configured.
        """
        return self.__design

    @property
    def model(self) -> Simulator | None:
        """
        Get the model simulator.

        Returns
        -------
        Simulator | None
            The model simulator instance, or None if not configured.
        """
        return self.__model

    @property
    def errors(self) -> Simulator | None:
        """
        Get the errors simulator.

        Returns
        -------
        Simulator | None
            The errors simulator instance, or None if not configured.
        """
        return self.__errors

    @property
    def yellow_pages(self) -> YellowPages:
        """Return the yellow pages."""
        return self._yellow_pages

    def simulators(self) -> dict[str, "ElementHolder"]:
        """Return all registered simulator modes."""
        return self._simulators

    def controls(self) -> dict[str, "ElementHolder"]:
        """Return all registered control modes."""
        return self._controls

    def modes(self) -> dict[str, "ElementHolder"]:
        """Return all registered control and simulator modes."""
        modes: dict[str, "ElementHolder"] = {}
        modes.update(self._simulators)
        modes.update(self._controls)
        return modes

    def _pyaml_repr_fields(self) -> dict[str, object]:
        return {
            "facility": self.facility,
            "machine": self.machine,
            "simulators": list(self._simulators),
            "controls": list(self._controls),
        }

    def __repr__(self):
        """
        Implement the __repr__ string.
        """
        return __pyaml_repr__(self)

    @staticmethod
    def from_dict(config_dict: dict, ignore_external: bool = False, validate: bool = False) -> "Accelerator":
        """
        Construct an accelerator from a dictionary.

        Parameters
        ----------
        config_dict : dict
            Dictionary containing the accelerator configuration.
        ignore_external : bool
            Ignore external modules and return ``None`` for objects that
            cannot be created. Pydantic schemas that support an absent object
            should declare the corresponding fields as optional.
        validate : bool
            Validate the configuration dictionary against the registered
            Pydantic schemas before constructing the accelerator. If ``True``,
            validation errors are raised before the factory builds the object.

        Returns
        -------
        Accelerator
            Constructed accelerator instance.
        """

        if ignore_external:
            # control systems are external, so remove controls field
            config_dict.pop("controls", None)

        if validate:
            config_dict = SchemaValidator.validate_to_dict(config_dict)

        # Ensure factory is clean before building a new accelerator
        Factory.clear()
        return Factory.build(config_dict, ignore_external)

    @staticmethod
    def load(filename: str, include_locations: bool = False, ignore_external=False, validate: bool = False) -> "Accelerator":
        """
        Load an accelerator from a config file.

        Parameters
        ----------
        filename : str
            Configuration file name, yaml or json.
        include_locations : bool
            When False, use faster loader but no line number
            are reported in case of error,
            only the element name that triggered the error
            will be reported in the exception
        ignore_external : bool
            Ignore external modules and return None for object that
            cannot be created. pydantic schema that support that an
            object is not created should handle None fields.
        validate : bool
            Validate the loaded data
        """

        manager = ConfigurationManager()

        if not validate and include_locations:
            warnings.warn(
                "'include_locations=True' is ignored when 'validate=False'. "
                "Source-location metadata is only needed for validation.",
                UserWarning,
                stacklevel=2,
            )
            include_locations = False

        try:
            manager.add(filename, include_locations=include_locations)
        except UnsupportedConfigurationRootError as ex:
            raise PyAMLConfigException(
                "Accelerator.load() expects a 'pyaml.accelerator' root configuration. "
                "Use the factory APIs to build sub-elements directly."
            ) from ex
        return manager.build(ignore_external=ignore_external, validate=validate)
