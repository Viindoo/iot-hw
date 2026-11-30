"""The UPA-Q serial scale (UTE, Taiwan).

It speaks the request and the answer of an Adam Equipment scale, at 9600 baud instead of 4800. Core ships no driver
for it: the class below is the one that finds it, by a weight line at 9600 baud, once the other serial drivers of
core have declined the port.
"""
import collections
import contextlib
import logging
import re
import time

import serial

from odoo.addons.iot_drivers.event_manager import event_manager
from odoo.addons.iot_drivers.main import drivers
from odoo.addons.iot_drivers.tools import system as core_system
from odoo.addons.viin_hw_drivers.seams.handlers import SkippedHandler

_logger = logging.getLogger(__name__)

# Core keeps no module of its handler files, and importing its scale file a second time would register its drivers
# again: the base class is taken from the drivers core has registered.
_SCALE = next(
    (driver for driver in drivers
     if driver.__name__ == 'ScaleDriver' and driver.__module__.endswith('.serial_scale_driver')),
    None)
if _SCALE is None:
    # A machine that is not a box loads none of the handler files of core: no scale, so no UPA-Q.
    if core_system.IS_TEST:
        raise SkippedHandler('core loads no scale driver on this machine')
    raise ImportError("core's scale driver is not registered: the UPA-Q scale cannot be built on it")

# The settings of a serial protocol, under the names the serial drivers of core read them by.
_Protocol = collections.namedtuple('_Protocol', (
    'name', 'baudrate', 'bytesize', 'stopbits', 'parity', 'timeout', 'writeTimeout', 'measureRegexp', 'statusRegexp',
    'commandTerminator', 'commandDelay', 'measureDelay', 'newMeasureDelay', 'measureCommand', 'emptyAnswerValid'))

UPA_Q_PROTOCOL = _Protocol(
    name='UPA-Q',
    baudrate=9600,
    bytesize=serial.EIGHTBITS,
    stopbits=serial.STOPBITS_ONE,
    parity=serial.PARITY_NONE,
    timeout=0.2,
    writeTimeout=0.2,
    measureRegexp=rb'\s*([0-9.]+)kg',
    statusRegexp=None,
    commandTerminator=b'\r\n',
    commandDelay=0.2,
    measureDelay=0.5,
    # The scale beeps every time it is asked for a weight it gave before: the delay lets the operator take the goods
    # away first.
    newMeasureDelay=5,
    measureCommand=b'P',
    emptyAnswerValid=True,
)
# How long a port is given to answer the one request of the probe, and the most it is read for.
PROBE_TIMEOUT = 1
PROBE_READ_SIZE = 64
# The scale answers only a new weight: after this many seconds without an answer the weight it gave is dropped, so
# that it is not kept for ever, and the scale has to go back to zero before it weighs again.
WEIGHT_KEPT = 10


class UpaQScaleDriver(_SCALE):
    _protocol = UPA_Q_PROTOCOL
    # Serial drivers are offered a port by decreasing priority: this one only after the drivers of core.
    priority = -1

    def __init__(self, identifier, device):
        super().__init__(identifier, device)
        self.device_name = 'UPA-Q Serial Scale'
        self.device_manufacturer = 'UTE - TAIWAN'
        self.net_weight_char = b''
        self._is_reading = False
        self._last_weight_time = 0

    def _stop_reading_action(self, data):
        """Stops asking for the scale value, and clears the one held."""
        self._is_reading = False
        self.data['result'] = 0

    def _read_weight(self):
        """Asks the scale for its weight; it answers only a weight it did not give before."""
        protocol = self._protocol
        self._connection.write(protocol.measureCommand + protocol.commandTerminator)
        match = re.search(protocol.measureRegexp, self._get_raw_response(self._connection))
        if match:
            self._last_weight_time = time.time()
            self.data.update({'result': float(match.group(1)), 'status': self._status})
        elif time.time() - self._last_weight_time > WEIGHT_KEPT:
            self.data.update({'result': 0, 'status': self._status})

    def _read_status(self, answer):
        """The scale announces no status."""

    def _take_measure(self):
        """Reads the weight and tells the pages that listen when it changed."""
        if not self._is_reading:
            time.sleep(0.5)
            return
        with self._device_lock:
            self._read_weight()
            if self.data['result'] != self.last_sent_value or self._status['status'] == self.STATUS_ERROR:
                self.last_sent_value = self.data['result']
                event_manager.device_changed(self)

    def _scale_read_hw_proxy(self):
        """The weight for the point of sale that has no IoT app: the scale gets a moment to answer."""
        time.sleep(3)
        with self._device_lock:
            self._read_weight()
        return self.data['result']

    @classmethod
    def supported(cls, device):
        """Whether a weight line comes back, at 9600 baud, to one request for the weight.

        A port that answers nothing is left to the other drivers. A UPA-Q silent for lack of a load on the pan is
        found at the next start of the box with a load on the pan.
        """
        protocol = cls._protocol
        try:
            with contextlib.closing(serial.Serial(
                    device['identifier'], baudrate=protocol.baudrate, bytesize=protocol.bytesize,
                    stopbits=protocol.stopbits, parity=protocol.parity, timeout=PROBE_TIMEOUT,
                    write_timeout=PROBE_TIMEOUT)) as connection:
                connection.write(protocol.measureCommand + protocol.commandTerminator)
                answer = connection.read(PROBE_READ_SIZE)
        except serial.SerialException:
            return False
        except Exception:  # one port's unforeseen failure is logged and must not stop the probe of the other ports
            _logger.exception('Error while probing %s with protocol %s', device, protocol.name)
            return False
        return re.search(protocol.measureRegexp, answer) is not None
