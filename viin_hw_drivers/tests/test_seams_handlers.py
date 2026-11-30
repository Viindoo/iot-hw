"""The device handlers the box loads, the status ticket of a printer, the owner of a device, the answer to an
action that failed, and the verification of the servers core calls."""
import inspect
import tempfile
import time
import types
from unittest import mock

import requests
import serial
import websocket

import common
import services_common as box

CREDENTIAL = 'suite-credential-handlers'
SESSION = 'box-suite-station'
REQUEST = 'box-suite-request-1'
SEAMS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 18, 25, 28, 29, 30)

LAYER_DEVICE = 'box_suite_device'
PAGE_DEVICE = 'box_suite_page_device'
# Handler files the layer may hold: an interface that finds one device, the driver of that device, and a file
# that cannot be loaded.
LAYER_HANDLERS = {
    'viin_hw_drivers/iot_handlers/interfaces/BoxSuiteInterface_L.py': '''
from odoo.addons.iot_drivers.interface import Interface


class BoxSuiteInterface(Interface):
    connection_type = 'box_suite'
    _loop_delay = 1

    def get_devices(self):
        return {'box_suite_device': {'kind': 'box_suite'}}
''',
    'viin_hw_drivers/iot_handlers/drivers/BoxSuiteDriver_L.py': '''
from odoo.addons.iot_drivers.driver import Driver


class BoxSuiteDriver(Driver):
    connection_type = 'box_suite'

    def __init__(self, identifier, device):
        super().__init__(identifier, device)
        self.device_type = 'keyboard'
        self.device_name = 'Box suite device'
        self._actions.update({'box_suite': lambda data: None})

    @classmethod
    def supported(cls, device):
        return True

    def run(self):
        self._stopped.wait()
''',
    'viin_hw_drivers/iot_handlers/drivers/BoxSuiteBroken_L.py': '''
raise ImportError('a handler file the box cannot load')
''',
}
BROKEN_LAYER_FILE = 'drivers/BoxSuiteBroken_L.py'
# A file of core's handlers that cannot be loaded once an update changed it.
CORE_FILE_THAT_FAILS = {'from functools import reduce': 'from functools import reduce\nraise ImportError("box suite")'}
BROKEN_CORE_FILE = 'drivers/l10n_ke_edi_serial_driver.py'
# What core's status ticket says that names its vendor or its own box.
CORE_VENDOR_NAME = b'Odoo'
BOX_NAME = b'Viindoo IoT Box'
# The scale of a box whose port never opened, and the page that asks it for a weight.
FAILING_SCALE = 'box_suite_failing_scale'
WORKING_SCANNER = 'box_suite_working_scanner'
FAILING_ACTION = 'read_once'
FAILING_MESSAGE = 'could not open the port of the scale'
# The network interfaces of a box that has none but its loopback, as the printer driver of core reads them.
NO_NETWORK = types.SimpleNamespace(AF_INET=2, interfaces=lambda: [], ifaddresses=lambda _interface: {})


def _drivers_line():
    lines = common.layer('selftest').run(wait=0)['lines']
    line = next(line for line in lines if line['id'] == 'drivers')
    return [line['state'], line['reason']]


def start_with_handler_files_of_the_layer():
    """Start a box whose layer holds LAYER_HANDLERS.

    :return: its ``devices``, the handler files it could not load (``failed``) and the ``drivers_line`` of the self-test
    """
    common.start(box.with_layer_files(LAYER_HANDLERS))
    try:
        box.wait_for_devices(LAYER_DEVICE, timeout=30)
    except AssertionError:
        pass
    return {
        'devices': sorted(common.core('main').iot_devices),
        'failed': common.layer('seams.handlers').handler_files()['failed'],
        'drivers_line': _drivers_line(),
    }


def start_with_a_handler_file_of_core_that_cannot_be_loaded():
    """Start a box whose core holds a handler file that cannot be loaded.

    :return: the files it lists as ``failed`` and the ``drivers_line`` of the self-test
    """
    common.start(common.configuration_file(tempfile.mkdtemp(prefix='box-suite-'), core_changes=CORE_FILE_THAT_FAILS))
    handlers = common.layer('seams.handlers')
    common.load_core_handlers()
    return {'failed': handlers.handler_files()['failed'], 'drivers_line': _drivers_line()}


def take_the_device(session):
    """Start a box whose layer holds LAYER_HANDLERS and have the station `session` use its device."""
    common.start(box.with_layer_files(LAYER_HANDLERS))
    box.wait_for_devices(LAYER_DEVICE)
    return common.call_route('/iot_drivers/action', session_id=session, device_identifier=LAYER_DEVICE,
                             data={'action': 'box_suite'})


def owner_after_a_restart():
    """Start the box of `take_the_device` again.

    :return: the owner its device has
    """
    common.start(box.with_layer_files(LAYER_HANDLERS))
    [device] = box.wait_for_devices(LAYER_DEVICE)
    return device.data.get('owner')


class TestHandlerFilesOfTheLayer(common.BoxStateCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.happened = common.in_new_process(start_with_handler_files_of_the_layer)

    def test_device_a_handler_file_of_the_layer_finds_is_a_device_of_the_box(self):
        self.assertIn(LAYER_DEVICE, self.happened['devices'])

    def test_handler_file_of_the_layer_that_cannot_be_loaded_is_named_as_failed(self):
        failed = {(failure['file'], failure['origin']) for failure in self.happened['failed']}

        self.assertIn((BROKEN_LAYER_FILE, 'layer'), failed)

    def test_self_test_names_the_drivers_as_the_failing_layer(self):
        self.assertEqual(self.happened['drivers_line'], ['failed', 'failed_to_load'])


class TestHandlerFileOfCoreThatCannotBeLoaded(common.BoxStateCase):

    def test_handler_file_of_core_that_cannot_be_loaded_is_named_as_failed(self):
        happened = common.in_new_process(start_with_a_handler_file_of_core_that_cannot_be_loaded)

        failed = {(failure['file'], failure['origin']) for failure in happened['failed']}
        self.assertIn((BROKEN_CORE_FILE, 'core'), failed)
        self.assertEqual(happened['drivers_line'], ['failed', 'failed_to_load'])


class TestServerCallsOfCore(common.BoxCase):
    """Every module of core and every handler file calls its server through `requests`, which the layer verifies."""

    def send(self, server):
        return requests.post(f'{server.url}/iot/box_suite', json={}, timeout=10)

    def test_call_of_core_reaches_nothing_when_nobody_vouches_for_the_certificate_of_the_server(self):
        server = self.server(certificate=common.make_certificate('localhost'))
        common.store_box_configuration(remote_server=server.url, token=CREDENTIAL)

        with self.assertRaises(requests.exceptions.SSLError):
            self.send(server)

        self.assertEqual(server.requests, [])

    def test_call_of_core_reaches_the_server_whose_certificate_the_installer_trusted(self):
        certificate = common.make_certificate('localhost')
        server = self.box_with_server(CREDENTIAL, certificate=certificate)

        self.send(server)

        self.assertEqual(len([request for request in server.requests if request['path'] == '/iot/box_suite']), 1)

    def test_certificate_the_installer_trusted_vouches_for_no_other_host(self):
        certificate = common.make_certificate('localhost')
        self.box_with_server(CREDENTIAL, certificate=certificate)
        other = self.server(certificate=certificate)

        with self.assertRaises(requests.exceptions.SSLError):
            requests.post(f'{other.url}/iot/box_suite', json={}, timeout=10)

        self.assertEqual(other.requests, [])


class TestLiveChannelTrust(common.BoxCase):
    """The live channel is verified against the certificates the installer trusted for the server, and no other."""

    def asked_for_the_connection(self, url):
        """Run the live channel of core against `url` and give the TLS options it connected with."""
        found = {}

        class Recorder:
            def __init__(self, *arguments, **options):
                found.update(options)
                # Stops the attempt before any connection; run_forever of the pinned websocket-client absorbs it.
                raise OSError('box suite: no connection')

        app = websocket.WebSocketApp(url)
        with mock.patch.object(websocket._app, 'WebSocket', Recorder):
            app.run_forever()
        return found.get('sslopt') or {}

    def test_live_channel_of_a_trusted_server_is_verified_with_the_certificates_the_installer_trusted(self):
        certificate = common.make_certificate('localhost')
        server = self.box_with_server(CREDENTIAL, certificate=certificate)

        sslopt = self.asked_for_the_connection(server.url.replace('https', 'wss', 1) + '/websocket')

        self.assertEqual(sslopt.get('ca_certs'), common.layer('trust').ca_bundle_path())
        self.assertNotEqual(sslopt.get('ca_certs'), common.layer('trust').PUBLIC_AUTHORITIES)

    def test_live_channel_to_another_host_is_verified_with_the_public_authorities_only(self):
        certificate = common.make_certificate('localhost')
        self.box_with_server(CREDENTIAL, certificate=certificate)

        sslopt = self.asked_for_the_connection('wss://192.0.2.77/websocket')

        self.assertEqual(sslopt.get('ca_certs'), common.layer('trust').PUBLIC_AUTHORITIES)


class TestStatusTicket(common.BoxCase):
    """The status ticket a receipt printer prints as it is asked, and as the box page tests it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        common.load_core_handlers(start=('PrinterInterface',))

    def setUp(self):
        super().setUp()
        [self.printer] = box.wait_for_devices(box.RECEIPT_PRINTER)
        self.driver_file = inspect.unwrap(type(self.printer).__init__).__globals__

    def printed_status(self):
        before = box.print_jobs(box.RECEIPT_PRINTER)
        # Core prints the ticket of a printer that is not on a USB port only when an action asks for it.
        self.printer.print_status({'action': 'status'})
        return box.new_print_job(box.RECEIPT_PRINTER, before)

    def test_status_ticket_names_the_box_a_viindoo_box_and_names_no_vendor_of_core(self):
        printed = self.printed_status()

        self.assertIn(BOX_NAME, printed)
        self.assertNotIn(CORE_VENDOR_NAME, printed)

    def test_receipt_printer_tested_from_the_box_page_prints_a_ticket_that_names_no_vendor_of_core(self):
        before = box.print_jobs(box.RECEIPT_PRINTER)

        answer = self.call(box.DEVICE_TEST, device_identifier=box.RECEIPT_PRINTER)

        printed = box.new_print_job(box.RECEIPT_PRINTER, before)
        self.assertEqual(answer['status'], 'ok', answer)
        self.assertIn(BOX_NAME, printed)
        self.assertNotIn(CORE_VENDOR_NAME, printed)

    def test_status_ticket_of_a_box_without_a_network_names_no_vendor_of_core(self):
        with mock.patch.dict(self.driver_file, ni=NO_NETWORK):
            printed = self.printed_status()

        self.assertIn(BOX_NAME, printed)
        self.assertNotIn(CORE_VENDOR_NAME, printed)


class TestOwnerOfADevice(common.BoxStateCase):

    def test_device_is_given_back_to_the_station_that_used_it_after_a_restart_of_the_box_service(self):
        box.keep_files(self, box.OWNERS_FILE)
        box.OWNERS_FILE.unlink(missing_ok=True)

        self.assertIs(common.in_new_process(take_the_device, session=SESSION), True)
        self.assertEqual(common.in_new_process(owner_after_a_restart), SESSION)


class TestWhatAPageOfTheServerGetsFromADevice(common.BoxCase):

    def test_action_of_a_page_gives_its_owner_and_its_request_back_in_the_event_of_the_device(self):
        box.keep_files(self, box.OWNERS_FILE)
        box.plug(PAGE_DEVICE)
        self.addCleanup(common.core('main').iot_devices.pop, PAGE_DEVICE, None)
        since = time.time()

        answer = self.call('/iot_drivers/action', session_id=SESSION, device_identifier=PAGE_DEVICE,
                           data={'action': 'read_once', 'viin_iot_request': REQUEST})
        event = self.call('/iot_drivers/event', listener={
            'session_id': SESSION, 'devices': [PAGE_DEVICE], 'last_event': since})

        self.assertIs(answer, True)
        self.assertEqual(event['owner'], SESSION)
        self.assertEqual(event['viin_iot_request'], REQUEST)


class TestActionOnADeviceThatFails(common.BoxCase):
    """A device whose port never opened: the page that asks it for a weight reads an answer, and the scanner works."""

    def setUp(self):
        super().setUp()
        box.keep_files(self, box.OWNERS_FILE)
        main = common.core('main')
        scale = box.plug(FAILING_SCALE, 'scale')
        box.plug(WORKING_SCANNER)
        for identifier in (FAILING_SCALE, WORKING_SCANNER):
            self.addCleanup(main.iot_devices.pop, identifier, None)

        def read_once(data):
            raise serial.SerialException(FAILING_MESSAGE)

        scale._actions[FAILING_ACTION] = read_once

    def ask(self, identifier, action):
        return self.request(
            '/iot_drivers/action',
            {'session_id': SESSION, 'device_identifier': identifier, 'data': {'action': action}})

    def test_action_that_fails_is_answered_to_the_page_as_an_event_with_the_status_error(self):
        since = time.time()

        response = self.ask(FAILING_SCALE, FAILING_ACTION)
        event = self.call('/iot_drivers/event', listener={
            'session_id': SESSION, 'devices': [FAILING_SCALE], 'last_event': since})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), '*')
        self.assertEqual(event['status'], 'error')
        self.assertEqual(event['result'], FAILING_MESSAGE)

    def test_scanner_keeps_adding_items_after_the_scale_failed(self):
        self.ask(FAILING_SCALE, FAILING_ACTION)

        answer = self.ask(WORKING_SCANNER, 'box_suite')

        self.assertIs(answer.get_json().get('result'), True)
        self.assertEqual(common.core('main').iot_devices[WORKING_SCANNER].asked, ['box_suite'])

    def test_station_that_asked_a_failing_device_is_still_its_owner(self):
        self.ask(FAILING_SCALE, FAILING_ACTION)

        self.assertEqual(common.layer('seams.handlers').device_owner(FAILING_SCALE), SESSION)


class TestHandlerFilesSeamMoved(common.MovedSeamCase):
    number = 4
    core_changes = {'def load_iot_handlers():': 'def load_iot_handlers(reload=False):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 4)


class TestPrintsOfCore(common.BoxCase):
    """What a print of core does to the print server: core names each document it starts "Odoo print job", and the
    print server of Debian 12 in its version 2.4.2-3+deb12u10 ends when it starts a document named with a space."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        common.load_core_handlers(start=('PrinterInterface',))

    def test_print_of_core_reaches_the_printer_and_the_print_server_keeps_running(self):
        [printer] = box.wait_for_devices(box.OFFICE_PRINTER)
        before = box.print_jobs(box.OFFICE_PRINTER)

        printer.print_raw(b'ticket')

        self.assertEqual(box.new_print_job(box.OFFICE_PRINTER, before), b'ticket')
        self.assertTrue(box.print_server_runs())

    def test_connection_of_the_printer_driver_starts_each_document_under_a_name_with_no_whitespace(self):
        started = []

        class Connection:
            def startDocument(self, printer, job_id, document_name, document_format, last_document):  # noqa: N802
                started.append(document_name)

        named = common.layer('seams.handlers')._connection_naming_documents_without_spaces(Connection)
        named().startDocument('queue', 1, ' Odoo print\tjob ', 'application/octet-stream', 1)
        named().startDocument('queue', 1, 'ticket', 'application/octet-stream', 1)

        self.assertEqual(started, ['Odoo-print-job', 'ticket'])
        [printer] = box.wait_for_devices(box.OFFICE_PRINTER)
        self.assertIs(getattr(type(printer.conn), 'viin_document_names', False), True)


class TestPrintDocumentNameSeamMoved(common.MovedSeamCase):
    number = 31
    core_changes = {'self.conn = Connection()': "self.conn = __import__('cups').Connection()"}
    other_seams = SEAMS


class TestPrintDocumentNameSeamNeededNoMore(common.BoxStateCase):
    """Core that names its documents without a space leaves the seam nothing to do, and the box stays whole."""

    start_options = {'core_changes': {
        "job_id, 'Odoo print job', CUPS_FORMAT_AUTO, 1)": "job_id, 'Odoo-print-job', CUPS_FORMAT_AUTO, 1)"}}

    def test_seam_reports_that_it_is_not_needed_and_the_box_is_whole(self):
        integrity = self.started_box()['integrity']

        self.assertEqual(common.seam_states(integrity).get(31), 'not_needed')
        self.assertIs(integrity['ok'], True)


class TestStatusTicketSeamMoved(common.MovedSeamCase):
    number = 19
    core_changes = {'To Odoo server:': 'To the server:'}
    other_seams = SEAMS


class TestDeviceOwnerSeamMoved(common.MovedSeamCase):
    number = 15
    core_changes = {'def action(self, session_id, device_identifier, data):':
                    'def action(self, session_id, device_identifier, data, options=None):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 15)
