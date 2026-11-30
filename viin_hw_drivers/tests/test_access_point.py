"""The name the access point of a box announces: Viindoo-IoT- and the hardware address of its Wi-Fi interface, in its
configuration, its QR code and its page, and the Wi-Fi owner that leaves the access point to the layer."""
import tempfile
from pathlib import Path
from unittest import mock

import common
import wifi_common

HARDWARE_ADDRESS = 'b8:27:eb:1a:2b:3c'
OTHER_HARDWARE_ADDRESS = 'dc:a6:32:00:9f:e1'
# The longest name a Wi-Fi network has, in bytes.
LONGEST_NAME = 32


class AccessPointCase(common.BoxCase):

    def setUp(self):
        super().setUp()
        self.interfaces = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='box-suite-')))
        self.enterContext(mock.patch.object(common.layer('seams.network'), 'NETWORK_INTERFACES', self.interfaces))
        self.wifi = common.core('tools.wifi')

    def radio(self, address):
        """Give the Wi-Fi interface of the box the hardware address `address`."""
        (self.interfaces / 'wlan0').mkdir(exist_ok=True)
        (self.interfaces / 'wlan0' / 'address').write_text(f'{address}\n')


class TestNameOfTheAccessPoint(AccessPointCase):

    def test_name_is_viindoo_iot_and_the_hardware_address_of_the_wifi_interface_without_its_colons(self):
        self.radio(HARDWARE_ADDRESS)

        self.assertEqual(self.wifi.get_access_point_ssid(), 'Viindoo-IoT-b827eb1a2b3c')

    def test_each_box_announces_a_name_of_its_own(self):
        self.radio(HARDWARE_ADDRESS)
        first = self.wifi.get_access_point_ssid()
        self.radio(OTHER_HARDWARE_ADDRESS)

        self.assertNotEqual(self.wifi.get_access_point_ssid(), first)
        self.assertEqual(self.wifi.get_access_point_ssid(), 'Viindoo-IoT-dca632009fe1')

    def test_interface_that_gives_no_address_announces_the_name_without_one(self):
        self.assertEqual(self.wifi.get_access_point_ssid(), 'Viindoo-IoT')

    def test_interface_that_gives_a_text_that_is_no_address_announces_the_name_without_one(self):
        for text in ('', 'not an address', '00:00', 'b8:27:eb:1a:2b:3c:4d'):
            with self.subTest(text=text):
                self.radio(text)

                self.assertEqual(self.wifi.get_access_point_ssid(), 'Viindoo-IoT')

    def test_name_fits_the_longest_name_a_wifi_network_has(self):
        self.radio(HARDWARE_ADDRESS)

        self.assertLessEqual(len(self.wifi.get_access_point_ssid().encode()), LONGEST_NAME)

    def test_name_is_the_one_the_layer_gives_and_not_the_one_of_core(self):
        self.radio(HARDWARE_ADDRESS)

        self.assertFalse(self.wifi.get_access_point_ssid().startswith('IoTBox'))


class TestAccessPointStartedByCore(AccessPointCase):
    """Core writes the name into the configuration of hostapd as it starts the access point."""

    def test_configuration_of_hostapd_holds_the_name_of_the_layer(self):
        self.radio(HARDWARE_ADDRESS)
        network = wifi_common.network_manager(self)
        configuration = Path(network.directory, 'hostapd.conf')

        with wifi_common.settled():
            self.assertTrue(self.wifi.toggle_access_point(self.wifi.START))

        self.assertIn('ssid=Viindoo-IoT-b827eb1a2b3c\n', configuration.read_text())
        self.assertEqual(network.access_point_starts(), [['start', 'hostapd']])


class TestCoreLeavesTheWifiToTheLayer(AccessPointCase):

    def test_core_asked_to_reconnect_changes_nothing_and_tells_whether_the_box_has_an_address(self):
        network = wifi_common.network_manager(self)
        network.change(addresses='')

        with mock.patch.object(common.core('tools.helpers'), 'get_ip', return_value=None):
            reconnected = self.wifi.reconnect('Workshop', 'a password', force_update=True)

        self.assertFalse(reconnected)
        self.assertEqual(network.calls(), [])

    def test_core_asked_to_reconnect_of_a_box_that_has_an_address_is_told_yes_and_starts_no_access_point(self):
        network = wifi_common.network_manager(self)

        with mock.patch.object(common.core('tools.helpers'), 'get_ip', return_value='192.0.2.10'):
            reconnected = self.wifi.reconnect()

        self.assertTrue(reconnected)
        self.assertEqual(network.access_point_starts(), [])
        self.assertEqual(network.calls(), [])
