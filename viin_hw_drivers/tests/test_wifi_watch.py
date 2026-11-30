"""The box back on the Wi-Fi network it keeps, by itself, while it runs: after a router restart, a weak signal, a
power cut where the router comes up after the box; and its access point for a person who sets the box up, whom no
retry of the box ever cuts off, while a device that only stays on the access point never holds the box off its
network."""
import http.client
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import common
import wifi_common

PASSWORD = 'not-a-real-password'
PROFILE = 'viindoo-wifi'
SITE_ADDRESS = '192.0.2.50'
STATION = '02:00:5e:00:60:01'
# The software box has no radio and no network of its own: each device is told apart by an address of its own on the
# loopback interface, from which it reaches the box.
STATION_ADDRESS = '127.0.0.20'
OTHER_ADDRESS = '127.0.0.30'
# The fixed address of the box on its own access point.
ACCESS_POINT_ADDRESS = '10.11.12.1'
# The ways a browser reaches the box page: through the web server of the box, or straight to the box service on its
# own port, as core's status ticket prints it.
WEB_SERVER, BOX_SERVICE = 'web server', 'box service'
# What the box page reads regularly while it is shown, and what its log page reads.
STATUS = '/viin_hw/status'
LOGS = '/iot_drivers/iot_logs'
MINUTE = 60
# How long a box without any address waits before its access point starts.
ACCESS_POINT_AFTER = 10 * MINUTE
# How long a router takes to restart, at most: the box must not start its access point meanwhile.
ROUTER_RESTART = 5 * MINUTE
# The longest the box waits on its access point before it tries the network it keeps again.
LONGEST_WAIT = 15 * MINUTE
# `viin-box-wifi watch` in a process of its own, with its files in the directory given and its looks a second apart.
WATCH_ALONE = """
import importlib.machinery, importlib.util, sys
from pathlib import Path
loader = importlib.machinery.SourceFileLoader('box_suite_wifi_watch', sys.argv[1])
program = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(program)
files = Path(sys.argv[2])
program.KEPT_FILES, program.LOCK = (files / 'viindoo-wifi.nmconnection',), files / 'lock'
program.LEASES, program.PAGE_USE = files / 'leases', files / 'page-use.json'
program.LOOK_PERIOD, program.REJOIN_PERIODS = 1, (1,)
sys.exit(program.watch())
"""


class WatchCase(unittest.TestCase):
    """A box that keeps the network `Workshop`, its watch looking after it."""

    def setUp(self):
        common.require_software_box()
        super().setUp()
        directory = tempfile.mkdtemp(prefix='box-suite-wifi-watch-')
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        self.network = wifi_common.NetworkManager(directory)
        self.watch = wifi_common.WatchOfTheBox(self, self.network)

    def keep(self, **settings):
        self.network.hold_profile(PROFILE, 'Workshop', PASSWORD, **settings)

    def joins_of_the_network_kept(self):
        return self.watch.when('connection', 'up', 'id', PROFILE)

    def assertLessAndLessOften(self, moments):
        waits = [later - earlier for earlier, later in zip(moments, moments[1:])]
        self.assertGreaterEqual(len(waits), 2, moments)
        self.assertEqual(waits, sorted(waits), moments)
        self.assertLess(waits[0], waits[-1], moments)


class TestBoxOffTheNetworkItKeeps(WatchCase):

    def test_network_kept_that_network_manager_gave_up_on_is_joined_again_less_and_less_often_until_it_is(self):
        self.keep(blocked=True)
        # A cable keeps an address: the access point stays off, and the box only tries the network again.
        self.network.change(networks={}, addresses=SITE_ADDRESS)
        self.watch.looks(0, 15 * MINUTE)
        tries = self.joins_of_the_network_kept()

        self.network.change(networks={'Workshop': PASSWORD})
        self.watch.looks(15 * MINUTE, 30 * MINUTE)

        self.assertEqual(self.network.world()['active_ssid'], 'Workshop')
        self.assertLessEqual(tries[0], ROUTER_RESTART)
        self.assertLessAndLessOften(tries)
        joined = self.joins_of_the_network_kept()[-1]
        self.watch.looks(30 * MINUTE, 40 * MINUTE)
        self.assertEqual(self.joins_of_the_network_kept()[-1], joined)

    def test_router_that_restarts_is_joined_again_without_the_access_point_starting(self):
        self.keep(blocked=True)
        self.network.change(networks={}, addresses='')
        self.watch.looks(0, 3 * MINUTE)

        self.network.change(networks={'Workshop': PASSWORD})
        self.watch.looks(3 * MINUTE, ROUTER_RESTART)

        self.assertEqual(self.network.world()['active_ssid'], 'Workshop')
        self.assertEqual(self.network.access_point_starts(), [])

    def test_box_lost_without_any_address_starts_its_access_point_once_a_router_restart_would_be_over(self):
        self.keep()
        self.network.change(networks={}, addresses='')

        self.watch.looks(0, ROUTER_RESTART)
        self.assertEqual(self.network.access_point_starts(), [])
        self.watch.looks(ROUTER_RESTART, 20 * MINUTE)

        world = self.network.world()
        self.assertTrue(world['access_point_running'])
        self.assertTrue(world['radio_taken_from_the_access_point'])
        self.assertEqual([taking for taking in world['radio_taken_from_the_access_point'] if taking], [])

    def test_box_with_another_address_never_starts_its_access_point(self):
        self.keep()
        self.network.change(networks={}, addresses=SITE_ADDRESS)

        self.watch.looks(0, 30 * MINUTE)

        self.assertEqual(self.network.access_point_starts(), [])


class TestBoxWithNoAddressOnAnyNetwork(WatchCase):
    """The setup network (the access point) is the way in for a person: it comes after ten minutes without any
    address, whether the box keeps a Wi-Fi network or not, and never serves beside an address."""

    def assertSetupNetworkAtTenMinutes(self):
        self.network.change(networks={}, addresses='')

        self.watch.looks(0, ACCESS_POINT_AFTER)
        self.assertEqual(self.network.access_point_starts(), [], 'the setup network came before ten minutes')
        self.assertFalse(self.network.world()['access_point_running'])
        self.watch.look(ACCESS_POINT_AFTER)

        self.assertEqual(self.network.access_point_starts(), [['start', 'hostapd']])
        self.assertTrue(self.network.world()['access_point_running'])

    def assertSetupNetworkGoneOnceACableReturns(self):
        self.network.change(addresses=f'{ACCESS_POINT_ADDRESS} {SITE_ADDRESS}')

        self.watch.looks(ACCESS_POINT_AFTER + 10, ACCESS_POINT_AFTER + 80)

        world = self.network.world()
        self.assertEqual((world['access_point_running'], world['on_access_point']), (False, False))

    def test_box_that_keeps_no_network_offers_the_setup_network_at_ten_minutes_and_not_before(self):
        self.assertSetupNetworkAtTenMinutes()

    def test_box_that_keeps_a_network_out_of_reach_offers_the_setup_network_at_ten_minutes_and_not_before(self):
        self.keep()

        self.assertSetupNetworkAtTenMinutes()

    def test_setup_network_of_a_box_that_keeps_no_network_goes_within_70_seconds_of_a_cable_address(self):
        self.assertSetupNetworkAtTenMinutes()

        self.assertSetupNetworkGoneOnceACableReturns()

    def test_setup_network_of_a_box_that_keeps_a_network_goes_within_70_seconds_of_a_cable_address(self):
        self.keep()
        self.assertSetupNetworkAtTenMinutes()

        self.assertSetupNetworkGoneOnceACableReturns()

    def test_box_that_keeps_no_network_never_offers_the_setup_network_beside_a_cable_address(self):
        self.network.change(networks={}, addresses=SITE_ADDRESS)

        self.watch.looks(0, 2 * 60 * MINUTE)

        self.assertEqual(self.network.access_point_starts(), [])
        self.assertFalse(self.network.world()['access_point_running'])

    def test_box_that_keeps_a_network_out_of_reach_offers_the_setup_network_ten_minutes_after_its_cable_is_pulled(self):
        self.keep()
        self.network.change(networks={}, addresses=SITE_ADDRESS)
        self.watch.looks(0, 500)

        self.network.change(addresses='')
        self.watch.looks(500, 500 + ACCESS_POINT_AFTER)
        self.assertEqual(self.network.access_point_starts(), [])
        self.watch.look(500 + ACCESS_POINT_AFTER)

        self.assertEqual(self.network.access_point_starts(), [['start', 'hostapd']])

    def test_cable_address_that_returns_starts_the_ten_minutes_anew(self):
        self.network.change(networks={}, addresses='')
        self.watch.looks(0, 500)
        self.network.change(addresses=SITE_ADDRESS)
        self.watch.looks(500, 600)

        self.network.change(addresses='')
        self.watch.looks(600, 600 + ACCESS_POINT_AFTER)
        self.assertEqual(self.network.access_point_starts(), [])
        self.watch.look(600 + ACCESS_POINT_AFTER)

        self.assertEqual(self.network.access_point_starts(), [['start', 'hostapd']])


class TestStartOfABoxThatKeepsNoNetwork(WatchCase):
    """`viin-box-wifi` as the box starts: it starts the access point unless the box has an address, and waits for
    none when the box has no cable."""

    def plug(self, carrier):
        """Plug the network cable of the box in when `carrier` is '1'."""
        cables = Path(tempfile.mkdtemp(prefix='box-suite-cables-'))
        self.addCleanup(shutil.rmtree, cables, ignore_errors=True)
        (cables / 'eth0').mkdir()
        (cables / 'eth0' / 'carrier').write_text(f'{carrier}\n')
        self.enterContext(mock.patch.object(self.watch.program, 'INTERFACES', cables))

    def start_the_program(self):
        """Run the program as the box starts.

        :return: how long the program took, in seconds
        """
        began = time.monotonic()
        self.watch.program.main()
        return time.monotonic() - began

    def test_box_on_a_cable_starts_no_access_point_although_the_router_gives_its_address_a_few_seconds_late(self):
        self.plug('1')
        router = threading.Timer(3, self.network.change, kwargs={'addresses': SITE_ADDRESS})
        router.start()
        self.addCleanup(router.cancel)

        self.start_the_program()

        self.assertFalse(self.network.world()['access_point_running'])

    def test_box_without_a_cable_starts_its_access_point_without_waiting(self):
        self.plug('0')

        took = self.start_the_program()

        self.assertTrue(self.network.world()['access_point_running'])
        self.assertLess(took, 5)


class TestNameOfTheAccessPointTheProgramStarts(WatchCase):
    """The access point carries the name of the Viindoo box whoever starts it, the box service or this program: the
    program writes the name into the configuration hostapd reads, as core does, and starts the DHCP server beside
    hostapd."""

    HARDWARE_ADDRESS = 'b8:27:eb:1a:2b:3c'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The name the box service gives is read from the layer it loads.
        common.start()

    def give_the_radio_an_address(self, text):
        interfaces = Path(tempfile.mkdtemp(prefix='box-suite-interfaces-'))
        self.addCleanup(shutil.rmtree, interfaces, ignore_errors=True)
        (interfaces / 'wlan0').mkdir()
        (interfaces / 'wlan0' / 'address').write_text(f'{text}\n')
        self.enterContext(mock.patch.object(self.watch.program, 'INTERFACES', interfaces))
        self.enterContext(mock.patch.object(common.layer('seams.network'), 'NETWORK_INTERFACES', interfaces))

    def start_the_access_point_of_a_box_without_any_address(self):
        self.network.change(networks={}, addresses='')
        self.watch.looks(0, ACCESS_POINT_AFTER + 10)
        self.assertEqual(self.network.access_point_starts(), [['start', 'hostapd']])

    def test_access_point_the_program_starts_announces_viindoo_iot_and_the_hardware_address_of_the_radio(self):
        self.give_the_radio_an_address(self.HARDWARE_ADDRESS)

        self.start_the_access_point_of_a_box_without_any_address()

        lines = self.watch.hostapd_configuration.read_text().splitlines()
        self.assertEqual([line for line in lines if line.startswith('ssid=')], ['ssid=Viindoo-IoT-b827eb1a2b3c'])
        self.assertIn('interface=wlan0', lines)
        self.assertIn('channel=1', lines)

    def test_access_point_started_as_the_box_starts_carries_the_name_too(self):
        self.give_the_radio_an_address(self.HARDWARE_ADDRESS)

        self.watch.program.main()

        self.assertIn('ssid=Viindoo-IoT-b827eb1a2b3c\n', self.watch.hostapd_configuration.read_text())
        self.assertEqual(self.network.access_point_starts(), [['start', 'hostapd']])

    def test_name_is_the_one_the_box_service_gives_whatever_the_radio_says(self):
        for text in (self.HARDWARE_ADDRESS, 'DC:A6:32:00:9F:E1', '', 'not an address', '00:00', 'b8:27:eb:1a:2b:3c:4d'):
            with self.subTest(text=text):
                self.give_the_radio_an_address(text)

                self.assertEqual(self.watch.program.access_point_name(),
                                 common.layer('seams.network').access_point_name())

    def test_configuration_that_is_not_there_is_made_with_the_radio_and_the_name(self):
        self.give_the_radio_an_address(self.HARDWARE_ADDRESS)
        self.watch.hostapd_configuration.unlink()

        self.start_the_access_point_of_a_box_without_any_address()

        self.assertEqual(self.watch.hostapd_configuration.read_text(),
                         'interface=wlan0\nchannel=1\nssid=Viindoo-IoT-b827eb1a2b3c\n')

    def test_access_point_starts_even_when_its_configuration_cannot_be_written(self):
        self.give_the_radio_an_address(self.HARDWARE_ADDRESS)
        blocked = self.watch.hostapd_configuration.parent / 'a-file'
        blocked.write_text('')
        self.enterContext(mock.patch.object(self.watch.program, 'HOSTAPD_CONFIGURATION', blocked / 'hostapd.conf'))

        self.start_the_access_point_of_a_box_without_any_address()

        self.assertTrue(self.network.world()['access_point_running'])

    def test_dhcp_server_of_the_access_point_starts_with_it(self):
        self.start_the_access_point_of_a_box_without_any_address()

        asked = [call[-3:] for call in self.network.calls() if call[-3:] == ['systemctl', 'start', 'dnsmasq']]
        self.assertEqual(asked, [['systemctl', 'start', 'dnsmasq']])
        self.assertTrue(self.network.world()['dnsmasq_running'])


class TestNetworkForgotten(WatchCase):

    def test_network_forgotten_is_not_looked_for(self):
        # A box left without an address offers the setup network once, as a box that keeps no network does.
        cases = {
            'box off the network': (lambda: (self.keep(blocked=True), self.network.change(addresses='')), 1),
            'box on its access point': (lambda: (
                self.keep(autoconnect=False), self.network.change(on_access_point=True, access_point_running=True)), 0),
        }
        for case, (arrange, setup_networks) in cases.items():
            with self.subTest(case):
                self.network.change(networks={'Workshop': PASSWORD}, active=None, active_ssid=None)
                self.watch.start_again()
                arrange()
                # The box page removes the copy on the card; the profile in /etc stays until the box restarts.
                self.watch.card_copy.unlink(missing_ok=True)
                looked, started = len(self.watch.history), len(self.network.access_point_starts())

                self.watch.looks(0, 30 * MINUTE)

                changes = [call for _at, call in self.watch.history[looked:]
                           if 'up' in call or 'scan' in call or call[-2:] == ['hostapd', 'stop']]
                self.assertEqual(changes, [])
                self.assertEqual(len(self.network.access_point_starts()) - started, setup_networks)
                self.assertIsNone(self.network.world()['active'])


class TestBoxOnItsAccessPoint(WatchCase):
    """The box service is started in this process and served on its own port, behind the web server of the box."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        common.start()
        common.serve()

    def setUp(self):
        super().setUp()
        self.page_use = common.layer('page_use')
        self.enterContext(mock.patch.object(self.page_use, 'RECORD', self.watch.page_use))
        self.box_service_started()
        self.keep(autoconnect=False)
        self.network.change(on_access_point=True, access_point_running=True)

    def box_service_started(self):
        """The box service starts: nobody has used the box page since."""
        self.watch.page_use.unlink(missing_ok=True)
        self.page_use.begin()

    def use_the_page(self, address, way=WEB_SERVER, path=STATUS, host='127.0.0.1', sent=None):
        """Read the box from the device at `address`.

        :param way: WEB_SERVER or BOX_SERVICE
        :param host: the name the browser asked for
        :param sent: the headers the browser added
        :return: the status of the HTTP answer
        """
        import odoo.http
        import odoo.service.server
        import odoo.tools

        port = 80 if way == WEB_SERVER else odoo.tools.config['http_port']
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=60, source_address=(address, 0))
        try:
            connection.request('GET', path, headers={'Host': host, **(sent or {})})
            response = connection.getresponse()
            response.read()
            return response.status
        finally:
            connection.close()

    def uses_the_page(self, address, way=WEB_SERVER, path=STATUS, **options):
        self.assertEqual(self.use_the_page(address, way, path, **options), 200)

    def lease(self, ends):
        """Have the access point lend STATION_ADDRESS to STATION, as dnsmasq keeps it, until `ends` (epoch seconds)."""
        self.watch.leases.write_text('', encoding='utf-8')
        self.watch.lend(STATION, STATION_ADDRESS, ends)

    def radio_taken(self, looked=0):
        """List the calls that took the radio from the access point.

        :param looked: the number of calls of the history to leave out
        :return: the calls made after those
        """
        def is_such_a_call(call):
            scans = call[:1] == ['iw'] and 'scan' in call
            joins = call[:1] == ['nmcli'] and 'up' in call
            return scans or call[-2:] == ['hostapd', 'stop'] or joins

        return [call for _at, call in self.watch.history[looked:] if is_such_a_call(call)]

    def assertBackOnTheNetworkKept(self):
        world = self.network.world()
        self.assertEqual(world['active_ssid'], 'Workshop')
        self.assertFalse(world['access_point_running'])
        self.assertFalse(world['on_access_point'])
        self.assertTrue(self.network.held()[PROFILE]['autoconnect'])

    def test_box_rejoins_the_network_it_keeps_once_it_hears_it_and_restarts_the_box_service(self):
        cases = {
            'network announced': lambda: self.network.change(networks={'Workshop': PASSWORD}),
            'hidden network': lambda: self.network.change(networks={'Workshop': PASSWORD}, access_points=[]),
            'radio that cannot tell who is connected, lease over': lambda: (
                self.network.change(networks={'Workshop': PASSWORD}, stations=None), self.lease(int(time.time()) - 60)),
        }
        for case, arrange in cases.items():
            with self.subTest(case):
                self.network.change(active=None, active_ssid=None, on_access_point=True, access_point_running=True,
                                    access_points=None, stations=[])
                self.watch.start_again()
                arrange()

                self.watch.looks(0, 15 * MINUTE)

                self.assertBackOnTheNetworkKept()
                self.assertTrue(self.watch.when('service', 'odoo', 'restart'))

    def test_network_kept_with_a_vietnamese_name_is_heard_and_rejoined_whatever_locale_the_settings_of_the_box_name(
            self):
        name = 'Xưởng in số 3'
        self.network.hold_profile(PROFILE, name, PASSWORD, autoconnect=False)
        self.network.change(networks={name: PASSWORD})
        wifi_common.with_settings_naming_a_locale_the_box_lacks(self)

        self.watch.looks(0, 15 * MINUTE)

        self.assertEqual(self.network.world()['active_ssid'], name)
        self.assertFalse(self.network.world()['access_point_running'])

    def test_person_who_uses_the_box_page_through_the_access_point_is_never_cut_off(self):
        cases = {
            'page through the web server of the box': lambda: self.uses_the_page(STATION_ADDRESS, WEB_SERVER),
            'page straight from the box service, at the address of the status ticket': lambda: self.uses_the_page(
                STATION_ADDRESS, BOX_SERVICE),
            'log page straight from the box service': lambda: self.uses_the_page(STATION_ADDRESS, BOX_SERVICE, LOGS),
            'log page through the web server of the box': lambda: self.uses_the_page(STATION_ADDRESS, WEB_SERVER, LOGS),
            'radio that cannot tell who is connected': lambda: (
                self.uses_the_page(STATION_ADDRESS), self.network.change(stations=None)),
            'box service that keeps no record of the use of the page': lambda: (
                self.uses_the_page(STATION_ADDRESS), self.watch.page_use.unlink()),
        }
        for case, arrange in cases.items():
            with self.subTest(case):
                self.network.change(active=None, active_ssid=None, on_access_point=True, access_point_running=True,
                                    networks={'Workshop': PASSWORD}, stations=[STATION])
                self.watch.start_again()
                self.box_service_started()
                self.lease(int(time.time()) + 3600)
                arrange()
                looked = len(self.watch.history)

                self.watch.looks(0, 30 * MINUTE)

                self.assertEqual(self.radio_taken(looked), [])
                self.assertTrue(self.network.world()['access_point_running'])

    def test_person_who_uses_the_box_page_is_not_cut_off_by_a_restart_of_the_box_service(self):
        self.network.change(networks={'Workshop': PASSWORD}, stations=[STATION])
        self.lease(int(time.time()) + 3600)
        self.uses_the_page(STATION_ADDRESS)
        self.page_use.begin()
        looked = len(self.watch.history)

        self.watch.looks(0, 30 * MINUTE)

        self.assertEqual(self.radio_taken(looked), [])
        self.assertTrue(self.network.world()['access_point_running'])

    def test_person_who_connects_while_the_box_listens_is_not_cut_off(self):
        self.network.change(networks={'Workshop': PASSWORD}, connects_during_scan=STATION)

        self.watch.looks(0, 5 * MINUTE)

        self.assertTrue(self.watch.when('iw', 'dev', 'wlan0', 'scan'))
        self.assertEqual(self.watch.when('hostapd', 'stop'), [])
        self.assertTrue(self.network.world()['access_point_running'])

    def test_device_that_only_stays_on_the_access_point_does_not_hold_the_box_off_its_network(self):
        cases = {
            'device that never opened the box page': lambda: None,
            'device that used the box page long ago': lambda: (
                self.uses_the_page(STATION_ADDRESS), setattr(self.watch.clock, 'ahead', 11 * MINUTE)),
            'device whose system asks other sites whether it reaches the internet': lambda: self.assertEqual(
                self.use_the_page(STATION_ADDRESS, path='/generate_204', host='connectivitycheck.example'), 302),
            'device whose browser opens another site, which the box sends on to its page': lambda: self.assertEqual(
                self.use_the_page(STATION_ADDRESS, path='/', host='another-site.example'), 302),
            'radio that cannot tell who is connected': lambda: self.network.change(stations=None),
            'person who used the box page from another address': lambda: self.uses_the_page(OTHER_ADDRESS),
            'device that names the one connected, straight to the box service': lambda: self.uses_the_page(
                OTHER_ADDRESS, BOX_SERVICE, sent={'X-Real-IP': STATION_ADDRESS}),
            'device that names the one connected, through the web server of the box': lambda: self.uses_the_page(
                OTHER_ADDRESS, WEB_SERVER, sent={'X-Real-IP': STATION_ADDRESS}),
        }
        for case, arrange in cases.items():
            with self.subTest(case):
                self.network.change(active=None, active_ssid=None, on_access_point=True, access_point_running=True,
                                    networks={'Workshop': PASSWORD}, stations=[STATION])
                self.watch.start_again()
                self.box_service_started()
                self.lease(int(time.time()) + 3600)
                arrange()

                self.watch.looks(0, 15 * MINUTE)

                self.assertBackOnTheNetworkKept()

    def test_device_that_drops_off_the_access_point_now_and_then_does_not_hold_the_box_off_its_network(self):
        self.network.change(networks={'Workshop': PASSWORD}, stations=[STATION])
        self.lease(int(time.time()) + 3600)

        for at in range(0, 60 * MINUTE, self.watch.program.LOOK_PERIOD):
            if at and not at % (9 * MINUTE):
                # Away at this look, back while the box listens: a phone that connects again now and then.
                self.network.change(stations=[], connects_during_scan=STATION)
            self.watch.look(at)

        self.assertBackOnTheNetworkKept()

    def test_person_who_comes_back_after_a_while_has_the_time_to_open_the_box_page_again(self):
        self.network.change(networks={}, stations=[STATION])
        self.lease(int(time.time()) + 3600)
        self.watch.looks(0, 2 * MINUTE)
        self.network.change(stations=[])
        self.watch.looks(2 * MINUTE, 20 * MINUTE)
        self.network.change(networks={'Workshop': PASSWORD}, stations=[STATION])
        looked = len(self.watch.history)

        self.watch.looks(20 * MINUTE, 29 * MINUTE)

        self.assertTrue(self.network.world()['access_point_running'])
        self.assertEqual(self.radio_taken(looked), [])

    def test_network_kept_not_heard_is_listened_for_again_and_joined_once_it_is_back(self):
        self.network.change(networks={})
        self.watch.looks(0, LONGEST_WAIT - MINUTE)

        self.assertGreaterEqual(len(self.watch.when('iw', 'dev', 'wlan0', 'scan')), 2)
        self.assertEqual(self.watch.when('hostapd', 'stop'), [])

        self.network.change(networks={'Workshop': PASSWORD})
        self.watch.looks(LONGEST_WAIT - MINUTE, 40 * MINUTE)

        self.assertBackOnTheNetworkKept()

    def test_radio_that_hears_nothing_while_it_serves_the_access_point_still_brings_the_box_back(self):
        self.network.change(networks={'Workshop': PASSWORD}, deaf_on_access_point=True)

        self.watch.looks(0, 20 * MINUTE)

        self.assertBackOnTheNetworkKept()
        self.assertLessEqual(self.watch.when('hostapd', 'stop')[0], LONGEST_WAIT + MINUTE)

    def test_network_never_heard_is_tried_anyway_no_more_often_than_the_longest_wait(self):
        self.network.change(networks={})

        self.watch.looks(0, 60 * MINUTE)

        tries = self.watch.when('hostapd', 'stop')
        self.assertGreaterEqual(len(tries), 2)
        self.assertGreaterEqual(min(later - earlier for earlier, later in zip(tries, tries[1:])), LONGEST_WAIT)
        world = self.network.world()
        self.assertTrue(world['access_point_running'])
        self.assertEqual([taking for taking in world['radio_taken_from_the_access_point'] if taking], [])

    def test_cable_plugged_in_while_the_access_point_serves_stops_it_unless_somebody_sets_the_box_up(self):
        cases = {
            'nobody connected': (lambda: None, False),
            'person who uses the box page through the access point': (lambda: (
                self.network.change(stations=[STATION]), self.lease(int(time.time()) + 3600),
                self.uses_the_page(STATION_ADDRESS)), True),
        }
        for case, (arrange, serves) in cases.items():
            with self.subTest(case):
                self.network.change(networks={}, on_access_point=True, access_point_running=True,
                                    dnsmasq_running=True, stations=[], addresses=ACCESS_POINT_ADDRESS)
                self.watch.start_again()
                self.watch.look(0)
                arrange()
                self.network.change(addresses=f'{ACCESS_POINT_ADDRESS} {SITE_ADDRESS}')

                self.watch.looks(MINUTE, 30 * MINUTE if serves else 2 * MINUTE)

                world = self.network.world()
                self.assertEqual(
                    (world['access_point_running'], world['on_access_point'], world['dnsmasq_running']),
                    (serves, serves, serves))
                self.assertEqual(self.network.access_point_starts(), [])

    def test_box_that_keeps_no_network_stops_its_access_point_on_a_cable_unless_somebody_sets_the_box_up(self):
        cases = {
            'nobody connected': (lambda: None, False),
            'person who uses the box page through the access point': (lambda: (
                self.network.change(stations=[STATION]), self.lease(int(time.time()) + 3600),
                self.uses_the_page(STATION_ADDRESS)), True),
        }
        for case, (arrange, serves) in cases.items():
            with self.subTest(case):
                # A new box, never given a Wi-Fi network: the access point started as the box started,
                # before the router gave the cable its address.
                (self.network.profiles / f'{PROFILE}.nmconnection').unlink(missing_ok=True)
                self.watch.card_copy.unlink(missing_ok=True)
                self.network.change(networks={}, on_access_point=True, access_point_running=True,
                                    dnsmasq_running=True, stations=[], addresses=ACCESS_POINT_ADDRESS)
                self.watch.start_again()
                self.box_service_started()
                self.watch.look(0)
                arrange()
                self.network.change(addresses=f'{ACCESS_POINT_ADDRESS} {SITE_ADDRESS}')
                looked = len(self.watch.history)

                self.watch.looks(MINUTE, 30 * MINUTE if serves else 2 * MINUTE)

                world = self.network.world()
                self.assertEqual(
                    (world['access_point_running'], world['on_access_point'], world['dnsmasq_running']),
                    (serves, serves, serves))
                self.assertEqual(self.network.access_point_starts(), [])
                # Nothing is kept: the box neither listens for a network nor joins one.
                self.assertEqual([call for _at, call in self.watch.history[looked:]
                                  if (call[:1] == ['iw'] and 'scan' in call) or 'up' in call], [])

    def test_join_that_fails_from_the_access_point_starts_it_again_and_is_tried_less_and_less_often(self):
        self.network.change(networks={'Workshop': 'password-changed-on-the-router'})

        self.watch.looks(0, 40 * MINUTE)

        world = self.network.world()
        self.assertTrue(world['access_point_running'])
        self.assertTrue(world['on_access_point'])
        self.assertLessAndLessOften(self.watch.when('hostapd', 'stop'))
        starts = world['radio_taken_from_the_access_point']
        self.assertEqual(len(starts), len(self.watch.when('hostapd', 'stop')))
        self.assertEqual([taking for taking in starts if taking], [])


class TestWifiHeldUntilWhatTheWatchStartedIsOver(WatchCase):
    """The access point the watch starts and the restart of the box service it asks for are over before the watch
    lets go of the Wi-Fi: a join asked from the box page meanwhile would be cut off by that restart."""

    def test_box_service_restarts_and_access_point_starts_while_the_watch_still_holds_the_wifi(self):
        on_access_point = {'on_access_point': True, 'access_point_running': True}
        cases = {
            'join from the access point': ({**on_access_point, 'networks': {'Workshop': PASSWORD}}, 'box service'),
            'join from the access point that fails': (
                {**on_access_point, 'networks': {'Workshop': 'password-changed-on-the-router'}}, 'access point'),
            'box long without any address': ({'networks': {}, 'addresses': ''}, 'access point'),
        }
        for case, (world, started) in cases.items():
            with self.subTest(case):
                self.keep(autoconnect=False)
                self.network.change(**{'on_access_point': False, 'access_point_running': False, 'active': None,
                                       'active_ssid': None, **world})
                self.watch.start_again()
                restarted = len(self.network.restarts())

                self.watch.looks(0, 15 * MINUTE)

                restarts = self.network.restarts()[restarted:]
                self.assertIn(started, [what for what, _held in restarts])
                self.assertEqual([what for what, held in restarts if not held], [])


class TestWatchAskedToStop(unittest.TestCase):
    """The watch is stopped and started again when an update installs another program of it: it ends the look it is
    in first, so that it never leaves the Wi-Fi halfway."""

    def setUp(self):
        common.require_software_box()
        directory = tempfile.mkdtemp(prefix='box-suite-wifi-watch-stop-')
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        self.network = wifi_common.NetworkManager(directory)
        self.files = self.network.directory / 'watch'
        self.files.mkdir()
        (self.files / 'viindoo-wifi.nmconnection').write_text('')

    def test_watch_asked_to_stop_during_a_join_ends_the_join_first(self):
        self.network.hold_profile(PROFILE, 'Workshop', PASSWORD, blocked=True)
        self.network.change(networks={'Workshop': PASSWORD}, addresses='', hold='every join')
        command = [sys.executable, '-I', '-c', WATCH_ALONE, str(wifi_common.WIFI_PROGRAM), str(self.files)]
        watch = subprocess.Popen(command, env=self.network.environment(), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        self.addCleanup(watch.kill)
        common.wait_until(lambda: ['connection', 'up', 'id', PROFILE] in [
            call[3:7] for call in self.network.calls() if call[:1] == ['nmcli']], 'the watch to join the network kept')

        watch.send_signal(signal.SIGTERM)
        time.sleep(1)
        self.assertIsNone(watch.poll())
        self.network.release()

        self.assertEqual(watch.wait(common.PROCESS_TIMEOUT), 0)
        self.assertEqual(self.network.world()['active_ssid'], 'Workshop')
        self.assertTrue(self.network.held()[PROFILE]['autoconnect'])
