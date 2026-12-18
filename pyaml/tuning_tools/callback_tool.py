"""
Base class for tools that report progress through a user callback.

Measurement tools and tuning tools share it, so a callback receives the same
data and can abort in the same way whichever tool calls it.
"""

from typing import TYPE_CHECKING, Callable

from ..common.constants import Action
from ..common.element import Element

if TYPE_CHECKING:
    from ..common.holders.element_holder import ElementHolder


class CallbackTool(Element):
    """
    Base class for tools that notify a user callback.

    Parameters
    ----------
    name : object
        Name of the tool.

    Methods
    -------
    send_callback(action, raiseException=True)
        Notify the caller about progress.
    """

    def __init__(self, name):
        """
        Initialize a tool without a registered callback.
        """
        super().__init__(name)
        self._callback: Callable = None
        self._callback_data: dict = {}

    @staticmethod
    def get_peer_from_cb(cbdata: dict) -> "ElementHolder":
        """
        Return the ElementHolder that contains the tool that triggered the callback
        """
        return CallbackTool.get_from_cb(cbdata).peer

    @staticmethod
    def get_from_cb(cbdata: dict) -> "CallbackTool":
        """
        Return the tool that triggered the callback
        """
        return cbdata["source"]

    def send_callback(self, action: Action, raiseException: bool = True):
        """
        Notify the caller about progress.

        If the registered callback returns ``False``, the operation is aborted by
        raising ``KeyboardInterrupt`` when ``raiseException`` is ``True``.
        The tool adds its mode and source to ``cb_data`` before invoking the
        callback.
        Callback example:

        .. code-block:: python

            def callback(action: Action, data: dict):
                print(f"{action}, data:{data}")
                return True

            # Measure a tune response matrix using the above callback
            sr.design.tool.trm.measure(callback=callback)

        Parameters
        ----------
        action : Action
          Lifecycle event.
        raiseException : bool, optional
          Whether a callback rejection should raise ``KeyboardInterrupt``.

        Returns
        -------
        bool
            Callback result, or ``True`` when no callback is registered.
        """
        ok = True
        cb_data = self._callback_data
        if self._callback is not None:
            # Add source and peer
            cb_data["mode"] = f"{self.attached_to()}"
            cb_data["source"] = self
            ok = self._callback(action, cb_data)
        if not ok and raiseException:
            # Abort, same as ctrl+C
            raise KeyboardInterrupt
        return ok

    def _register_callback(self, callback: Callable):
        """
        Register a progress callback for the next operation.

        Parameters
        ----------
        callback : Callable
            Callable receiving an :class:`Action` and event-data dictionary.
        """
        self._callback = callback
