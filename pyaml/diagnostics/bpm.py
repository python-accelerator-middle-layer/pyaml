"""Beam-position monitor elements and their runtime interfaces."""

import copy
from typing import TYPE_CHECKING, Self

from pyaml.common.abstract import ReadFloatArray, ReadWriteFloatArray, ReadWriteFloatScalar, RMapper
from pyaml.common.element import Element, __pyaml_repr__
from pyaml.common.exception import PyAMLException
from pyaml.validation import DynamicValidation, register_schema

if TYPE_CHECKING:
    from pyaml.common.holders.element_holder import ElementHolder

PYAMLCLASS = "BPM"


@register_schema
class BPM(Element, DynamicValidation):
    """
    Beam position monitor (BPM) element.

    Represents a BPM in the accelerator lattice and provides access to its
    associated readback signals, including horizontal and vertical beam
    positions, calibration offsets, and mechanical tilt.

    Parameters
    ----------
    name : str
        Name of the BPM.
    lattice_names : str | None, optional
        Lattice-specific name or names identifying the BPM.
    description : str | None, optional
        Description of the BPM.
    x_pos : str | None, optional
        Device catalog key for the horizontal beam position.
    y_pos : str | None, optional
        Device catalog key for the vertical beam position.
    x_offset : str | None, optional
        Device catalog key for the horizontal BPM offset.
    y_offset : str | None, optional
        Device catalog key for the vertical BPM offset.
    tilt : str | None, optional
        Device catalog key for the BPM tilt.

    Attributes
    ----------
    position
        Read accessor for the horizontal and vertical beam positions, in metres.
    h
        Read accessor for the horizontal beam position, in metres.
    v
        Read accessor for the vertical beam position, in metres.
    offset
        Read/write accessor for the two calibration offsets, in metres.
    tilt
        Read/write accessor for the mechanical tilt, in radians.

    Methods
    -------
    attach(peer, position, offset, tilt)
        Attach BPM attributes to a peer.
    get_pos_devices()
        Return configured device keys used for position readback.
    get_tilt_device()
        Return the configured device key used for tilt access.
    get_offset_devices()
        Return configured device keys used for offset control.

    Configuration
    -------------
    .. code-block:: yaml

        - type: pyaml.diagnostics.bpm
          name: BPM_NAME
          lattice_names: LATTICE_BPM_NAME
          x_pos: DEVICE/X_POSITION
          y_pos: DEVICE/Y_POSITION
          x_offset: DEVICE/X_OFFSET
          y_offset: DEVICE/Y_OFFSET
          tilt: DEVICE/TILT
    """

    def __init__(
        self,
        name: str,
        lattice_names: str | None = None,
        description: str | None = None,
        x_pos: str | None = None,
        y_pos: str | None = None,
        x_offset: str | None = None,
        y_offset: str | None = None,
        tilt: str | None = None,
    ):
        """
        Initialize a beam-position monitor configuration.
        """
        super().__init__(name, lattice_names, description)
        self.x_pos = x_pos
        self.y_pos = y_pos
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.tilt_name = tilt
        self._position = None
        self._offset = None
        self._tilt = None

    @property
    def position(self) -> ReadFloatArray:
        """
        Get the BPM position readings.

        Returns
        -------
        ReadFloatArray
            Read-only array containing horizontal and vertical positions.

        Raises
        ------
        PyAMLException
            If the position has not been attached
        """
        if self._position is None:
            raise PyAMLException(f"{self.name} has no attached position")
        return self._position

    @property
    def h(self) -> RMapper:
        """
        Get the horizontal BPM position reading.

        Returns
        -------
        RMapper
            Read-only horizontal position, the first value of :attr:`position`.

        Raises
        ------
        PyAMLException
            If the position has not been attached
        """
        return RMapper(self.position, 0)

    @property
    def v(self) -> RMapper:
        """
        Get the vertical BPM position reading.

        Returns
        -------
        RMapper
            Read-only vertical position, the second value of :attr:`position`.

        Raises
        ------
        PyAMLException
            If the position has not been attached
        """
        return RMapper(self.position, 1)

    @property
    def offset(self) -> ReadWriteFloatArray:
        """
        Get the BPM offset values.

        Returns
        -------
        ReadWriteFloatArray
            Read/write array containing horizontal and vertical offsets.

        Raises
        ------
        PyAMLException
            If offset has not been attached
        """
        if self._offset is None:
            raise PyAMLException(f"{self.name} has no attached offset")
        return self._offset

    @property
    def tilt(self) -> ReadWriteFloatScalar:
        """
        Get the BPM tilt angle.

        Returns
        -------
        ReadWriteFloatScalar
            Read/write BPM tilt angle used for rotation correction.

        Raises
        ------
        PyAMLException
            If tilt has not been attached
        """
        if self._tilt is None:
            raise PyAMLException(f"{self.name} has no attached tilt")
        return self._tilt

    def attach(
        self,
        peer,
        position: ReadFloatArray,
        offset: ReadWriteFloatArray,
        tilt: ReadWriteFloatScalar,
    ) -> Self:
        """
        Attach BPM attributes to a peer.

        Parameters
        ----------
        peer : object
            Simulator or control-system peer.
        position : RBpmArray
            Read-only horizontal and vertical position interface.
        offset : RWBpmOffsetArray
            Read/write horizontal and vertical offset interface.
        tilt : RWBpmTiltScalar
            Read/write tilt interface.

        Returns
        -------
        Self
            Shallow copy of this BPM bound to ``peer`` and its interfaces.
        """
        # Attach position, offset and tilt attributes and returns a new
        # reference
        obj = copy.copy(self)
        obj._position = position
        obj._offset = offset
        obj._tilt = tilt
        obj._peer = peer
        return obj

    def _fill_device(self, holder: "ElementHolder") -> None:
        holder._fill_bpm(self)

    def get_pos_devices(self) -> list[str | None]:
        """
        Return configured device keys used for position readback.

        Returns
        -------
        list of str or None
            Horizontal and vertical position device keys.
        """
        return [self.x_pos, self.y_pos]

    def get_tilt_device(self) -> str | None:
        """
        Return the configured device key used for tilt access.

        Returns
        -------
        str or None
            Tilt device key.
        """
        return self.tilt_name

    def get_offset_devices(self) -> list[str | None]:
        """
        Return configured device keys used for offset control.

        Returns
        -------
        list of str or None
            Horizontal and vertical offset device keys.
        """
        return [self.x_offset, self.y_offset]

    def __repr__(self):
        """
        Implement the ``__repr__`` string.
        """
        return __pyaml_repr__(self, exclude=["position", "h", "v", "offset", "tilt"])
