"""What the box says of itself to its server: its identifier, its address and its release, and the commands it
obeys."""
import inspect
import json
import tempfile
from unittest import mock

import common
import services_common as box

CREDENTIAL = 'suite-credential-identity'
OWN_NAME = 'box.shop.example'
VIINDOO_NAME = 'k3x9.iot.viindoo.example'
SITE_ADDRESS = '192.0.2.50'
OTHER_SITE_ADDRESS = '192.0.2.60'
# The test needs a link-local address: the box never reports one.
LINK_LOCAL = '169.254.7.7'
# The wildcard name of the certificates of core's vendor, as core keeps it once a server handed it over.
VENDOR_ZONE = '*.vendor-zone.example'
# The software box has no network: core finds the box at the address of the site, as it does on one.
CORE_FINDS_THE_SITE_ADDRESS = {
    'def get_ip():': f'def get_ip():\n    return {SITE_ADDRESS!r}\n\n\ndef _address_of_the_machine():'}
HOST_NAME = 'box-suite-identity'
SEAMS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 18, 25, 28, 29, 30)

DEVICE = 'box_suite_identity_device'


def release_mark():
    return f'+viin.{box.pointer_release()}'


def first_report_of_a_start(port):
    """Start a box beside its server, on the network of a site.

    :return: the ``ip``, the ``version`` and the ``identifier`` the first report of the start told the server
    """
    configuration = common.configuration_file(
        tempfile.mkdtemp(prefix='box-suite-'), core_changes=CORE_FINDS_THE_SITE_ADDRESS)
    with box.network({'eth0': SITE_ADDRESS}):
        server = common.FakeServer(port=port, channel='box-suite-channel')
        common.start(configuration)
        common.wait_until(lambda: common.reported_credentials(server), 'the first report of the box')
    first = next(request for request in server.requests if request['path'] == '/iot/setup')
    return {key: first['body']['params']['iot_box'][key] for key in ('ip', 'version', 'identifier')}


def first_report_of_a_start_on_the_site_network(port):
    """Start a box whose core finds it at the address of the site.

    :return: the ``ip`` its first report told the server
    """
    configuration = common.configuration_file(
        tempfile.mkdtemp(prefix='box-suite-'), core_changes=CORE_FINDS_THE_SITE_ADDRESS)
    with box.network({'eth0': SITE_ADDRESS}):
        server = common.FakeServer(port=port, channel='box-suite-channel')
        common.start(configuration)
        common.wait_until(lambda: common.reported_credentials(server), 'the first report of the box')
    first = next(request for request in server.requests if request['path'] == '/iot/setup')
    return {'ip': first['body']['params']['iot_box']['ip']}


class IdentityCase(common.BoxCase):

    def reported(self):
        """Have the box report to a server, as core's device loop does.

        :return: what the report tells of the box
        """
        server = self.server(channel='box-suite-channel')
        manager = common.core('main').manager
        # Core's device loop reads the address, the version and the hardware address of the box before it reports.
        manager._get_changes_to_send()
        self.report_to(server)
        reports = [request for request in server.requests if request['path'] == '/iot/setup']
        return reports[-1]['body']['params']['iot_box']


class TestReportedAddress(IdentityCase):

    def test_name_the_installer_gave_the_box_is_reported_while_the_box_holds_a_viindoo_name(self):
        common.store_box_configuration(viin_box_address=OWN_NAME, viin_managed_name=VIINDOO_NAME)

        self.assertEqual(self.reported()['ip'], OWN_NAME)

    def test_address_of_the_site_is_reported_while_the_box_holds_a_viindoo_name(self):
        common.store_box_configuration(viin_managed_name=VIINDOO_NAME)
        helpers = common.core('tools.helpers')
        with mock.patch.object(helpers, 'get_ip', return_value=SITE_ADDRESS), box.network({'eth0': SITE_ADDRESS}):
            self.assertEqual(self.reported()['ip'], SITE_ADDRESS)

    def test_name_on_the_local_network_is_reported_instead_of_the_viindoo_name_when_the_box_has_no_address(self):
        common.store_box_configuration(viin_managed_name=VIINDOO_NAME)
        helpers = common.core('tools.helpers')
        with mock.patch.object(helpers, 'get_ip', return_value=LINK_LOCAL), box.network({'eth0': LINK_LOCAL}), \
                common.named(HOST_NAME):
            self.assertEqual(self.reported()['ip'], f'{HOST_NAME}.local')

    def test_address_of_the_site_is_reported_when_the_box_has_no_name(self):
        helpers = common.core('tools.helpers')
        with mock.patch.object(helpers, 'get_ip', return_value=SITE_ADDRESS):
            self.assertEqual(self.reported()['ip'], SITE_ADDRESS)

    def test_link_local_address_is_never_reported(self):
        helpers = common.core('tools.helpers')
        with mock.patch.object(helpers, 'get_ip', return_value=LINK_LOCAL), box.network({'eth0': SITE_ADDRESS}):
            self.assertEqual(self.reported()['ip'], SITE_ADDRESS)

    def test_box_without_an_address_of_the_site_reports_its_name_on_the_local_network(self):
        with common.named(HOST_NAME):
            self.assertEqual(self.reported()['ip'], f'{HOST_NAME}.local')

    def test_name_core_derives_from_the_certificate_zone_of_its_vendor_is_never_reported(self):
        common.store_box_configuration(subject=VENDOR_ZONE)
        helpers = common.core('tools.helpers')
        with mock.patch.object(helpers, 'get_ip', return_value=SITE_ADDRESS), box.network({'eth0': SITE_ADDRESS}):
            self.assertEqual(self.reported()['ip'], SITE_ADDRESS)

    def test_box_in_the_certificate_zone_of_core_without_an_address_of_the_site_reports_its_local_name(self):
        common.store_box_configuration(subject=VENDOR_ZONE)
        helpers = common.core('tools.helpers')
        with mock.patch.object(helpers, 'get_ip', return_value=LINK_LOCAL), box.network({'eth0': LINK_LOCAL}), \
                common.named(HOST_NAME):
            self.assertEqual(self.reported()['ip'], f'{HOST_NAME}.local')


class TestFirstReportOfAStart(common.BoxStateCase):

    def test_first_report_of_a_start_carries_the_name_and_the_release_the_layer_gives(self):
        port = common.closed_port()
        common.store_box_configuration(
            remote_server=f'http://127.0.0.1:{port}', token=CREDENTIAL, viin_box_address=OWN_NAME)

        first = common.in_new_process(first_report_of_a_start, port=port)

        self.assertEqual(first['ip'], OWN_NAME)
        self.assertTrue(first['version'].endswith(release_mark()), first['version'])
        self.assertTrue(first['identifier'])

    def test_first_report_of_a_start_carries_the_address_of_the_site_and_not_a_name_in_the_zone_of_core(self):
        port = common.closed_port()
        common.store_box_configuration(
            remote_server=f'http://127.0.0.1:{port}', token=CREDENTIAL, subject=VENDOR_ZONE)

        first = common.in_new_process(first_report_of_a_start_on_the_site_network, port=port)

        self.assertEqual(first['ip'], SITE_ADDRESS)


class TestReportedVersion(IdentityCase):

    def test_detailed_version_names_the_release_the_box_runs(self):
        helpers = common.core('tools.helpers')

        self.assertTrue(helpers.get_version(detailed_version=True).endswith(release_mark()))
        self.assertTrue(self.reported()['version'].endswith(release_mark()))

    def test_short_version_stays_the_image_version_core_reads_as_a_number(self):
        helpers = common.core('tools.helpers')

        # The software box has no image: core names it the test image.
        self.assertEqual(helpers.get_version(), f'{helpers.IOT_CHAR}test')


class TestReportedIdentifier(IdentityCase):

    def test_box_reports_the_identifier_core_gives_it_and_its_hardware_address_beside_it(self):
        reported = self.reported()

        self.assertEqual(reported['identifier'], common.box_identifier())
        self.assertIn('mac', reported)
        self.assertNotIn('serial_number', reported)
        self.assertNotIn('name', reported)


class TestCommandsOfTheLiveChannel(common.BoxCase):

    def setUp(self):
        super().setUp()
        self.device = box.plug(DEVICE)
        self.addCleanup(common.core('main').iot_devices.pop, DEVICE, None)
        client_class = inspect.unwrap(common.core('websocket_client').WebsocketClient)
        self.client = client_class.__new__(client_class)
        self.client.last_message_id = 0

    def command_to(self, identifier, number):
        message = {'id': number, 'message': {'type': 'iot_action', 'payload': {
            'iot_identifiers': [identifier], 'device_identifiers': [DEVICE], 'session_id': f'box-suite-{number}',
            'action_unique_id': f'box-suite-command-{number}-{id(self)}', 'action': 'box_suite'}}}
        self.client.on_message(None, json.dumps([message]))

    def test_command_sent_to_the_identifier_the_box_reports_reaches_its_device(self):
        self.command_to(common.box_identifier(), 1)

        self.assertEqual(self.device.asked, ['box_suite'])

    def test_command_sent_to_another_box_is_left_to_the_box_it_names(self):
        self.command_to('another-box-identifier', 2)

        self.assertEqual(self.device.asked, [])


class TestReportedAddressSeamMoved(common.MovedSeamCase):
    number = 7
    core_changes = {'def _get_domain(self):': 'def _get_domain(self, refresh=False):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 7)


class TestReportedVersionSeamMoved(common.MovedSeamCase):
    number = 11
    core_changes = {'def get_version(detailed_version=False):': 'def get_version(detailed_version=False, short=True):'}
    other_seams = tuple(seam for seam in SEAMS if seam != 11)
