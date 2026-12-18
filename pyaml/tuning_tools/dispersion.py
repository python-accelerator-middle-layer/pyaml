"""
Beam-dispersion measurement tools.

The :class:`Dispersion` tool varies an RF-plant frequency, measures the orbit
response with a BPM array, and stores the resulting horizontal and vertical
dispersion data.
"""

import logging
from typing import TYPE_CHECKING, Callable, Optional

from pySC.apps import measure_dispersion
from pySC.apps.codes import DispersionCode

from ..common.constants import Action
from ..external.pySC_interface import pySCInterface
from ..validation import DynamicValidation, register_schema
from .measurement_tool import MeasurementTool

if TYPE_CHECKING:
    from ..arrays.bpm_array import BPMArray
    from ..rf.rf_plant import RFPlant

logger = logging.getLogger(__name__)

PYAMLCLASS = "Dispersion"


@register_schema
class Dispersion(MeasurementTool, DynamicValidation):
    """
    Measure beam dispersion by changing the RF frequency.

    The measurement uses a :class:`pySCInterface` to change the frequency of
    an RF plant and acquire orbit data from a BPM array. Progress is reported
    through the callback mechanism provided by :class:`MeasurementTool`.

    Parameters
    ----------
    name : str
        Name of the dispersion measurement tool.
    bpm_array_name : str
        Name of the BPM array used to measure the orbit.
    rf_plant_name : str
        Name of the RF plant whose frequency is varied.
    frequency_delta : float
        RF-frequency change applied during the measurement, in hertz.
    bpms : BPMArray
        BPM array used for orbit readback.
    rf_plant : RFPlant
        RF plant varied during the measurement.

    Attributes
    ----------
    bpm_array_name : str
        Name of the BPM array used for the measurement.
    rf_plant_name : str
        Name of the RF plant used for the measurement.
    frequency_delta : float
        RF-frequency change applied during the measurement, in hertz.

    Methods
    -------
    measure(set_waiting_time=0, callback=None)
        Measure beam dispersion by varying the RF frequency.
    get()
        Return the most recently measured dispersion data.

    Configuration
    -------------
    .. code-block:: yaml

        - type: pyaml.tuning_tools.dispersion
          name: DISPERSION
          bpm_array_name: BPM
          rf_plant_name: RF
          frequency_delta: 100
    """

    def __init__(self, name: str, bpm_array_name: str, rf_plant_name: str, frequency_delta: float):
        """
        Initialize a beam-dispersion measurement tool.
        """
        super().__init__(name)

        self.bpm_array_name = bpm_array_name
        self.rf_plant_name = rf_plant_name
        self.frequency_delta = frequency_delta

    @property
    def bpms(self) -> "BPMArray":
        """Return the BPM array used for orbit readback."""
        self.check_peer()
        return self.peer.diagnostic.bpm.get_array(self.bpm_array_name)

    @property
    def rf_plant(self) -> "RFPlant":
        """Return the RF plant varied during the measurement."""
        self.check_peer()
        return self.peer.rf.get(self.rf_plant_name)

    def measure(
        self,
        set_waiting_time: float = 0,
        callback: Optional[Callable] = None,
    ):
        """
        Measure beam dispersion by varying the RF frequency.

        Measurements are reported through ``callback``. If the callback
        requests an abort, the measurement returns ``False``; otherwise the
        dispersion data are stored in ``latest_measurement``.

        Parameters
        ----------
        set_waiting_time : float
            Delay in seconds after changing the RF frequency.
        callback : Optional[Callable]
            Optional callback invoked before each BPM reading, after applying,
            measuring, and restoring settings.

        Returns
        -------
        bool
            ``True`` when the measurement completes successfully, or ``False``
            when it is aborted by the callback.
        """
        element_holder = self._peer
        interface = pySCInterface(
            element_holder=element_holder,
            bpm_array_name=self.bpm_array_name,
            rf_plant_name=self.rf_plant_name,
            send_callback=self.send_callback,
        )
        interface.set_wait_time = set_waiting_time
        reference_frequency = self.rf_plant.frequency.get()

        generator = measure_dispersion(
            interface=interface,
            delta=self.frequency_delta,
            skip_save=True,
        )

        aborted = False
        idx = 0
        err = None
        try:
            self._register_callback(callback)
            self._init_measure()
            for code, measurement in generator:
                self._callback_data = {"idx": idx, "dispersion_data": measurement.dispersion_data}
                if code is DispersionCode.AFTER_SET:
                    if not self.send_callback(Action.APPLY):
                        if aborted:
                            break
                elif code is DispersionCode.AFTER_GET:
                    if not self.send_callback(Action.MEASURE):
                        aborted = True
                        break
                elif code is DispersionCode.AFTER_RESTORE:
                    if not self.send_callback(Action.RESTORE):
                        aborted = True
                        break
                idx += 1
        except Exception as ex:
            err = ex
        except KeyboardInterrupt as ex:
            aborted = True
        finally:
            # Restore RF
            current_setpoint = interface.get_rf_main_frequency()
            if current_setpoint != reference_frequency:
                logger.warning("Restoring RF frequency to its initial setpoint.")
                interface.set_rf_main_frequency(reference_frequency)
            else:
                logger.info("RF frequency is already at its original setpoint.")
            self._callback_data = {"idx": idx}
            self.send_callback(Action.RESTORE, raiseException=False)
        if err is not None:
            raise (err)

        if aborted:
            logger.warning(f"{self.get_name()} : measurement aborted.")
            return False

        dispersion_data = measurement.dispersion_data
        # contains also pre-processed data

        observable_names = self.bpms.names()

        self.latest_measurement.update(dispersion_data.model_dump())

        extra_data = {"observable_names": observable_names, "reference_frequency": reference_frequency}
        self.latest_measurement.update(extra_data)

        return True

    def get(self):
        """Return the most recently measured dispersion data in metres."""
        return self.latest_measurement
