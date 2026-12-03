"""What the server learns of the box, and the live channel of the box."""
import tempfile
import threading
import time

import common
import services_common as box

CREDENTIAL = 'suite-credential-reports'
DEVICE = 'box_suite_device'
OWN_NAME = 'box.shop.example'
# The seams the box applies once it has started; a test of this file moves one of them.
SEAMS = (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 15, 18)
# The software box has no network: core finds the box at an address of the site, as it does on one.
SITE_ADDRESS = '192.0.2.50'
CORE_FINDS_AN_ADDRESS = {
    'def get_ip():': f'def get_ip():\n    return {SITE_ADDRESS!r}\n\n\ndef _address_of_the_machine():'}


def start_on_a_network():
    """Start the box in this process, at an address of the site."""
    common.start(common.configuration_file(tempfile.mkdtemp(prefix='box-suite-'), core_changes=CORE_FINDS_AN_ADDRESS))


def report_changes_made_while_the_server_is_down(port):
    """Start a box whose server is down, change its devices and its address, then bring the server up.

    :return: ``first_report``, the devices and the address the server got first once it was up, and
        ``tried_meanwhile``, whether the box tried to tell the server while it was down
    :rtype: dict
    """
    start_on_a_network()
    reporting = common.layer('reporting')
    # The suite shortens the longest wait between two tries of the box.
    reporting.RETRY_LONGEST = 2
    changed_at = time.time()
    box.plug(DEVICE)
    common.store_box_configuration(viin_box_address=OWN_NAME)
    # Wait for two looks of core at its devices and its address, so that both changes are seen.
    time.sleep(7)
    common.wait_until(lambda: (reporting.outcome()['at'] or 0) > changed_at, 'the box to report the change')
    tried = reporting.outcome()['state'] == reporting.UNREACHABLE
    server = box.LiveChannelServer(port=port, channel='')
    common.wait_until(server.reports, 'the server to hear from the box', 60)
    first = server.reports()[0]
    return {'tried_meanwhile': tried,
            'first_report': {'devices': sorted(first['devices']), 'ip': first['iot_box']['ip']}}


def bring_the_server_up_after_the_box_started(port):
    """Start a box whose server is down, then bring the server up.

    :return: ``channel_before``, the state of the live channel before the server was up; ``subscribed``, whether the
        box subscribed to its live channel; ``restarts``, how often the box asked for a restart of the box service
    :rtype: dict
    """
    start_on_a_network()
    reporting = common.layer('reporting')
    reporting.RETRY_LONGEST = 2
    before = reporting.channel()['state']
    server = box.LiveChannelServer(port=port)
    try:
        common.wait_until(server.subscriptions, 'the box to subscribe to its live channel', 60)
    except AssertionError:
        pass
    return {'channel_before': before, 'subscribed': bool(server.subscriptions()), 'restarts': len(common.restarts)}


def reconnect_the_live_channel(port):
    """Start a box beside its server and have the server drop the live channel.

    :return: ``after_drop``, what the server received after it dropped the channel until the box subscribed again,
        in order, each as ``('report', devices reported)`` or ``('subscribe', '')``
    :rtype: dict
    """
    server = box.LiveChannelServer(port=port)
    start_on_a_network()
    common.wait_until(server.subscriptions, 'the box to subscribe to its live channel', 60)
    box.plug(DEVICE)
    common.wait_until(lambda: any(DEVICE in report['devices'] for report in server.reports()), 'the new device')
    server.drop()
    common.wait_until(lambda: server.kinds()[server.kinds().index('drop'):].count('subscribe'),
                      'the box to subscribe again', 60)
    after = server.happened[server.kinds().index('drop') + 1:]
    return {'after_drop': [(kind, sorted(what['devices']) if kind == 'report' else '') for kind, what in after]}


def receive_a_channel_once_connected(port):
    """Start a box beside a server that gives it no channel, then have the server give one.

    :return: ``subscribed_to``, the channels the box subscribed to, in order
    :rtype: dict
    """
    server = box.LiveChannelServer(port=port, channel='')
    start_on_a_network()
    common.layer('reporting').RETRY_LONGEST = 2
    common.wait_until(server.subscriptions, 'the box to subscribe to its live channel', 60)
    server.channel = 'box-suite-given-later'
    common.layer('reporting').request_report()
    common.wait_until(
        lambda: any('box-suite-given-later' in subscription['channels'] for subscription in server.subscriptions()),
        'the box to subscribe to the channel the server gave', 60)
    return {'subscribed_to': [subscription['channels'] for subscription in server.subscriptions()]}


def count_the_live_channel_clients_once_the_device_loop_runs(port, live):
    """Start a box beside its server, and count the live channel clients it runs once core is in its device loop.

    :param live: whether the server has a live channel to connect to
    :return: ``clients``, the threads of the live channel client; ``state``, the state of the live channel
    :rtype: dict
    """
    (box.LiveChannelServer if live else common.FakeServer)(port=port, channel='box-suite-channel')
    start_on_a_network()
    in_the_loop = threading.Event()
    manager = common.core('main').manager
    device_loop = manager._get_changes_to_send

    def noting_the_loop():
        in_the_loop.set()
        return device_loop()

    # Core makes its own live channel client before its first look in the loop.
    manager._get_changes_to_send = noting_the_loop
    common.wait_until(in_the_loop.is_set, 'core to look at its devices in its loop', 30)
    reporting = common.layer('reporting')
    wanted = reporting.CONNECTED if live else reporting.RECONNECTING
    common.wait_until(lambda: reporting.channel()['state'] == wanted, f'the live channel to be {wanted}', 30)
    return {
        'clients': sum(1 for thread in threading.enumerate() if type(thread).__name__ == 'WebsocketClient'),
        'state': reporting.channel()['state']}


def serve_the_server_as_a_stock_box_does(port):
    """Start a box with a network card beside its server, then have the server print on its receipt printer.

    :return: ``subscription``, what the box sent to subscribe; ``identifier``, the one its reports carry;
        ``printers``, the kind of each printer it reported; ``completions``, those the server got; ``printed``,
        whether the receipt was printed
    :rtype: dict
    """
    server = box.LiveChannelServer(port=port)
    start_on_a_network()
    common.load_core_handlers(start=('PrinterInterface',))
    common.wait_until(server.subscriptions, 'the box to subscribe to its live channel', 60)
    box.wait_for_devices(box.RECEIPT_PRINTER, box.LABEL_PRINTER, box.OFFICE_PRINTER)
    printers = (box.RECEIPT_PRINTER, box.LABEL_PRINTER, box.OFFICE_PRINTER)
    common.wait_until(lambda: any(set(printers) <= set(report['devices']) for report in server.reports()),
                      'the box to report its printers')
    reported = next(report for report in reversed(server.reports()) if set(printers) <= set(report['devices']))
    subscription = server.subscriptions()[-1]
    before = box.print_jobs(box.RECEIPT_PRINTER)
    server.send(box.print_command(
        subscription['identifier'], box.RECEIPT_PRINTER, 'box-suite-print-1', b'', action='status'))
    try:
        common.wait_until(server.completions, 'the box to confirm the print', 30)
        printed = box.new_print_job(box.RECEIPT_PRINTER, before)
    except AssertionError:
        printed = b''
    return {
        'subscription': subscription,
        'identifier': reported['iot_box']['identifier'],
        'printers': {printer: reported['devices'][printer]['subtype'] for printer in printers},
        'completions': server.completions(),
        'printed': b'Viindoo IoT Box' in printed,
    }


class ServerAtAPortCase(common.BoxStateCase):
    """A box whose server is at a port of this machine, the child process listening there when it says so."""

    def configure_a_server(self):
        port = common.closed_port()
        common.store_box_configuration(remote_server=f'http://127.0.0.1:{port}', token=CREDENTIAL)
        return port


class TestChangesMadeWhileTheServerIsDown(ServerAtAPortCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.happened = None

    def setUp(self):
        super().setUp()
        if type(self).happened is None:
            type(self).happened = common.in_new_process(
                report_changes_made_while_the_server_is_down, port=self.configure_a_server())

    def test_device_plugged_while_the_server_is_down_is_known_to_the_server_at_its_first_contact(self):
        self.assertTrue(self.happened['tried_meanwhile'])
        self.assertIn(DEVICE, self.happened['first_report']['devices'])

    def test_address_changed_while_the_server_is_down_is_known_to_the_server_at_its_first_contact(self):
        self.assertEqual(self.happened['first_report']['ip'], OWN_NAME)


class TestServerDownWhenTheBoxStarted(ServerAtAPortCase):

    def test_box_gets_its_live_channel_once_the_server_is_up_without_a_restart(self):
        happened = common.in_new_process(bring_the_server_up_after_the_box_started, port=self.configure_a_server())

        self.assertNotEqual(happened['channel_before'], 'connected')
        self.assertTrue(happened['subscribed'])
        self.assertEqual(happened['restarts'], 0)


class TestChannelTheServerGivesWhileTheBoxIsConnected(ServerAtAPortCase):

    def test_box_subscribes_again_to_the_channel_the_server_gives_without_a_restart(self):
        happened = common.in_new_process(receive_a_channel_once_connected, port=self.configure_a_server())

        self.assertEqual(happened['subscribed_to'][0], [''])
        self.assertEqual(happened['subscribed_to'][-1], ['box-suite-given-later'])


class TestLiveChannelClientsOfTheBox(ServerAtAPortCase):
    """The server gives the channel at the first report, before core makes its own client: the layer must leave that
    to core, or two clients subscribe, and the state of the live channel passes through `connecting` again each time
    the second one is made."""

    def test_box_beside_a_server_with_a_live_channel_runs_one_live_channel_client(self):
        happened = common.in_new_process(
            count_the_live_channel_clients_once_the_device_loop_runs, port=self.configure_a_server(), live=True)

        self.assertEqual(happened['clients'], 1, happened)

    def test_box_beside_a_server_without_a_live_channel_runs_one_live_channel_client(self):
        happened = common.in_new_process(
            count_the_live_channel_clients_once_the_device_loop_runs, port=self.configure_a_server(), live=False)

        self.assertEqual(happened['clients'], 1, happened)


class TestLiveChannelThatReconnects(ServerAtAPortCase):

    def test_box_reports_all_its_devices_before_it_subscribes_again(self):
        happened = common.in_new_process(reconnect_the_live_channel, port=self.configure_a_server())

        after = happened['after_drop']
        self.assertEqual([kind for kind, _devices in after][-1], 'subscribe')
        self.assertEqual(after[0][0], 'report', after)
        self.assertIn(DEVICE, after[0][1])


class TestWhatAStockBoxDoesForTheServer(ServerAtAPortCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.happened = None

    def setUp(self):
        super().setUp()
        if type(self).happened is None:
            type(self).happened = common.in_new_process(serve_the_server_as_a_stock_box_does,
                                                        port=self.configure_a_server())

    def test_box_subscribes_to_its_channel_under_the_identifier_it_reports(self):
        subscription = self.happened['subscription']

        self.assertEqual(subscription['channels'], ['box-suite-channel'])
        self.assertEqual(subscription['identifier'], self.happened['identifier'])

    def test_box_reports_the_kind_of_each_printer(self):
        self.assertEqual(self.happened['printers'], {
            box.RECEIPT_PRINTER: 'receipt_printer', box.LABEL_PRINTER: 'label_printer',
            box.OFFICE_PRINTER: 'office_printer'})

    def test_print_command_of_the_server_prints_and_is_confirmed_with_its_print_id(self):
        completions = self.happened['completions']

        self.assertTrue(self.happened['printed'])
        self.assertEqual(
            [(completion['print_id'], completion['device_identifier']) for completion in completions],
            [('box-suite-print-1', box.RECEIPT_PRINTER)])
        self.assertEqual(completions[0]['iot_box_identifier'], self.happened['identifier'])
        self.assertEqual((completions[0]['token'], completions[0]['status']), (CREDENTIAL, 'success'))


class TestReportOutcomeSeamMoved(common.MovedSeamCase):
    number = 5
    core_changes = {
        'def _send_all_devices(self, server_url=None):': 'def _send_all_devices(self, server_url=None, force=False):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 5)


class TestReportOwedSeamMoved(common.MovedSeamCase):
    number = 6
    core_changes = {'def _get_changes_to_send(self):': 'def _get_changes_to_send(self, force=False):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 6)


class TestLiveChannelSeamMoved(common.MovedSeamCase):
    number = 8
    core_changes = {
        'def on_close(self, ws, close_status_code, close_msg):':
        'def on_close(self, ws, close_status_code, close_msg, why=None):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 8)
