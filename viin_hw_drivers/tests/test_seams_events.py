"""What the box takes from its server over the live channel, and what it tells the server of the commands it gave."""
import inspect
import json
import types
from unittest import mock

import common
import services_common as box

CREDENTIAL = 'suite-credential-events'
DEVICE = 'box_suite_events_device'
SERVER_ADDRESS = 'http://192.0.2.99'
# The messages of the server that a box does not obey, each as the payload core reads for it.
OTHER_MESSAGES = {
    'server_update': {'server_url': SERVER_ADDRESS},
    'server_clear': {},
    'restart_odoo': {'session_id': 'box-suite-restart'},
    'remote_debug': {'token': 'box-suite-tunnel'},
    'webrtc_offer': {'offer': {}},
    'test_connection': {'session_id': 'box-suite-test'},
    'bundle_changed': {},
}


class LiveChannelCase(common.BoxCase):
    """A box that holds its server, and the client of the live channel core would have made for it."""

    def setUp(self):
        super().setUp()
        client_class = inspect.unwrap(common.core('websocket_client').WebsocketClient)
        self.client = client_class.__new__(client_class)
        self.client.last_message_id = 0
        self.identifier = common.box_identifier()
        self.device = box.plug(DEVICE)
        self.addCleanup(common.core('main').iot_devices.pop, DEVICE, None)

    def message(self, kind, number, payload, identifier=None):
        return {'id': number, 'message': {'type': kind, 'payload': {
            'iot_identifiers': [identifier or self.identifier], **payload}}}

    def command(self, number, session, identifier=None):
        return self.message('iot_action', number, {
            'device_identifiers': [DEVICE], 'session_id': session, 'action_unique_id': session,
            'action': 'box_suite'}, identifier)

    def receive(self, *messages):
        self.client.on_message(None, json.dumps(list(messages)))


class TestMessagesOfTheServer(LiveChannelCase):

    def setUp(self):
        super().setUp()
        self.keep = common.save_state()
        self.addCleanup(common.restore_state, self.keep)
        helpers = common.core('tools.helpers')
        self.acted = []
        for name in ('disconnect_from_server', 'toggle_remote_connection', 'check_network', 'update_conf'):
            self.enterContext(mock.patch.object(
                helpers, name, lambda *arguments, name=name, **options: self.acted.append(name)))
        self.enterContext(mock.patch.object(common.core('websocket_client'), 'send_to_controller',
                                            lambda *arguments, **options: self.acted.append('send_to_controller')))
        checks = []
        common.layer('seams.startup').set_update_check(lambda: checks.append(1))
        self.addCleanup(common.layer('seams.startup').set_update_check, lambda: None)
        self.checks = checks

    def test_box_obeys_none_of_the_other_messages_of_its_server(self):
        messages = [self.message(kind, number, payload) for number, (kind, payload) in enumerate(
            OTHER_MESSAGES.items(), start=1)]

        self.receive(*messages)

        self.assertEqual(self.acted, [])
        self.assertEqual(self.checks, [])
        self.assertEqual(common.restarts, [])

    def test_box_logs_one_line_for_each_kind_of_message_it_ignores(self):
        messages = [self.message(kind, number, payload) for number, (kind, payload) in enumerate(
            OTHER_MESSAGES.items(), start=1)]

        with self.assertLogs('odoo.addons.viin_hw_drivers.seams.reporting', 'INFO') as logged:
            self.receive(*messages)

        lines = [record.getMessage() for record in logged.records]
        for kind in OTHER_MESSAGES:
            with self.subTest(kind=kind):
                self.assertEqual(len([line for line in lines if kind in line]), 1, lines)

    def test_box_keeps_the_number_of_the_last_message_it_ignored_for_its_next_connection(self):
        self.receive(self.message('server_update', 41, OTHER_MESSAGES['server_update']))

        self.assertEqual(self.client.last_message_id, 41)

    def test_command_for_a_device_is_obeyed_beside_the_messages_the_box_ignores(self):
        self.receive(self.message('server_clear', 1, {}), self.command(2, 'box-suite-command-1'))

        self.assertEqual(self.device.asked, ['box_suite'])
        self.assertEqual(self.acted, [])
        self.assertEqual(self.client.last_message_id, 2)

    def test_command_for_another_box_is_left_to_that_box(self):
        self.receive(self.command(1, 'box-suite-command-2', identifier='another-box'))

        self.assertEqual(self.device.asked, [])


class TestWhatTheBoxTellsItsServerOfACommand(LiveChannelCase):

    def setUp(self):
        super().setUp()
        self.server = box.LiveChannelServer(channel='')
        self.addCleanup(self.server.close)
        self.keep = common.save_state()
        self.addCleanup(common.restore_state, self.keep)
        common.store_box_configuration(remote_server=self.server.url, token=CREDENTIAL)
        helpers = common.core('tools.helpers')
        self.enterContext(mock.patch.object(helpers, 'get_ip', lambda: '192.0.2.10'))
        self.events = common.core('event_manager').event_manager

    def told(self):
        return self.server.completions()

    def test_event_of_a_device_that_ends_no_command_of_the_server_is_told_to_nobody(self):
        self.events.device_changed(self.device)
        self.events.device_changed(self.device, {'session_id': 'a-page-of-the-server'})

        self.assertEqual(self.told(), [])

    def test_event_that_ends_a_command_of_the_server_is_told_with_the_credential_and_the_command(self):
        self.receive(self.command(1, 'box-suite-command-3'))

        told = self.told()
        self.assertTrue(told)
        for completion in told:
            self.assertEqual((completion['token'], completion['print_id']), (CREDENTIAL, 'box-suite-command-3'))
            self.assertEqual(completion['iot_box_identifier'], self.identifier)
        self.assertIn('success', [completion.get('status') for completion in told])

    def test_command_the_server_gave_another_box_makes_this_box_tell_nothing(self):
        self.receive(self.command(1, 'box-suite-command-4', identifier='another-box'))

        self.events.device_changed(self.device, {'session_id': 'box-suite-command-4'})

        self.assertEqual(self.told(), [])

    def test_box_without_a_credential_tells_nothing(self):
        common.store_box_configuration(token='')
        self.receive(self.command(1, 'box-suite-command-5'))

        self.assertEqual(self.told(), [])


class TestStatusOfAPrintJob(LiveChannelCase):
    """The status of a print job answers the command that printed it, not the last one the printer was given."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        common.load_core_handlers(start=('PrinterInterface',))

    def setUp(self):
        super().setUp()
        self.server = box.LiveChannelServer(channel='')
        self.addCleanup(self.server.close)
        self.keep = common.save_state()
        self.addCleanup(common.restore_state, self.keep)
        common.store_box_configuration(remote_server=self.server.url, token=CREDENTIAL)
        self.enterContext(mock.patch.object(common.core('tools.helpers'), 'get_ip', lambda: '192.0.2.10'))
        [self.printer] = box.wait_for_devices(box.RECEIPT_PRINTER)

    def test_job_that_ends_is_told_with_the_command_that_printed_it(self):
        from cups import IPP_JOB_COMPLETED

        self.receive(self.command(1, 'box-suite-first'), self.command(2, 'box-suite-second'))
        self.server.happened.clear()
        job = 4242
        self.printer.job_ids.append(job)
        self.printer.job_action_ids[job] = 'box-suite-first'
        self.printer.data['owner'] = 'box-suite-second'
        self.enterContext(mock.patch.object(self.printer, 'conn', types.SimpleNamespace(
            getJobAttributes=lambda *arguments, **options: {'job-state': IPP_JOB_COMPLETED})))

        self.printer._check_job_status(job)

        told = self.told_of_the_printer()
        self.assertEqual([completion['print_id'] for completion in told], ['box-suite-first'])
        self.assertEqual(told[0]['status'], 'success')

    def told_of_the_printer(self):
        return [completion for completion in self.server.completions()
                if completion.get('device_identifier') == box.RECEIPT_PRINTER]
