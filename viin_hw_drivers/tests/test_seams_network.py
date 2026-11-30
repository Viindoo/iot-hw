"""What the box does about the network by itself: the name of its access point, the hosts it looks at, who joins it
to a Wi-Fi network, and the certificate of a vendor it never asks for."""
import tempfile
from pathlib import Path
from unittest import mock

import common

CREDENTIAL = 'suite-credential-network'
WIFI_ADDRESS = 'dc:a6:32:00:00:02'
VENDOR_HOSTS = ('www.odoo.com', 'nightly.odoo.com', 'WWW.ODOO.COM.', 'iot-proxy.odoo.com')
SITE_HOST = '192.0.2.9'
# The seams on code that core loads on a Raspberry Pi only and the software box does not load: its keyboard driver.
NEEDED_ON_A_BOX_ONLY = (26,)


class TestAccessPointName(common.BoxCase):

    def interfaces(self, address=None):
        """Replace the network interfaces of the box by a directory that holds a Wi-Fi interface with `address`."""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='box-suite-')))
        if address:
            (directory / 'wlan0').mkdir()
            (directory / 'wlan0' / 'address').write_text(f'{address}\n')
        self.enterContext(mock.patch.object(common.layer('seams.network'), 'NETWORK_INTERFACES', directory))

    def test_access_point_of_core_announces_viindoo_and_the_hardware_address_of_the_wifi_interface(self):
        self.interfaces(WIFI_ADDRESS)

        self.assertEqual(common.core('tools.wifi').get_access_point_ssid(), 'Viindoo-IoT-dca632000002')

    def test_access_point_of_a_board_whose_wifi_interface_gives_no_address_announces_viindoo_alone(self):
        self.interfaces()

        self.assertEqual(common.core('tools.wifi').get_access_point_ssid(), 'Viindoo-IoT')

    def test_screen_of_the_box_tells_the_name_core_announces(self):
        self.interfaces(WIFI_ADDRESS)

        screen = self.request('/viin_hw/status?screen_page=1').get_json()['screen']

        self.assertEqual(screen['access_point_name'], common.core('tools.wifi').get_access_point_ssid())


class TestNetworkProbe(common.BoxCase):

    def measured_hosts(self, host):
        """Have core measure the network to `host`.

        :return: the addresses the box measured
        """
        helpers = common.core('tools.helpers')
        measured = []

        def mtr(address):
            measured.append(address)
            return 0.0, 1.0

        with mock.patch.object(helpers, 'mtr', mtr), \
                mock.patch.object(helpers.socket, 'gethostbyname', lambda name: name):
            helpers.check_network(host)
        return measured

    def test_box_never_measures_the_network_to_a_host_of_the_vendor_of_core(self):
        self.box_with_server(CREDENTIAL)
        for host in VENDOR_HOSTS:
            with self.subTest(host=host):
                measured = self.measured_hosts(host)

                self.assertEqual([found for found in measured if 'odoo.com' in found.lower()], [])

    def test_box_measures_the_network_to_its_own_server_in_place_of_the_vendor(self):
        server = self.box_with_server(CREDENTIAL)

        self.assertEqual(self.measured_hosts('www.odoo.com'), [server.url.split('://')[1].split(':')[0]])

    def test_box_without_a_server_measures_nothing_in_place_of_the_vendor(self):
        self.assertEqual(self.measured_hosts('www.odoo.com'), [])

    def test_other_hosts_are_measured_as_core_measures_them_whether_the_box_has_a_server_or_not(self):
        self.assertEqual(self.measured_hosts(SITE_HOST), [SITE_HOST])

        self.box_with_server(CREDENTIAL)

        self.assertEqual(self.measured_hosts(SITE_HOST), [SITE_HOST])

    def test_box_asks_nobody_which_image_is_the_latest(self):
        helpers = common.core('tools.helpers')

        with common.AskedHosts() as asked:
            answer = helpers.check_image()

        self.assertIs(answer, False)
        self.assertEqual(asked.hosts, [])


class TestWifiOwner(common.BoxCase):

    def test_core_does_not_join_the_wifi_network_it_keeps_nor_start_the_access_point(self):
        wifi = common.core('tools.wifi')
        with common.without_running('nmcli', 'systemctl', 'ip') as calls, \
                mock.patch.object(wifi, 'toggle_access_point') as toggled:
            wifi.reconnect('Workshop', 'not-a-real-password')
            wifi.reconnect(None, None, force_update=True)

        self.assertEqual(calls, [])
        toggled.assert_not_called()


class TestVendorCertificate(common.BoxCase):

    def test_box_reports_the_end_date_of_its_certificate_to_no_server_by_the_route_of_core(self):
        server = self.box_with_server(CREDENTIAL)
        certificate = common.core('tools.certificate')

        with mock.patch.object(common.core('tools.helpers'), 'get_ip', lambda: '192.0.2.10'):
            certificate.inform_database('2031-01-01 00:00:00')

        self.assertEqual([request for request in server.requests if 'certificate' in request['path']], [])

    def test_box_sends_the_credential_of_a_database_to_no_certificate_service(self):
        common.store_box_configuration(db_uuid='suite-database', enterprise_code='suite-contract')
        certificate = common.core('tools.certificate')

        with common.AskedHosts() as asked, mock.patch.object(certificate, 'IS_TEST', False):
            answer = certificate.download_odoo_certificate()

        self.assertIsNone(answer)
        self.assertEqual(asked.hosts, [])


class TestSeamsOfAMachineThatIsNoBox(common.BoxStateCase):

    def test_seams_of_the_code_core_loads_on_a_box_only_are_not_needed_and_the_layer_is_in_place(self):
        integrity = self.started_box()['integrity']
        states = common.seam_states(integrity)

        self.assertEqual({number: states.get(number) for number in NEEDED_ON_A_BOX_ONLY}, dict.fromkeys(
            NEEDED_ON_A_BOX_ONLY, 'not_needed'))
        self.assertEqual(states.get(2), 'applied')
        self.assertIs(integrity['ok'], True)
