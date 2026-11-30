"""The UPA-Q scale (UpaQScaleDriver): built on the scale driver of core, found at 9600 baud by a weight line, a
Toledo left to the driver of core, core's own scale classes untouched. The serial ports are scripted doubles."""
import sys
import threading
import time
from unittest import mock

import serial

import common

UPA_Q_PORT = '/dev/ttyBoxUpaQ'
ADAM_PORT = '/dev/ttyBoxAdam'
TOLEDO_PORT = '/dev/ttyBoxToledo'
BROKEN_PORT = '/dev/ttyBoxBroken'
UPA_Q_MODULE = 'odoo.addons.viin_hw_drivers.iot_handlers.drivers.upa_q_scale_driver'
REQUEST = b'P\r\n'
WEIGHT_LINE = b'  1.234kg\r\n'
STABLE_LINE = b'  1.250kg\r\n'
TOLEDO_PROBE = b'Ehello'
TOLEDO_ANSWER = b'\x02E\rhello'


class ScriptedPorts:
    """Serial ports whose scale answers the request for the weight with a script, at one speed only.

    Entering the object replaces `serial.Serial`; every request written is kept in `writes` as
    (path, baudrate, data).
    """

    def __init__(self):
        self.scripts = {}
        self.writes = []
        self._lock = threading.Lock()

    def script(self, path, baudrate, request, answer):
        self.scripts[path] = (baudrate, request, answer)

    def silence(self, path):
        self.scripts.pop(path, None)

    def writes_to(self, path, data):
        return [write for write in self.writes if write[0] == path and write[2] == data]

    def __enter__(self):
        patch = mock.patch.object(serial, 'Serial', self._open)
        patch.start()
        self._patch = patch
        return self

    def __exit__(self, *error):
        self._patch.stop()

    def _open(self, path, baudrate=9600, **_settings):
        if path == BROKEN_PORT:
            raise serial.SerialException(f'could not open port {path}')
        return _Port(self, path, baudrate)


class _Port:
    def __init__(self, ports, path, baudrate):
        self._ports, self.path, self.baudrate = ports, path, baudrate
        self._pending = b''
        self.is_open = True

    def isOpen(self):
        return self.is_open

    def close(self):
        self.is_open = False

    def reset_input_buffer(self):
        self._pending = b''

    def write(self, data):
        with self._ports._lock:
            self._ports.writes.append((self.path, self.baudrate, bytes(data)))
        speed, request, answer = self._ports.scripts.get(self.path, (None, None, b''))
        if speed == self.baudrate and bytes(data).startswith(request):
            self._pending += answer
        return len(data)

    def read(self, size=1):
        taken, self._pending = self._pending[:size], self._pending[size:]
        return taken

    def read_until(self, terminator=b'\n', size=None):
        end = self._pending.find(terminator)
        end = len(self._pending) if end < 0 else end + len(terminator)
        return self.read(end)


class UpaQCase(common.BoxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        common.load_core_handlers()

    def setUp(self):
        super().setUp()
        self.ports = ScriptedPorts()
        self.ports.__enter__()
        self.addCleanup(self.ports.__exit__)
        self.main = common.core('main')

    def plug(self, path):
        """Offer the port `path` to the serial interface of the box.

        :return: the device taken, ``None`` when no driver takes it
        """
        interface = self.main.interfaces['SerialInterface']()
        interface.update_iot_devices({path: {'identifier': path}})
        self.addCleanup(self.main.unsupported_devices.pop, path, None)
        device = self.main.iot_devices.get(path)
        if device:
            self.addCleanup(self.unplug, path)
        return device

    def unplug(self, path):
        device = self.main.iot_devices.get(path)
        if device:
            device.disconnect()

    def serial_drivers(self):
        return [driver.__name__ for driver in self.main.interfaces['SerialInterface']().drivers
                if driver.connection_type == 'serial']

    def read_once(self, device):
        """Read the weight as the point of sale does.

        :return: the weight the scale then holds
        """
        device.action({'action': 'read_once'})
        return device.data['result']


class TestScaleThatAnswersAtNineThousandSixHundred(UpaQCase):

    def setUp(self):
        super().setUp()
        self.ports.script(UPA_Q_PORT, 9600, REQUEST, WEIGHT_LINE)

    def test_scale_is_found_as_a_upa_q_scale_of_ute_taiwan(self):
        device = self.plug(UPA_Q_PORT)

        self.assertEqual(type(device).__name__, 'UpaQScaleDriver')
        self.assertEqual(
            (device.device_type, device.device_name, device.device_manufacturer),
            ('scale', 'UPA-Q Serial Scale', 'UTE - TAIWAN'))

    def test_weight_the_scale_answers_is_the_weight_the_point_of_sale_reads(self):
        device = self.plug(UPA_Q_PORT)

        self.assertEqual(self.read_once(device), 1.234)

    def test_scale_that_holds_a_stable_weight_of_one_kilogram_and_a_quarter_reads_one_and_a_quarter(self):
        self.ports.script(UPA_Q_PORT, 9600, REQUEST, STABLE_LINE)
        device = self.plug(UPA_Q_PORT)

        self.assertEqual(self.read_once(device), 1.25)

    def test_scale_asked_to_stop_reading_holds_a_weight_of_zero(self):
        device = self.plug(UPA_Q_PORT)
        self.read_once(device)

        device.action({'action': 'stop_reading'})

        self.assertEqual(device.data['result'], 0)
        self.assertFalse(device._is_reading)

    def test_scale_does_not_read_by_itself_until_it_is_asked_to_start_reading(self):
        device = self.plug(UPA_Q_PORT)

        self.assertFalse(device._is_reading)
        device.action({'action': 'start_reading'})
        self.assertTrue(device._is_reading)

    def test_scale_that_answers_nothing_keeps_the_weight_it_gave_for_a_few_seconds_then_drops_it(self):
        device = self.plug(UPA_Q_PORT)
        self.read_once(device)
        self.ports.silence(UPA_Q_PORT)

        self.assertEqual(self.read_once(device), 1.234)
        device._last_weight_time = time.time() - sys.modules[UPA_Q_MODULE].WEIGHT_KEPT - 1
        self.assertEqual(self.read_once(device), 0)

    def test_scale_answers_to_the_request_for_the_weight_only(self):
        device = self.plug(UPA_Q_PORT)

        self.read_once(device)

        self.assertEqual(self.ports.writes_to(UPA_Q_PORT, REQUEST)[-1][1], 9600)


class TestScaleThatDoesNotAnswerAtNineThousandSixHundred(UpaQCase):

    def test_scale_that_speaks_at_4800_is_taken_by_no_driver_core_has_none_for_it(self):
        self.ports.script(ADAM_PORT, 4800, REQUEST, WEIGHT_LINE)

        self.assertIsNone(self.plug(ADAM_PORT))
        self.assertEqual([write[1] for write in self.ports.writes_to(ADAM_PORT, REQUEST)], [9600])

    def test_toledo_is_still_a_toledo_and_is_not_asked_for_a_weight_at_9600(self):
        self.ports.script(TOLEDO_PORT, 9600, TOLEDO_PROBE, TOLEDO_ANSWER)

        device = self.plug(TOLEDO_PORT)

        self.assertEqual(type(device).__name__, 'Toledo8217Driver')
        self.assertEqual(self.ports.writes_to(TOLEDO_PORT, REQUEST), [])

    def test_port_that_cannot_be_opened_is_taken_by_no_scale(self):
        self.assertIsNone(self.plug(BROKEN_PORT))

    def test_upa_q_that_stays_silent_is_found_again_with_a_load_on_the_pan_after_a_restart(self):
        self.assertIsNone(self.plug(UPA_Q_PORT))

        # A load on the pan, and the box restarted: the interface probes the port again.
        self.ports.script(UPA_Q_PORT, 9600, REQUEST, WEIGHT_LINE)
        device = self.plug(UPA_Q_PORT)

        self.assertEqual(type(device).__name__, 'UpaQScaleDriver')


class TestScaleDriversOfCore(UpaQCase):

    def scale_driver(self, name):
        return next(driver for driver in self.main.drivers if driver.__name__ == name)

    def test_serial_drivers_are_offered_a_port_by_priority_toledo_first_and_the_upa_q_after_it(self):
        order = self.serial_drivers()

        self.assertLess(order.index('Toledo8217Driver'), order.index('UpaQScaleDriver'))
        self.assertLess(self.scale_driver('UpaQScaleDriver').priority, self.scale_driver('Toledo8217Driver').priority)

    def test_core_registers_each_scale_driver_once_and_has_no_adam_driver(self):
        names = [driver.__name__ for driver in self.main.drivers]

        self.assertEqual([names.count(name) for name in ('Toledo8217Driver', 'UpaQScaleDriver')], [1, 1])
        self.assertNotIn('AdamEquipmentDriver', names)

    def test_upa_q_driver_is_a_scale_driver_of_core_with_a_protocol_of_its_own(self):
        upa_q = self.scale_driver('UpaQScaleDriver')

        self.assertTrue(issubclass(upa_q, self.scale_driver('ScaleDriver')))
        self.assertIsNot(upa_q._protocol, self.scale_driver('Toledo8217Driver')._protocol)
        self.assertEqual((upa_q._protocol.baudrate, upa_q._protocol.name), (9600, 'UPA-Q'))

    def test_toledo_that_core_stops_reading_keeps_the_weight_it_holds(self):
        scale = self.plug_toledo()

        scale.data['result'] = 5.0
        scale.action({'action': 'stop_reading'})

        self.assertEqual((scale._is_reading, scale.data['result']), (False, 5.0))

    def plug_toledo(self):
        self.ports.script(TOLEDO_PORT, 9600, TOLEDO_PROBE, TOLEDO_ANSWER)
        return self.plug(TOLEDO_PORT)


class TestUpaQDriverIsLoadedByTheLayer(UpaQCase):

    def test_handler_file_of_the_upa_q_scale_is_loaded_without_failure(self):
        files = common.layer('seams.handlers').handler_files()

        self.assertIn('drivers/upa_q_scale_driver.py', files['layer'])
        self.assertEqual([failure for failure in files['failed'] if 'upa_q' in failure['file']], [])
