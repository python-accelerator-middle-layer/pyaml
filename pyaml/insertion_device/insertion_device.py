"""Insertion-device holding class, independent of facility control systems.

Object-based configuration (the lattice already contains the kickmap)::

    - type: pyaml.insertion_device
      name: APPLE01
      device_id: APPLE01_SERIAL
      lattice_names: ID02
      description: Kickmap measured at 4 mm gap and zero phase.
      control_variables:
        - type: pyaml.insertion_device.control_variable
          name: gap
          unit: mm
          backend: APPLE01_GAP
          movement_flag: APPLE01_GAP_MOVING
        - type: pyaml.insertion_device.control_variable
          name: phase
          unit: mm
          backend: APPLE01_PHASE
          movement_flag: APPLE01_MOVING
      control_mode: APPLE01_MODE
      model_operating_point:
        - type: pyaml.configuration.named_value
          name: gap
          value: 4.0
        - type: pyaml.configuration.named_value
          name: phase
          value: 0.0
        - type: pyaml.configuration.named_value
          name: mode
          value: parallel
      disabled_operating_point:
        - type: pyaml.configuration.named_value
          name: gap
          value: 30.0
        - type: pyaml.configuration.named_value
          name: phase
          value: 0.0
      orbit_feedforward: ID01_ORBIT_FF

Runtime ``control_variables`` use existing pyAML scalar accessors. An absent key
means no configured variable; None means configured but unavailable.
Both backends expose ReadWriteFloatScalar accessors; the fixed model rejects
control-variable writes.

Live control variables bind through opaque backend references. ``get()`` reads
the requested setpoint; ``readback()`` reads the measured value. Without a backend
reference a variable remains unavailable. Gap and phase/shift variables use
``set_and_wait()`` with a configured boolean movement flag. PS1 and other current
controls have no movement flags and use plain ``set()``. Sequencing and interlocks
remain control-system concerns.
FFWD objects own their correctors, controls and measurements.

The same class supports phase-only devices (including a fixed gap in the model
reference) and electromagnetic devices with arbitrarily named current variables.
The equivalent object-based configuration is::

    - type: pyaml.insertion_device
      name: EM01
      device_id: EM01_SERIAL
      lattice_names: ID03
      control_variables:
        - type: pyaml.insertion_device.control_variable
          name: ps1
          unit: A
          backend: EM01_PS1
        - type: pyaml.insertion_device.control_variable
          name: ps2
          unit: A
          backend: EM01_PS2
        - type: pyaml.insertion_device.control_variable
          name: ps3
          unit: A
          backend: EM01_PS3
      model_operating_point:
        - type: pyaml.configuration.named_value
          name: ps1
          value: 100.0
        - type: pyaml.configuration.named_value
          name: ps2
          value: 0.0
        - type: pyaml.configuration.named_value
          name: ps3
          value: 0.0

After retrieving a device through ``sr.live.insertion_device.get(name)``, use
``device.control_variables["gap"].set_and_wait(12.0)`` for gap or phase/shift
motion, or ``device.control_variables["ps1"].set(100.0)`` for a current control
without a movement flag. For gap and phase/shift motion, waiting only polls the
boolean flag until false: no readback tolerance, moving edge detection, or
timeout policy is added. Without a movement flag, ``set_and_wait()`` raises
before writing. Backend errors propagate unchanged.
Optional controls use ``device.mode.get()/set(value)`` and
``device.flags[name].get()/set(value)``; the latter reuse ``RWBooleanScalar``.

Both holders expose ``device.enable()``, ``device.disable()`` and the boolean
``device.enabled.get()/set(value)`` accessor. Live enable applies the configured
model point; disable applies ``disabled_operating_point``, a nonempty subset of
the configured control variables. Targets and bindings are checked before writes.
Writes follow configuration order, with mode last on enable; they do not wait
for motion or provide atomicity. Sequencing and interlocks remain backend concerns.
The logical state initially reflects an exact match of requested setpoints to
the disabled point (otherwise enabled). It changes only after successful
enable/disable commands, not after external changes or direct variable writes.

In a simulator, variable reads report the configured reference point and all
control-variable writes raise an error. Disable delegates to pyAT's same-length
drift/identity approximation; enable restores the kickmap. Neither changes the
reference point or any hardware. ``model_reference`` exposes reference metadata,
including kickmap filenames when attached to a simulator.
Without named working points, ``model_operating_point`` exposes the same
read-only ``RInsertionDeviceModelPoint`` in live and simulator holders.

For multiple stored kickmaps, configure aligned columns using NamedValue::

    model_working_points:
      - type: pyaml.configuration.named_value
        name: name
        value: [LH_gap4, LV_gap8]
      - type: pyaml.configuration.named_value
        name: gap
        value: [4.0, 8.0]
      - type: pyaml.configuration.named_value
        name: phase
        value: [0.0, 10.0]
      - type: pyaml.configuration.named_value
        name: mode
        value: [parallel, antiparallel]

Each name must match a stored pyAT kickmap key on every linked segment. Users
are responsible for the correspondence between coordinates and kickmap physics.
The lattice's active key must initially match a configured point. Every list
must match the number of names; scalars apply to all points. Selection is
explicit via ``device.use_working_point("LV_gap8")``, with names available from
``list_working_points()`` and the current key from ``active_working_point``.
Simulator reads, fixed ranges and reference metadata follow the selected point.
Selection preserves ON/OFF state and segment lengths, does not interpolate, and
never changes another holder or the single live ``model_operating_point``.
"""

import copy
import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Self

from ..common import abstract
from ..common.abstract_impl import RInsertionDeviceModelPoint
from ..common.element import Element
from ..common.exception import PyAMLConfigException, PyAMLException
from ..configuration.named_value import NamedValue
from ..validation import DynamicValidation, register_schema
from .control_variable import ControlVariable

if TYPE_CHECKING:
    from ..common.holders.element_holder import ElementHolder
    from ..lattice.abstract_impl import InsertionDeviceWorkingPoints

PYAMLCLASS = "InsertionDevice"


@register_schema
class InsertionDevice(Element, DynamicValidation):
    """Hold control variables and references to other pyAML elements.

    ``control_variables`` is a list of named :class:`ControlVariable` objects
    configuring units and opaque backend references.
    Live control variables are always read/write. Gap and phase/shift variables may
    configure a ``movement_flag`` for ``set_and_wait()``. Current controls have
    no movement flags and use ``set()``.
    After attachment, the same attribute exposes the bound scalar accessors.
    At least one named variable is required, but no particular gap, phase or
    current channel is mandatory.
    ``model_operating_point`` is a list of :class:`~pyaml.configuration.named_value.NamedValue` objects:
    numeric coordinates and optional string ``mode``. Names must be unique in
    each list. Missing coordinates never imply zero. Additional provenance may
    be recorded in the free-form ``description``.

    ``control_mode`` and boolean ``flags`` are opaque backend references.
    ``orbit_feedforward`` and ``tune_feedforward`` reference existing elements
    in the same holder, resolved after attachment. Runtime ``mode`` and ``flags``
    expose the optional backend controls.
    ``disabled_operating_point`` lists named numeric live resting setpoints. Enable uses
    ``model_operating_point``; neither command modifies that fixed reference.

    ``model_working_points`` uses NamedValue columns: ``name`` contains kickmap
    keys, and coordinate/mode lists align with those keys by index. Every list
    must have the same length; scalar coordinates apply to every point.
    Select explicitly with ``use_working_point(name)``. Simulator reads follow
    selection; live enable still uses the single ``model_operating_point``.
    """

    def __init__(
        self,
        name: str,
        device_id: str,
        control_variables: list[ControlVariable] | None = None,
        control_mode: str | None = None,
        flags: dict[str, str] | None = None,
        orbit_feedforward: str | None = None,
        tune_feedforward: str | None = None,
        model_operating_point: list[NamedValue] | None = None,
        lattice_names: str | None = None,
        description: str | None = None,
        disabled_operating_point: list[NamedValue] | None = None,
        model_working_points: list[NamedValue] | None = None,
    ):
        super().__init__(name, lattice_names, description)
        if not device_id.strip():
            raise PyAMLConfigException(f"{name}: device_id must not be empty")
        if not control_variables:
            raise PyAMLConfigException(f"{name}: at least one control variable is required")
        for field, entries in (
            ("control_variables", control_variables),
            ("model_operating_point", model_operating_point),
            ("disabled_operating_point", disabled_operating_point),
            ("model_working_points", model_working_points),
        ):
            if entries is not None and len({entry.name for entry in entries}) != len(entries):
                raise PyAMLConfigException(f"{name}: duplicate names in {field}")
        definitions = {
            entry.name: {
                "unit": entry.unit,
                **({"backend": entry.backend} if entry.backend is not None else {}),
                **({"movement_flag": entry.movement_flag} if entry.movement_flag is not None else {}),
            }
            for entry in control_variables
        }
        model_values = (
            {entry.name: entry.value for entry in model_operating_point} if model_operating_point is not None else None
        )
        disabled_values = (
            {entry.name: entry.value for entry in disabled_operating_point} if disabled_operating_point is not None else None
        )
        if any(not key.strip() or not value.strip() for key, value in (flags or {}).items()):
            raise PyAMLConfigException(f"{name}: flag names and references must not be empty")
        if control_mode is not None and not control_mode.strip():
            raise PyAMLConfigException(f"{name}: control_mode must not be empty")
        self._validate_model_values(name, model_values or {})
        units = {key: definition["unit"] for key, definition in definitions.items()}
        working_points = {}
        if model_working_points is not None:
            columns = {entry.name: entry.value for entry in model_working_points}
            names = columns.pop("name", None)
            if isinstance(names, str):
                names = [names]
            if not isinstance(names, list) or not names or not all(isinstance(key, str) and key.strip() for key in names):
                raise PyAMLConfigException(f"{name}: model_working_points requires nonempty string names")
            if len(set(names)) != len(names):
                raise PyAMLConfigException(f"{name}: duplicate working-point names")
            if not set(definitions).issubset(columns):
                raise PyAMLConfigException(f"{name}: working points must include every configured control variable")
            if control_mode is not None and "mode" not in columns:
                raise PyAMLConfigException(f"{name}: working points must include mode")
            for key, values in columns.items():
                if isinstance(values, list) and len(values) != len(names):
                    raise PyAMLConfigException(f"{name}.{key}: working-point lists must match the number of names")
            for index, key in enumerate(names):
                values = {
                    coordinate: column[index] if isinstance(column, list) else column for coordinate, column in columns.items()
                }
                self._validate_model_values(f"{name}.{key}", values)
                working_points[key] = RInsertionDeviceModelPoint(values, units)
        if disabled_values is not None:
            if not disabled_values:
                raise PyAMLConfigException(f"{name}: disabled_operating_point must not be empty")
            for key, value in disabled_values.items():
                if key not in definitions:
                    raise PyAMLConfigException(
                        f"{name}.{key}: disabled_operating_point requires a configured control variable"
                    )
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise PyAMLConfigException(f"{name}.{key}: disabled_operating_point requires a finite setpoint")
        self.device_id = device_id
        self.control_mode = control_mode
        self.orbit_feedforward_name = orbit_feedforward
        self.tune_feedforward_name = tune_feedforward
        self._control_variable_definitions = definitions
        self._flag_refs = dict(flags or {})
        self._disabled_point = disabled_values
        self._point = RInsertionDeviceModelPoint(model_values, units) if model_values is not None else None
        self._working_points = MappingProxyType(working_points)
        self._working_point_selection: InsertionDeviceWorkingPoints | None = None
        self._control_variables: dict[str, abstract.ReadWriteFloatScalar | None] = dict.fromkeys(
            self._control_variable_definitions
        )
        self._flags: dict[str, abstract.RWBooleanScalar | None] = dict.fromkeys(self._flag_refs)
        self.mode: abstract.RWInsertionDeviceMode | None = None
        self.orbit_feedforward: Element | None = None
        self.tune_feedforward: Element | None = None
        self._enabled: abstract.RWBooleanScalar | None = None
        self._model_maps: tuple[str | None, ...] = ()

    @staticmethod
    def _validate_model_values(name: str, values: Mapping[str, object]) -> None:
        for key, value in values.items():
            valid = (
                isinstance(value, str) and bool(value.strip())
                if key == "mode"
                else isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            )
            if not valid:
                raise PyAMLConfigException(f"{name}.{key}: expected a finite coordinate or string mode")

    def list_working_points(self) -> list[str]:
        """Return configured simulator working-point names."""
        return list(self._working_points)

    @property
    def active_working_point(self) -> str | None:
        """Return the selected simulator point, or None for live/legacy access."""
        return self._working_point_selection.active if self._working_point_selection is not None else None

    def use_working_point(self, name: str) -> None:
        """Select a stored simulator point without changing enabled state.

        Every segment must contain the key and retain its length. Live and
        unattached selection is unsupported and never writes hardware.
        """
        if self._working_point_selection is None:
            raise PyAMLException(f"{self.name}: named working-point selection requires simulator attachment")
        self._working_point_selection.use(name)

    @property
    def control_variables(self) -> Mapping[str, abstract.ReadWriteFloatScalar | None]:
        """Bound scalar accessors, or None for configured but unavailable variables."""
        return MappingProxyType(self._control_variables)

    @property
    def flags(self) -> Mapping[str, abstract.RWBooleanScalar | None]:
        """Boolean backend controls, or None when unavailable in this holder."""
        return MappingProxyType(self._flags)

    @property
    def flag_references(self) -> Mapping[str, str]:
        return MappingProxyType(self._flag_refs)

    @property
    def model_operating_point(self) -> RInsertionDeviceModelPoint | None:
        """Active simulator point, or the configured legacy/live reference."""
        if self._working_point_selection is not None:
            return self._working_point_selection.point
        return self._point

    @property
    def disabled_operating_point(self) -> Mapping[str, float] | None:
        """Configured live resting setpoints."""
        return MappingProxyType(self._disabled_point) if self._disabled_point is not None else None

    @property
    def model_reference(self) -> dict:
        """Return a snapshot of model settings and provenance, never live values."""
        point = self.model_operating_point
        reference = {
            "device_id": self.device_id,
            "description": self.description,
            "operating_point": dict(point) if point is not None else None,
            "units": dict(point.units) if point is not None else {},
            "maps": self._working_point_selection.maps if self._working_point_selection is not None else self._model_maps,
        }
        if self._working_point_selection is not None:
            reference["working_point"] = self.active_working_point
        return reference

    @property
    def enabled(self) -> abstract.RWBooleanScalar:
        """Logical enabled-state accessor for this holder."""
        if self._enabled is None:
            raise PyAMLException(f"{self.name}: enabled state is unavailable before attachment")
        return self._enabled

    def enable(self) -> None:
        """Apply the live model point or restore design kickmap tracking."""
        self.enabled.set(True)

    def disable(self) -> None:
        """Apply live resting setpoints or disable design kickmap tracking."""
        self.enabled.set(False)

    def attach(
        self,
        peer: "ElementHolder",
        control_variables: Mapping[str, abstract.ReadWriteFloatScalar | None] | None = None,
        enabled: abstract.RWBooleanScalar | None = None,
        flags: Mapping[str, abstract.RWBooleanScalar | None] | None = None,
        mode: abstract.RWInsertionDeviceMode | None = None,
        model_maps: tuple[str | None, ...] = (),
        working_point_selection: "InsertionDeviceWorkingPoints | None" = None,
    ) -> Self:
        """Return a per-peer copy; defaults give metadata-only access."""
        obj = copy.copy(self)
        obj._peer = peer
        obj._control_variables = (
            dict(control_variables) if control_variables is not None else dict.fromkeys(self._control_variable_definitions)
        )
        obj._flags = dict(flags) if flags is not None else dict.fromkeys(self._flag_refs)
        obj.mode = mode
        obj.orbit_feedforward = obj.tune_feedforward = None
        obj._enabled = enabled
        obj._model_maps = model_maps
        obj._working_point_selection = working_point_selection
        return obj

    def _fill_device(self, holder: "ElementHolder") -> None:
        holder._fill_insertion_device(self)

    def post_init(self) -> None:
        self.check_peer()
        self.orbit_feedforward = self.peer[self.orbit_feedforward_name] if self.orbit_feedforward_name is not None else None
        self.tune_feedforward = self.peer[self.tune_feedforward_name] if self.tune_feedforward_name is not None else None
