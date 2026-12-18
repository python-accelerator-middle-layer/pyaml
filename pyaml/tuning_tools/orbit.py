"""
Orbit measurement and correction tools.

The :class:`Orbit` tool reads orbit response data, computes corrector changes,
and applies horizontal, vertical, and optional RF corrections.
"""

import logging
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Literal, Optional, Union

import numpy as np
from pySC import ResponseMatrix as pySC_ResponseMatrix
from pySC.apps import orbit_correction

from ..arrays.bpm_array import BPMArray
from ..arrays.magnet_array import MagnetArray
from ..common.exception import PyAMLException
from ..external.pySC_interface import pySCInterface
from ..rf.rf_plant import RFPlant
from ..validation import DynamicValidation, register_schema
from .orbit_response_matrix_data import OrbitResponseMatrixData
from .tuning_tool import TuningTool

logger = logging.getLogger(__name__)
logging.getLogger("pyaml.external.pySC").setLevel(logging.WARNING)

PYAMLCLASS = "Orbit"


@register_schema
class Orbit(TuningTool, DynamicValidation):
    """
    Correct the measured orbit using a configured response matrix.

    Parameters
    ----------
    name : str
        Name of the orbit tool.
    bpm_array_name : str
        Name of the BPM array used for orbit readback.
    hcorr_array_name : str
        Name of the horizontal corrector array.
    vcorr_array_name : str
        Name of the vertical corrector array.
    response_matrix : Union[str, OrbitResponseMatrixData]
        Orbit response matrix or path to a serialized matrix. BPM-response
        entries are in metres per radian; an optional RF response is in metres
        per hertz.
    rf_plant_name : Optional[str]
        Optional RF plant used for RF orbit correction.
    singular_values : Optional[int]
        Common number of singular values retained for both planes.
    singular_values_h : Optional[int]
        Number of horizontal singular values retained.
    singular_values_v : Optional[int]
        Number of vertical singular values retained.
    virtual_target : float
        Target sum of horizontal corrector changes, in radians.

    Attributes
    ----------
    response_matrix
        Return the response matrix if it has been loaded None otherwise
    bpms
        Return the BPM array used for orbit readback.
    hcorrectors
        Return the horizontal corrector array used for correction.
    vcorrectors
        Return the vertical corrector array used for correction.
    correctors
        Return the combined horizontal and vertical corrector array.
    rf_plant
        Return the optional RF plant used for correction.

    Methods
    -------
    load(load_path)
        Dynamically loads a response matrix.
    compute_correction(...)
        Compute the corrector changes for an orbit correction without sending them.
    apply_correction(trims)
        Send corrector changes returned by ``compute_correction`` without reading the orbit.
    correct(...)
        Perform orbit correction using the configured response matrix and corrector arrays.
    set_weight(name, weight, plane=None)
        Set the weight of a response-matrix input or output.
    set_virtual_weight(weight)
        Set the weight of the virtual orbit target.
    set_rf_weight(weight)
        Set the weight of the RF-frequency correction variable.
    get_weight(name, plane=None)
        Return the response-matrix weight for a named input or output.
    get_virtual_weight()
        Return the configured virtual-orbit target weight.
    get_rf_weight()
        Return the configured RF-frequency correction weight.
    post_init()
        Bind orbit corrector and RF handles after attachment.

    Configuration
    -------------
    .. code-block:: yaml

        - type: pyaml.tuning_tools.orbit
          name: ORBIT_CORRECTION
          bpm_array_name: BPM
          hcorr_array_name: HORIZONTAL_CORRECTORS
          vcorr_array_name: VERTICAL_CORRECTORS
          rf_plant_name: RF
          singular_values: 16
          response_matrix: path/to/orbit_response.json
    """

    def __init__(
        self,
        name: str,
        bpm_array_name: str,
        hcorr_array_name: str,
        vcorr_array_name: str,
        response_matrix: Union[str, OrbitResponseMatrixData],
        rf_plant_name: Optional[str] = None,
        singular_values: Optional[int] = None,
        singular_values_h: Optional[int] = None,
        singular_values_v: Optional[int] = None,
        virtual_target: float = 0,
    ):
        """
        Initialize the Orbit.
        """
        super().__init__(name)

        self.bpm_array_name = bpm_array_name
        self.hcorr_array_name = hcorr_array_name
        self.vcorr_array_name = vcorr_array_name
        self._pySC_response_matrix = None
        self.rf_plant_name = rf_plant_name
        self.virtual_target = virtual_target

        if singular_values is None:
            if singular_values_h is None or singular_values_v is None:
                raise PyAMLException(
                    "Either `singular_values` or `singular_values_h` and `singular_values_v` must be provided."
                )
            self.singular_values_h = singular_values_h
            self.singular_values_v = singular_values_v
        else:
            if singular_values_h is not None or singular_values_v is not None:
                raise PyAMLException(
                    "Either `singular_values` or `singular_values_h` and `singular_values_v` must be provided, not both."
                )
            self.singular_values_h = singular_values
            self.singular_values_v = singular_values

        # If the configuration response matrix is a filename, load it
        if type(response_matrix) is str:
            try:
                self._response_matrix = OrbitResponseMatrixData.load(response_matrix)
            except Exception as e:
                logger.warning(f"Loading {response_matrix} failed {str(e)}")
                self._response_matrix = None

        # Converts to self._pySC_response_matrix
        if self._response_matrix:
            self._set_response_matrix(self._response_matrix)

        self._hcorr: MagnetArray = None
        self._vcorr: MagnetArray = None
        self._hvcorr: MagnetArray = None
        self._rf_plant: RFPlant = None

    def load(self, load_path: Path):
        """
        Dynamically loads a response matrix.

        Parameters
        ----------
        load_path : Path
            Filename of the :class:`~.OrbitResponseMatrixData` to load
        """
        self._response_matrix = OrbitResponseMatrixData.load(load_path)
        self._set_response_matrix(self.response_matrix)

    def _set_response_matrix(self, mat):
        """
        Configure the pySC response matrix from PyAML response data.

        The PyAML variable and observable fields are renamed to the names
        expected by pySC, including their horizontal and vertical plane
        metadata. The original PyAML model is retained for later access.

        Parameters
        ----------
        mat : OrbitResponseMatrixData
            Orbit response-matrix data containing the matrix, names, and
            plane metadata.
        """
        m = asdict(mat)
        m["input_names"] = m.pop("variable_names")
        m["output_names"] = m.pop("observable_names")
        m["input_planes"] = m.pop("variable_planes")
        m["output_planes"] = m.pop("observable_planes")
        m.pop("type", None)
        m.pop("bipolar", None)
        m.pop("variable_deltas", None)
        self._response_matrix = mat
        self._pySC_response_matrix = pySC_ResponseMatrix.model_validate(m)

    @property
    def response_matrix(self) -> OrbitResponseMatrixData | None:
        """
        Return the response matrix if it has been loaded None otherwise
        """
        return self._response_matrix

    @property
    def bpms(self) -> BPMArray:
        """Return the BPM array used for orbit readback."""
        self.check_peer()
        return self.peer.diagnostic.bpm.get_array(self.bpm_array_name)

    @property
    def hcorrectors(self) -> MagnetArray:
        """Return the horizontal corrector array used for correction."""
        self.check_peer()
        if self._hcorr is None:
            return self.peer.magnet.get_array(self.hcorr_array_name)
        return self._hcorr

    @property
    def vcorrectors(self) -> MagnetArray:
        """Return the vertical corrector array used for correction."""
        self.check_peer()
        if self._vcorr is None:
            return self.peer.magnet.get_array(self.vcorr_array_name)
        return self._vcorr

    @property
    def correctors(self) -> MagnetArray:
        """Return the combined horizontal and vertical corrector array."""
        self.check_peer()
        if self._hvcorr is None:
            return MagnetArray("", [*self.hcorrectors, *self.vcorrectors])
        return self._hvcorr

    @property
    def rf_plant(self) -> RFPlant | None:
        """Return the optional RF plant used for orbit correction."""
        self.check_peer()
        if self.rf_plant_name is None:
            return None
        if self._rf_plant is None:
            return self.peer.rf.get(self.rf_plant_name)
        return self._rf_plant

    def compute_correction(
        self,
        plane: Optional[Literal["H", "V"]] = None,
        gain: float = 1.0,
        gain_h: Optional[float] = None,
        gain_v: Optional[float] = None,
        gain_rf: Optional[float] = None,
        singular_values_h: Optional[int] = None,
        singular_values_v: Optional[int] = None,
        reference: Optional[np.ndarray] = None,
        rf: bool = False,
        virtual_target: Optional[float] = None,
        orbits_to_average: int = 1,
        callback: Optional[Callable] = None,
    ) -> dict[str, float] | None:
        """
        Compute the orbit correction without sending it.

        Read the orbit and compute the corrector changes, and the RF-frequency
        change when ``rf`` is set, from the configured response matrix. Nothing
        is sent to the correctors or the RF plant; pass the result to
        :meth:`apply_correction` to send it.

        Parameters
        ----------
        reference : numpy.ndarray, optional
            Optional reference orbit to correct towards. If not specified, corrects
            to zero orbit. Values are in metres.
        gain : float, default 1.0
            Dimensionless global gain applied to all corrector kicks if per-plane
            gains are not specified.
        plane : {'H', 'V'}, optional
            Plane to correct. If 'H', only horizontal correction is performed.
            If 'V', only vertical correction is performed.
            If None (default), both planes are corrected.
        gain_h : float, optional
            Dimensionless gain for the horizontal plane. Overrides ``gain`` for
            H-plane if specified.
        gain_v : float, optional
            Dimensionless gain for the vertical plane. Overrides ``gain`` for
            V-plane if specified.
        gain_rf : float, optional
            Dimensionless gain for the RF-frequency correction. If not specified,
            the horizontal-plane gain is used.
        singular_values_h : int, optional
            Number of singular values to use for SVD decomposition in the horizontal
            plane. If not specified, uses the default or configured value.
        singular_values_v : int, optional
            Number of singular values to use for SVD decomposition in the vertical
            plane. If not specified, uses the default or configured value.
        rf : bool, default False,
            If set to true, the rf_response will also be used in the response matrix
            for correction of the horizontal orbit. Only takes into effect if plane is
            None or if plane = 'H'.
        virtual_target : float, optional
            Target sum of horizontal corrector changes, in radians. Defaults to
            the configured value.
        orbits_to_average : int, default 1
            Positive number of BPM acquisitions to average for each orbit read
            used to calculate the correction.
        callback : Callable, optional
            Called as ``callback(action, data)`` with ``Action.BEFORE_BPM_READING``
            before each BPM acquisition, including each sample in an average.
            Data includes the attached ``mode`` and this tool as ``source``.
            Return ``True`` to continue; a false value aborts the computation.

        Returns
        -------
        dict[str, float] or None
            Corrector strength changes keyed by corrector name, gains included.
            When RF correction is used, the RF-frequency change in hertz is
            under the ``"rf"`` key. ``None`` when the callback aborted.

        Raises
        ------
        ValueError
            If ``orbits_to_average`` is not a positive integer.
        """

        if self._pySC_response_matrix is None:
            raise PyAMLException(f"{self.get_name()} does not have a response_matrix.")

        self._register_callback(callback)
        self._callback_data = {}
        interface = pySCInterface(
            element_holder=self.peer,
            bpm_array_name=self.bpm_array_name,
            send_callback=self.send_callback,
            orbits_to_average=orbits_to_average,
        )

        if singular_values_h is not None:
            sv_h = singular_values_h
        else:
            sv_h = self.singular_values_h

        if singular_values_v is not None:
            sv_v = singular_values_v
        else:
            sv_v = self.singular_values_v

        if virtual_target is None:
            virtual_target = self.virtual_target

        try:
            if plane is None or plane == "H":
                trims_h = orbit_correction(
                    interface=interface,
                    response_matrix=self._pySC_response_matrix,
                    method="svd_values",
                    parameter=sv_h,
                    virtual=True,
                    apply=False,
                    plane="H",
                    reference=reference,
                    rf=rf,
                    virtual_target=virtual_target,
                )

            if plane is None or plane == "V":
                trims_v = orbit_correction(
                    interface=interface,
                    response_matrix=self._pySC_response_matrix,
                    method="svd_values",
                    parameter=sv_v,
                    virtual=False,
                    apply=False,
                    plane="V",
                    reference=reference,
                    rf=False,
                )
        except KeyboardInterrupt:
            # Only the orbit has been read so far: nothing to restore.
            logger.warning(f"{self.get_name()} : correction aborted, nothing sent")
            return None

        eff_gain_h = gain_h if gain_h is not None else gain
        eff_gain_v = gain_v if gain_v is not None else gain

        # take care of rf trim
        rf_flag = rf and (plane is None or plane == "H")
        if rf_flag:
            if self.rf_plant is None:
                raise PyAMLException("RF plant is not defined!")
            eff_gain_rf = gain_rf if gain_rf is not None else eff_gain_h
            ## pySC returns with an 'rf' entry into the dictionary if rf=True
            rf_trim = eff_gain_rf * trims_h["rf"]
            del trims_h["rf"]

        # collect all trims and apply gain
        if plane is None:
            for trim in trims_h:
                trims_h[trim] *= eff_gain_h
            for trim in trims_v:
                trims_v[trim] *= eff_gain_v
            trims = {**trims_h, **trims_v}
        elif plane == "H":
            for trim in trims_h:
                trims_h[trim] *= eff_gain_h
            trims = trims_h
        elif plane == "V":
            for trim in trims_v:
                trims_v[trim] *= eff_gain_v
            trims = trims_v

        corrector_names = set(self._corrector_array(plane).names())
        for name in trims.keys():
            if name not in corrector_names:
                raise PyAMLException(
                    f"Corrector {name} not found in the magnet array for orbit corr. "
                    "Possible inconcistency between corrector arrays and "
                    "response matrix."
                )

        if rf_flag:
            trims["rf"] = rf_trim

        return trims

    def correct(
        self,
        plane: Optional[Literal["H", "V"]] = None,
        gain: float = 1.0,
        gain_h: Optional[float] = None,
        gain_v: Optional[float] = None,
        gain_rf: Optional[float] = None,
        singular_values_h: Optional[int] = None,
        singular_values_v: Optional[int] = None,
        reference: Optional[np.ndarray] = None,
        rf: bool = False,
        virtual_target: Optional[float] = None,
        orbits_to_average: int = 1,
        callback: Optional[Callable] = None,
    ) -> dict[str, float] | None:
        """
        Perform orbit correction using the configured response matrix and corrector
        arrays.

        Compute the correction with :meth:`compute_correction` and send it with
        :meth:`apply_correction`.

        Parameters
        ----------
        Same as :meth:`compute_correction`. If the callback requests an abort,
        nothing is sent and ``None`` is returned. The abort can only happen while
        the orbit is read, before anything is set, so there is nothing to restore.

        Returns
        -------
        dict[str, float] or None
            The applied changes, as returned by :meth:`compute_correction`, or
            ``None`` when the callback aborted.

        Raises
        ------
        ValueError
            If ``orbits_to_average`` is not a positive integer.
        """
        trims = self.compute_correction(
            plane=plane,
            gain=gain,
            gain_h=gain_h,
            gain_v=gain_v,
            gain_rf=gain_rf,
            singular_values_h=singular_values_h,
            singular_values_v=singular_values_v,
            reference=reference,
            rf=rf,
            virtual_target=virtual_target,
            orbits_to_average=orbits_to_average,
            callback=callback,
        )

        if trims is not None:
            self.apply_correction(trims)
        return trims

    def apply_correction(self, trims: dict[str, float]) -> None:
        """
        Send corrector changes, typically ones returned by :meth:`compute_correction`.

        The orbit is not read. Each value is a change added to the present
        setpoint, not an absolute setpoint, so applying the same dict twice
        doubles the correction.

        Parameters
        ----------
        trims : dict[str, float]
            Corrector strength changes keyed by corrector name, and optionally
            the RF-frequency change in hertz under the ``"rf"`` key. Correctors
            not in the dict are left unchanged. An empty dict, which
            :meth:`compute_correction` returns when there is nothing to correct,
            sends nothing.

        Raises
        ------
        PyAMLException
            If ``trims`` names a corrector that is not in this tool's corrector
            arrays, holds a non-finite value, or has an ``"rf"`` entry while no
            RF plant is configured. Nothing is sent in these cases.
        """
        hnames = set(self.hcorrectors.names())
        vnames = set(self.vcorrectors.names())
        names = set(trims) - {"rf"}
        unknown = sorted(names - hnames - vnames)
        if unknown:
            raise PyAMLException(f"{self.get_name()}: correctors not in the orbit correction arrays: {', '.join(unknown)}.")
        not_finite = sorted(name for name, value in trims.items() if not np.isfinite(value))
        if not_finite:
            raise PyAMLException(f"{self.get_name()}: non-finite changes for: {', '.join(not_finite)}.")
        if "rf" in trims and self.rf_plant is None:
            raise PyAMLException("RF plant is not defined!")

        if names:
            # write one plane only when the changes touch one plane only
            if names <= hnames:
                corr_array = self.hcorrectors
            elif names <= vnames:
                corr_array = self.vcorrectors
            else:
                corr_array = self.correctors
            corrector_to_index = {name: idx for idx, name in enumerate(corr_array.names())}
            data_to_send = corr_array.strength.get()
            for name in names:
                data_to_send[corrector_to_index[name]] += trims[name]
            corr_array.strength.set(data_to_send)

        if "rf" in trims:
            rf_frequency = self.rf_plant.frequency.get()
            self.rf_plant.frequency.set(rf_frequency + trims["rf"])

    def _corrector_array(self, plane: Optional[Literal["H", "V"]]) -> MagnetArray:
        """Return the corrector array for ``plane``, both planes when None."""
        if plane == "H":
            return self.hcorrectors
        if plane == "V":
            return self.vcorrectors
        return self.correctors

    def set_weight(self, name: str, weight: float, plane: Optional[Literal["H", "V"]] = None) -> None:
        """
        Set the weight of a response-matrix input or output.

        Weights affect the relative importance of variables and observables
        during orbit correction. A plane is required when ``name`` occurs in
        more than one plane.

        Parameters
        ----------
        name : str
            Variable or observable name whose weight should be changed.
        weight : float
            New dimensionless weight applied during orbit correction.
        plane : Optional[Literal['H', 'V']]
            Optional plane selector, either ``"H"`` or ``"V"``.

        Returns
        -------
        None
            This method does not return a value.
        """
        self._pySC_response_matrix.set_weight(name, weight, plane=plane)
        return

    def set_virtual_weight(self, weight: float) -> None:
        """
        Set the weight of the virtual orbit target.

        Parameters
        ----------
        weight : float
            New dimensionless virtual-target weight used during correction.

        Returns
        -------
        None
            This method does not return a value.
        """
        self._pySC_response_matrix.virtual_weight = weight
        return

    def set_rf_weight(self, weight: float) -> None:
        """
        Set the weight of the RF-frequency correction variable.

        Parameters
        ----------
        weight : float
            New dimensionless RF-variable weight used during correction.

        Returns
        -------
        None
            This method does not return a value.
        """
        self._pySC_response_matrix.rf_weight = weight
        return

    def get_weight(self, name: str, plane: Optional[Literal["H", "V"]] = None) -> float:
        """
        Return the response-matrix weight for a named input or output.

        If the name is present in multiple planes, pass ``plane`` to select
        the desired weight.

        Parameters
        ----------
        name : str
            Variable or observable name whose weight should be returned.
        plane : Optional[Literal['H', 'V']]
            Optional plane selector, either ``"H"`` or ``"V"``.

        Returns
        -------
        float
            Configured dimensionless response-matrix weight.
        """
        names = []
        planes = []
        weights = []

        inames = self._pySC_response_matrix.input_names
        iplanes = self._pySC_response_matrix.input_planes
        iweights = self._pySC_response_matrix.input_weights
        for iname, iplane, iw in zip(inames, iplanes, iweights, strict=True):
            if name == iname:
                if plane is None or plane == iplane:
                    names.append(iname)
                    planes.append(iplane)
                    weights.append(iw)

        onames = self._pySC_response_matrix.output_names
        oplanes = self._pySC_response_matrix.output_planes
        oweights = self._pySC_response_matrix.output_weights
        for oname, oplane, ow in zip(onames, oplanes, oweights, strict=True):
            if name == oname:
                if plane is None or plane == oplane:
                    names.append(oname)
                    planes.append(oplane)
                    weights.append(ow)

        if len(weights) == 1:
            return weights[0]
        else:
            raise PyAMLException(f"More than one weight found, please select plane. {names=}, {planes=}, {weights=}")

    def get_virtual_weight(self) -> float:
        """Return the configured virtual-orbit target weight."""
        return self._pySC_response_matrix.virtual_weight

    def get_rf_weight(self) -> float:
        """Return the configured RF-frequency correction weight."""
        return self._pySC_response_matrix.rf_weight

    def post_init(self):
        """Bind orbit corrector and RF handles after attachment."""
        self._hcorr = self.peer.magnet.get_array(self.hcorr_array_name)
        self._vcorr = self.peer.magnet.get_array(self.vcorr_array_name)
        hv_elements = []
        hv_elements.extend(self._hcorr)
        hv_elements.extend(self._vcorr)
        self._hvcorr = MagnetArray("", hv_elements)
        if self.rf_plant_name is not None:
            self._rf_plant = self.peer.rf.get(self.rf_plant_name)
