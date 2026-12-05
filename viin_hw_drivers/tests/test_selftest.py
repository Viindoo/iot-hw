"""The self-test of the box: each layer it depends on, the diagnostic file, and the clock it takes from its server."""
import ctypes
import datetime
import json
import logging
import socket
import subprocess
import tempfile
import threading
import time
import types
from pathlib import Path
from unittest import mock

import common
import services_common as box
import wifi_common

CREDENTIAL = 'suite-credential-selftest'
CERTIFICATE = '/viin_hw/certificate'
SITE_ADDRESS = '192.0.2.50'
ROUTER = '192.0.2.1'
OWN_NAME = 'box.shop.example'
VIINDOO_NAME = 'k3x9.iot.viindoo.example'
# The wildcard name of the certificates of core's vendor, as core keeps it once a server handed it over,
# and the name core derives from it for a box at SITE_ADDRESS.
VENDOR_ZONE = '*.vendor-zone.example'
NAME_IN_THE_VENDOR_ZONE = f"{SITE_ADDRESS.replace('.', '-')}.{VENDOR_ZONE.removeprefix('*.')}"
NAME_ENDS = '2027-01-31T00:00:00Z'
# The end date of the certificate the web server serves, far enough away that it is not ending.
INSTALLED_ENDS = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=400)).strftime(
    '%Y-%m-%dT%H:%M:%SZ')
DAY = datetime.timedelta(days=1)
# The address of the box on its own access point, as core's access point script gives it.
ACCESS_POINT_ADDRESS = '10.11.12.1'
# The address a certificate of the box was made at: the box's own address on its access point.
EARLIER_ADDRESS = ACCESS_POINT_ADDRESS
WIFI_PASSWORD = 'box-suite-wifi-password-4R7'
WIFI_JOIN = '/iot_drivers/update_wifi'
WIFI_FORGET = '/iot_drivers/wifi_clear'
# The name of the profile of the network the box keeps.
WIFI_PROFILE = 'viindoo-wifi'
# A handler file of core that cannot be loaded, and a seam of the layer whose symbol moved in core.
BROKEN_HANDLER_AND_MOVED_SEAM = {
    'import serial\nimport threading': 'import serial\nraise ImportError("box suite")\nimport threading',
    'def _get_domain(self):': 'def _get_domain(self, refresh=False):',
}


def ends_in(days):
    """Give the end date of a certificate that ends `days` days from now, as lines carry it.

    :param days: days from now; negative for an end date in the past
    :rtype: str
    """
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


def lines_of(result):
    return {line['id']: [line['state'], line['reason']] for line in result['lines']}


def self_test_of_a_box_beside_a_server(port, up, channel):
    """Start a box and run its self-test.

    :param port: port of the server of the box
    :param up: whether the server listens on `port`
    :param channel: live channel the server gives to a report
    :return: the result of the self-test
    :rtype: dict
    """
    if up:
        common.FakeServer(port=port, channel=channel)
    with common.an_address():
        common.start()
        reporting = common.layer('reporting')
        common.wait_until(lambda: reporting.outcome()['state'] != reporting.NEVER, 'the first report of the box')
        if up and channel:
            common.wait_until(lambda: reporting.channel()['state'] == reporting.RECONNECTING,
                              'the live channel to fail on a server that has none')
        return common.layer('selftest').run(wait=20, refresh=True)


def self_test_beside_a_server(port, up, channel):
    """Give the state and the reason of each line of `self_test_of_a_box_beside_a_server`."""
    return lines_of(self_test_of_a_box_beside_a_server(port, up, channel))


def actions_beside_a_server(port, up, channel):
    """Give the action of each line of `self_test_of_a_box_beside_a_server`."""
    return {line['id']: line['action'] for line in self_test_of_a_box_beside_a_server(port, up, channel)['lines']}


def self_test_of_a_box_whose_core_moved():
    """Start a box whose core holds a handler file that cannot be loaded and moved a symbol of a seam."""
    common.start(common.configuration_file(
        tempfile.mkdtemp(prefix='box-suite-'), core_changes=BROKEN_HANDLER_AND_MOVED_SEAM))
    common.load_core_handlers()
    handlers = common.layer('seams.handlers')
    common.wait_until(lambda: handlers.handler_files()['loaded'], 'core to load its device handlers')
    return lines_of(common.layer('selftest').run(wait=0))


def browser_address_line_after_a_start(address):
    """Start a box that holds `address` and gives it to browsers. Meant for `common.in_new_process`.

    :return: ``accept_again``, what its browser address line says of it, and ``certificate``, the fingerprint of the
        certificate installed once the line was worked out
    :rtype: dict
    """
    chosen = {'address': address, 'source': 'address', 'core': address}
    with box.network({'eth0': address}):
        common.start()
        with mock.patch.object(common.layer('seams.identity'), 'reported_address', return_value=chosen):
            lines = common.layer('selftest').run(wait=0, refresh=True)['lines']
        line = next(line for line in lines if line['id'] == 'browser_address')
        return {'accept_again': line['details'].get('accept_again'),
                'certificate': common.fingerprint(common.web_certificate())}


class _UnsynchronisedLibrary:
    """The C library, as far as the clock of a box that no time server keeps."""

    def __init__(self, library):
        self._library = library

    def adjtimex(self, timex):
        timex._obj.status = 0x0040
        return 5

    def __getattr__(self, name):
        return getattr(self._library, name)


def clock_a_paired_box_sets_at_its_start():
    """Start a paired box whose clock no time server keeps.

    :return: the times the box asked the system to set its clock to
    :rtype: list
    """
    load = ctypes.CDLL

    def library(name, *arguments, **options):
        found = load(name, *arguments, **options)
        return _UnsynchronisedLibrary(found) if name is None else found

    ctypes.CDLL = library
    with box.clock_commands() as asked:
        common.start()
        try:
            common.wait_until(lambda: asked, 'the box to set its clock', 20)
        except AssertionError:
            pass
        return list(asked)


class SelfTestCase(common.BoxCase):

    def lines(self, wait=20):
        return lines_of(common.layer('selftest').run(wait=wait, refresh=True))

    def line(self, identifier, wait=20):
        """Give the line of the self-test with the id `identifier`.

        :return: the line, with its state, reason, action and details
        :rtype: dict
        """
        lines = common.layer('selftest').run(wait=wait, refresh=True)['lines']
        return next(line for line in lines if line['id'] == identifier)


class TestNetworkLine(SelfTestCase):

    def test_box_without_an_address_names_the_network_as_failing(self):
        self.assertEqual(self.lines()['network'], ['failed', 'no_address'])

    def test_box_with_a_link_local_address_only_names_the_network_as_failing(self):
        # The link-local range is the case under test.
        with box.network({'eth0': '169.254.3.3'}):
            self.assertEqual(self.lines()['network'], ['failed', 'link_local_only'])

    def test_box_with_an_address_and_a_router_has_its_network_in_order(self):
        with box.network({'eth0': SITE_ADDRESS}, gateway=ROUTER):
            self.assertEqual(self.lines()['network'][0], 'ok')

    def test_box_on_its_access_point_alone_asks_for_a_network(self):
        with box.network({'wlan0': ACCESS_POINT_ADDRESS}):
            line = self.line('network')

        self.assertEqual((line['state'], line['reason'], line['details']['kind']),
                         ('warning', 'access_point', 'access_point'))

    def test_box_on_a_cable_whose_access_point_still_serves_is_on_the_cable(self):
        with box.network({'eth0': SITE_ADDRESS, 'wlan0': ACCESS_POINT_ADDRESS}, gateway=ROUTER):
            line = self.line('network')

        self.assertEqual((line['state'], line['reason'], line['details']['kind']), ('ok', 'wired', 'wired'))


class TestNetworkLineAfterAJoin(SelfTestCase):
    """The Network line tells why the latest join of a Wi-Fi network from the page failed, while it is the latest."""

    def note_join(self, result, ssid='Workshop'):
        """Write the record of the box as if its latest join ended in `result`."""
        wifi = common.layer('wifi')
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='box-suite-')))
        self.enterContext(mock.patch.object(wifi, 'LAST_JOIN', directory / 'last-join.json'))
        wifi.LAST_JOIN.write_text(json.dumps({'ssid': ssid, 'result': result, 'at': time.time()}))

    def test_box_that_could_not_join_for_its_password_warns_beside_a_network_it_is_not_on(self):
        self.note_join('password_refused')
        with box.network({'wlan0': ACCESS_POINT_ADDRESS}):
            line = self.line('network')

        self.assertEqual((line['state'], line['reason'], line['action'], line['details']['join_ssid']),
                         ('warning', 'join_password_refused', 'join_wifi', 'Workshop'))

    def test_box_that_could_not_reach_the_network_warns_beside_a_network_it_is_not_on(self):
        self.note_join('not_reached')
        with box.network({'wlan0': ACCESS_POINT_ADDRESS}):
            line = self.line('network')

        self.assertEqual((line['state'], line['reason'], line['details']['join_ssid']),
                         ('warning', 'join_not_reached', 'Workshop'))

    def test_box_on_a_cable_still_warns_while_its_latest_join_failed(self):
        self.note_join('not_reached')
        with box.network({'eth0': SITE_ADDRESS}, gateway=ROUTER):
            line = self.line('network')

        self.assertEqual((line['state'], line['reason']), ('warning', 'join_not_reached'))

    def test_box_whose_latest_join_did_not_fail_keeps_the_line_it_had(self):
        for result in ('joined', 'busy'):
            with self.subTest(result):
                self.note_join(result)
                with box.network({'eth0': SITE_ADDRESS}, gateway=ROUTER):
                    line = self.line('network')

                self.assertEqual((line['state'], line['reason']), ('ok', 'wired'))

    def test_page_data_holds_the_latest_join_and_none_before_any(self):
        self.assertIsNone(self.request(box.STATUS).get_json()['network']['last_join'])
        self.note_join('password_refused')

        record = self.request(box.STATUS).get_json()['network']['last_join']

        self.assertEqual((record['ssid'], record['result']), ('Workshop', 'password_refused'))


class TestServerLines(SelfTestCase):

    def test_box_whose_server_is_down_names_the_server_as_failing(self):
        server = self.box_with_server(CREDENTIAL)
        server.close()

        self.assertEqual(self.lines()['server'][0], 'failed')

    def test_box_whose_server_answers_has_its_server_in_order(self):
        self.box_with_server(CREDENTIAL)

        self.assertEqual(self.lines()['server'], ['ok', 'reachable'])

    def test_box_whose_server_name_does_not_resolve_names_the_name_resolution_as_failing(self):
        common.store_box_configuration(remote_server='http://box-suite.invalid:8069', token=CREDENTIAL)

        self.assertEqual(self.lines()['name_resolution'][0], 'failed')


class TestCertificateLine(SelfTestCase):

    def test_server_whose_certificate_nobody_vouches_for_names_the_certificate_as_failing(self):
        server = self.server(certificate=common.make_certificate('localhost'))
        common.store_box_configuration(remote_server=server.url, token=CREDENTIAL)

        self.assertEqual(self.lines()['certificate'], ['failed', 'untrusted'])

    def test_server_whose_certificate_nobody_vouches_for_is_met_by_pairing_again(self):
        server = self.server(certificate=common.make_certificate('localhost'))
        common.store_box_configuration(remote_server=server.url, token=CREDENTIAL)

        self.assertEqual(self.line('certificate')['action'], 'pair_again')

    def test_server_whose_certificate_the_installer_trusted_has_its_certificate_in_order(self):
        self.box_with_server(CREDENTIAL, certificate=common.make_certificate('localhost'))

        self.assertEqual(self.lines()['certificate'], ['ok', 'trusted_by_you'])

    def test_server_reached_without_https_is_warned_about(self):
        self.box_with_server(CREDENTIAL)

        self.assertEqual(self.lines()['certificate'][0], 'warning')


class TestClockLine(SelfTestCase):

    def setUp(self):
        super().setUp()
        self.server_of_the_box = self.box_with_server(CREDENTIAL)
        self.server_of_the_box.clock = common.utc_now() + DAY

    def test_clock_of_a_box_no_time_server_keeps_is_failing_when_its_server_says_another_time(self):
        with mock.patch.object(common.layer('selftest'), 'clock_synchronised', return_value=False):
            line = self.lines()['clock']

        self.assertEqual(line, ['failed', 'wrong'])

    def test_clock_a_time_server_keeps_is_not_blamed_when_its_server_says_another_time(self):
        with mock.patch.object(common.layer('selftest'), 'clock_synchronised', return_value=True):
            line = self.lines()['clock']

        self.assertEqual(line[0], 'warning')
        self.assertNotEqual(line[1], 'wrong')


class ServerAtAPortCase(common.BoxStateCase):

    def lines_beside(self, up, channel='box-suite-channel', child=self_test_beside_a_server):
        port = common.closed_port()
        common.store_box_configuration(remote_server=f'http://127.0.0.1:{port}', token=CREDENTIAL)
        return common.in_new_process(child, port=port, up=up, channel=channel)


class TestRegistrationAndLiveChannelLines(ServerAtAPortCase):

    def test_box_whose_server_took_its_report_but_whose_live_channel_fails_names_the_live_channel(self):
        lines = self.lines_beside(up=True)

        self.assertEqual(lines['registration'], ['ok', 'accepted'])
        self.assertEqual(lines['live_channel'], ['failed', 'reconnecting'])

    def test_box_whose_server_refuses_its_report_names_the_registration_as_failing(self):
        lines = self.lines_beside(up=True, channel='')

        self.assertEqual(lines['registration'], ['failed', 'refused'])

    def test_box_whose_server_refuses_its_report_is_told_to_reset_it_then_pair_it(self):
        actions = self.lines_beside(up=True, channel='', child=actions_beside_a_server)

        self.assertEqual(actions['registration'], 'reset_then_pair')

    def test_box_whose_server_is_down_names_the_registration_and_the_server_as_failing(self):
        lines = self.lines_beside(up=False)

        self.assertEqual(lines['registration'], ['failed', 'unreachable'])
        self.assertEqual(lines['server'][0], 'failed')


def _hold_the_device_loop(manager):
    """Stop the device loop of core `manager` at the start of its next pass, for the rest of the process.

    Once the box has a server the loop reports by itself, at a moment the test does not choose.
    """
    held = threading.Event()
    look = manager._get_changes_to_send

    def changes_to_send():
        if threading.current_thread() is manager:
            held.set()
            threading.Event().wait()
        return look()

    manager._get_changes_to_send = changes_to_send
    common.wait_until(held.is_set, 'the device loop of core to start a pass')


def moments_seen_after_the_clock_of_the_box_jumps(port, paired_by_report):
    """Correct the wall clock of a box by two days after it noted a moment, then run its self-test 5 seconds later.

    Meant for `common.in_new_process`.

    :param paired_by_report: whether the server accepted the box by a report, else by its live channel
    :return: the details of each line of the self-test, by line id
    :rtype: dict
    """
    with common.an_address():
        common.start()
        reporting = common.layer('reporting')
        manager = common.core('main').manager
        _hold_the_device_loop(manager)
        common.store_box_configuration(remote_server=f'http://127.0.0.1:{port}', token=CREDENTIAL)
        clock = types.SimpleNamespace(wall=1_800_000_000.0, mono=1000.0)
        reporting.time = types.SimpleNamespace(time=lambda: clock.wall, monotonic=lambda: clock.mono)
        if paired_by_report:
            common.FakeServer(port=port, channel='box-suite-channel')
            manager._send_all_devices()
        else:
            reporting.channel_opened()
        clock.wall += 2 * 86400
        clock.mono += 5
        lines = common.layer('selftest').run(wait=0, refresh=True)['lines']
        return {line['id']: line['details'] for line in lines}


class TestMomentsOfTheBoxStayRightWhenItsClockIsCorrected(common.BoxStateCase):

    def test_moment_the_server_accepted_the_box_is_5_seconds_ago_when_the_clock_jumped_two_days_after_it(self):
        details = common.in_new_process(
            moments_seen_after_the_clock_of_the_box_jumps, port=common.closed_port(), paired_by_report=True)

        self.assertEqual(details['registration']['accepted_age'], 5)

    def test_moment_the_live_channel_took_its_state_is_5_seconds_ago_when_the_clock_jumped_two_days_after_it(self):
        details = common.in_new_process(
            moments_seen_after_the_clock_of_the_box_jumps, port=common.closed_port(), paired_by_report=False)

        self.assertEqual(details['live_channel']['since_age'], 5)


class TestDriversAndLayerLines(common.BoxStateCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lines = common.in_new_process(self_test_of_a_box_whose_core_moved)

    def test_handler_file_that_cannot_be_loaded_names_the_drivers_as_failing(self):
        self.assertEqual(self.lines['drivers'], ['failed', 'failed_to_load'])

    def test_seam_whose_symbol_moved_names_the_layer_as_failing(self):
        self.assertEqual(self.lines['layer'], ['failed', 'not_in_place'])


class TestBrowserAddressLine(SelfTestCase):

    def address_line(self):
        lines = common.layer('selftest').run(wait=0, refresh=True)['lines']
        return next(line for line in lines if line['id'] == 'browser_address')

    def test_self_test_shows_that_browsers_are_given_the_name_of_the_installer(self):
        common.store_box_configuration(viin_box_address=OWN_NAME)

        line = self.address_line()

        self.assertEqual((line['details']['address'], line['details']['kind']), (OWN_NAME, 'own_name'))

    def test_self_test_shows_that_browsers_are_given_an_address_of_the_site(self):
        with mock.patch.object(common.core('tools.helpers'), 'get_ip', return_value=SITE_ADDRESS):
            line = self.address_line()

        self.assertEqual((line['details']['address'], line['details']['kind']), (SITE_ADDRESS, 'address'))

    def test_box_without_an_address_of_the_site_warns_that_browsers_get_its_local_name(self):
        line = self.address_line()

        self.assertEqual(line['details']['kind'], 'local_name')
        self.assertEqual(line['state'], 'warning')

    def test_self_test_shows_that_browsers_get_the_address_of_the_site_when_core_knows_the_zone_of_its_vendor(self):
        common.store_box_configuration(subject=VENDOR_ZONE)
        with mock.patch.object(common.core('tools.helpers'), 'get_ip', return_value=SITE_ADDRESS), \
                box.network({'eth0': SITE_ADDRESS}):
            line = self.address_line()

        self.assertEqual((line['details']['address'], line['details']['kind']), (SITE_ADDRESS, 'address'))

    def test_page_data_give_browsers_the_address_of_the_site_when_core_knows_the_zone_of_its_vendor(self):
        common.store_box_configuration(subject=VENDOR_ZONE)
        with mock.patch.object(common.core('tools.helpers'), 'get_ip', return_value=SITE_ADDRESS), \
                box.network({'eth0': SITE_ADDRESS}):
            given = self.request(box.STATUS).get_json()['advanced']['box_address']

        self.assertEqual((given['address'], given['kind']), (SITE_ADDRESS, 'address'))

    def healthy_line_for(self, source, address, installed_kind):
        """Give the line of a box that serves a certificate of `installed_kind` and gives browsers `address`."""
        return self.line_for(source, address, installed_kind, INSTALLED_ENDS)

    def line_for(self, source, address, installed_kind, installed_ends):
        """Give the line of a box that gives browsers `address` of `source` and serves a certificate of `installed_kind`
        issued for that address and ending at `installed_ends`."""
        trust, identity = common.layer('trust'), common.layer('seams.identity')
        installed = {'kind': installed_kind, 'expiry': installed_ends, 'subject': 'CN=box', 'names': [address]}
        chosen = {'address': address, 'source': source, 'core': address}
        with mock.patch.object(trust, 'box_certificate', return_value=installed), \
                mock.patch.object(identity, 'reported_address', return_value=chosen):
            return self.address_line()

    def test_certificate_of_the_image_is_warned_about_whatever_address_browsers_are_given(self):
        for source, address in {'own_name': OWN_NAME, 'address': SITE_ADDRESS}.items():
            with self.subTest(source):
                line = self.line_for(source, address, 'shipped', INSTALLED_ENDS)

                self.assertEqual((line['state'], line['reason'], line['action']),
                                 ('warning', 'shared_certificate', 'restart_box'))

    def test_certificate_browsers_get_at_an_address_of_the_site_is_judged_by_its_own_end(self):
        cases = {
            'certificate the box made, ended': ('box', ends_in(-1), ('failed', 'certificate_expired', 'restart_box')),
            'certificate of the customer, ended': (
                'customer', ends_in(-1), ('failed', 'certificate_expired', 'renew_own_certificate')),
            'certificate the box made, ending': ('box', ends_in(10), ('warning', 'certificate_ending', 'restart_box')),
            'certificate of the customer, ending': (
                'customer', ends_in(10), ('warning', 'certificate_ending', 'renew_own_certificate')),
        }
        for case, (installed_kind, installed_ends, expected) in cases.items():
            with self.subTest(case):
                line = self.line_for('address', SITE_ADDRESS, installed_kind, installed_ends)

                self.assertEqual((line['state'], line['reason'], line['action']), expected)

    def test_healthy_line_names_the_certificate_browsers_get_and_its_end_date(self):
        cases = {
            'certificate the box made': ('address', SITE_ADDRESS, 'box', ('box', INSTALLED_ENDS)),
            'certificate of the customer': ('own_name', OWN_NAME, 'customer', ('customer', INSTALLED_ENDS)),
        }
        for case, (source, address, installed_kind, expected) in cases.items():
            with self.subTest(case):
                line = self.healthy_line_for(source, address, installed_kind)

                self.assertEqual(line['state'], 'ok', line)
                self.assertEqual((line['details']['certificate_kind'], line['details']['certificate_ends']), expected)

    def test_certificate_the_web_server_refused_to_take_asks_for_a_restart(self):
        trust = common.layer('trust')
        self.keep_web_certificate()
        # A look that serves what the box holds leaves nothing waiting for the web server after the test.
        self.addCleanup(trust.refresh_box_certificate)
        common.install_web_certificate(box.box_made_certificate(self.own_names(SITE_ADDRESS), lasting_days=59))
        common.serve_web_certificate()
        with box.network({'eth0': SITE_ADDRESS}), common.failing('nginx'), \
                self.assertRaises((OSError, subprocess.SubprocessError)):
            trust.refresh_box_certificate()
        line = self.healthy_line_for('address', SITE_ADDRESS, 'box')

        self.assertEqual([line['state'], line['reason'], line['action']],
                         ['warning', 'certificate_not_served', 'restart_box'])

    def own_names(self, *addresses):
        host = socket.gethostname()
        return [host, f'{host}.local', *addresses]

    def line_for_address_with(self, certificate=None, address=SITE_ADDRESS):
        """Give the browser address line of a box that holds `address` and gives it to browsers.

        :param certificate: the `Certificate` the web server serves, when one is given
        """
        if certificate:
            self.keep_web_certificate()
            common.install_web_certificate(certificate)
        chosen = {'address': address, 'source': 'address', 'core': address}
        with mock.patch.object(common.layer('seams.identity'), 'reported_address', return_value=chosen), \
                box.network({'eth0': address}):
            return self.address_line()

    def test_own_certificate_made_at_another_address_and_about_to_be_made_again_is_pending_with_no_action(self):
        line = self.line_for_address_with(box.box_made_certificate(self.own_names(EARLIER_ADDRESS)))

        self.assertEqual((line['state'], line['reason'], line['action']), ('pending', 'certificate_being_made', ''))

    def test_own_certificate_whose_remaking_failed_asks_for_a_restart(self):
        self.keep_web_certificate()
        common.install_web_certificate(box.box_made_certificate(self.own_names(EARLIER_ADDRESS)))
        trust = common.layer('trust')
        # A look that succeeds clears the memory of the one that failed.
        self.addCleanup(trust.refresh_box_certificate)
        with box.network({'eth0': SITE_ADDRESS}), common.failing('sudo'), \
                self.assertRaises((OSError, subprocess.SubprocessError)):
            trust.refresh_box_certificate()

        line = self.line_for_address_with()

        self.assertEqual((line['state'], line['reason'], line['action']),
                         ('warning', 'certificate_not_for_address', 'restart_box'))

    def test_certificate_of_the_customer_that_does_not_cover_the_address_is_theirs_to_renew(self):
        customer = common.make_certificate(OWN_NAME, valid_until=common.utc_now() + 400 * DAY)

        line = self.line_for_address_with(customer)

        self.assertEqual((line['state'], line['reason'], line['action']),
                         ('warning', 'certificate_not_for_address', 'renew_own_certificate'))

    def serving(self, certificate):
        """Have the web server of the box present `certificate`, or none when it is ``None``."""
        self.keep_web_certificate()
        box.keep_files(self, common.core('tools.helpers').path_file(common.layer('trust').RENEWAL_FILE))
        if certificate:
            common.install_web_certificate(certificate)
        else:
            common.as_root('rm', '-f', str(common.WEB_CERTIFICATE))

    def while_the_box_holds_the_site_address(self, action):
        with box.network({'eth0': SITE_ADDRESS}):
            action()

    def test_certificate_the_box_made_in_place_of_one_it_had_made_is_to_be_accepted_again_for_seven_days(self):
        trust = common.layer('trust')
        self.serving(box.box_made_certificate(self.own_names(EARLIER_ADDRESS)))
        self.while_the_box_holds_the_site_address(trust.refresh_box_certificate)
        made = common.utc_now()
        cases = {'the day it was made': (0, True), 'six days later': (6, True), 'eight days later': (8, False)}
        for case, (days, accept_again) in cases.items():
            with self.subTest(case), mock.patch.object(trust, 'utc_now', return_value=made + days * DAY):
                line = self.line_for_address_with()

                self.assertEqual(line['state'], 'ok', line)
                self.assertIs(line['details']['accept_again'], accept_again)
                self.assertTrue(line['details']['certificate_made_at'])

    def test_certificate_the_box_made_in_place_of_one_it_had_not_made_is_never_to_be_accepted_again(self):
        trust = common.layer('trust')
        replaced = {
            'its first certificate, in place of the one of the image': (
                common.make_certificate(common.SHIPPED_COMMON_NAME), trust.refresh_box_certificate),
            'in place of none': (None, trust.refresh_box_certificate),
            'in place of the certificate of the customer': (
                common.make_certificate(OWN_NAME, valid_until=common.utc_now() + 400 * DAY),
                trust.restore_box_certificate),
        }
        for case, (certificate, made_by) in replaced.items():
            with self.subTest(case):
                self.serving(certificate)
                self.while_the_box_holds_the_site_address(made_by)

                line = self.line_for_address_with()

                self.assertEqual(line['state'], 'ok', line)
                self.assertIs(line['details']['accept_again'], False)
                self.assertTrue(line['details']['certificate_made_at'])

    def test_box_certificate_put_back_after_the_customer_one_is_never_to_be_accepted_again_after_a_renewal(self):
        self.serving(box.box_made_certificate(self.own_names(EARLIER_ADDRESS)))
        self.while_the_box_holds_the_site_address(common.layer('trust').refresh_box_certificate)
        renewed = self.line_for_address_with()
        customer = common.make_certificate(OWN_NAME, valid_until=common.utc_now() + 400 * DAY)
        installed = self.call(CERTIFICATE, certificate=customer.pem, key=customer.key_pem, host_name=OWN_NAME)
        self.while_the_box_holds_the_site_address(lambda: self.call(CERTIFICATE, restore=True))

        line = self.line_for_address_with()

        self.assertIs(renewed['details']['accept_again'], True)
        self.assertEqual(installed.get('status'), 'installed', installed)
        self.assertEqual((line['state'], line['details']['certificate_kind']), ('ok', 'box'), line)
        self.assertIs(line['details']['accept_again'], False)

    def test_certificate_the_box_made_in_place_of_one_it_had_made_is_still_to_be_accepted_again_after_a_restart(self):
        self.serving(box.box_made_certificate(self.own_names(EARLIER_ADDRESS)))
        self.while_the_box_holds_the_site_address(common.layer('trust').refresh_box_certificate)
        made = common.fingerprint(common.web_certificate())

        restarted = common.in_new_process(browser_address_line_after_a_start, address=SITE_ADDRESS)

        self.assertEqual(restarted['certificate'], made)
        self.assertIs(restarted['accept_again'], True)

    def test_certificate_of_the_customer_is_never_to_be_accepted_again(self):
        customer = common.make_certificate(SITE_ADDRESS, valid_until=common.utc_now() + 400 * DAY)

        line = self.line_for_address_with(customer)

        self.assertEqual(line['state'], 'ok', line)
        self.assertNotIn('accept_again', line['details'])

    def test_line_answers_a_state_with_an_instruction_whatever_name_it_is_given(self):
        identity = common.layer('seams.identity')
        for kind in ('own_name', 'address', 'local_name'):
            chosen = {'address': NAME_IN_THE_VENDOR_ZONE, 'source': kind, 'core': NAME_IN_THE_VENDOR_ZONE}
            with self.subTest(kind=kind), mock.patch.object(identity, 'reported_address', return_value=chosen):
                line = self.address_line()

                self.assertNotEqual(line['reason'], 'box_error')
                self.assertIn(line['state'], ('ok', 'warning', 'failed'))
                self.assertTrue(line['state'] == 'ok' or line['action'], line)


class TestBrowserAddressLineWhileTheWebServerRefusesACertificate(common.BoxStateCase):

    def looks(self):
        """Give `follow_a_certificate_the_web_server_refused_to_take`, run once for the class."""
        cls = type(self)
        if '_looks' not in vars(cls):
            self.keep_web_certificate()
            cls._looks = common.in_new_process(
                box.follow_a_certificate_the_web_server_refused_to_take, address=SITE_ADDRESS)
        return cls._looks

    def test_certificate_the_web_server_refused_to_take_asks_for_a_restart_until_a_reload_serves_it(self):
        looks = self.looks()

        self.assertEqual(looks['meanwhile']['line'], ['warning', 'certificate_not_served', 'restart_box'])
        self.assertEqual(looks['after']['line'][0], 'ok', looks['after'])


class TestViindooNameLine(SelfTestCase):

    def setUp(self):
        super().setUp()
        box.keep_files(self, box.STATE_FILE)
        common.store_box_configuration(remote_server='http://127.0.0.1:9', token=CREDENTIAL)

    def answered(self, **record):
        """Record `record` as the last answer of the server to the question of the box for a name."""
        common.layer('update').change_state(lambda state: state.update(public_name=record))

    def test_customer_server_that_offers_no_name_is_neutral(self):
        self.answered(status='unavailable', reason='no_provider')

        self.assertEqual(self.lines(wait=0)['viindoo_name'][0], 'neutral')

    def test_name_switched_off_by_an_administrator_is_neutral(self):
        self.answered(status='unavailable', reason='disabled')

        self.assertEqual(self.lines(wait=0)['viindoo_name'][0], 'neutral')

    def test_name_is_neutral_for_a_box_with_the_certificate_of_the_installer(self):
        self.keep_web_certificate()
        common.install_web_certificate(common.make_certificate(OWN_NAME, valid_until=common.utc_now() + 400 * DAY))
        common.store_box_configuration(viin_box_address=OWN_NAME)
        self.answered(status='refused', reason='address_not_private')

        line = self.line('viindoo_name', wait=0)

        self.assertEqual((line['state'], line['reason'], line['action']), ('neutral', 'own_certificate', ''))

    def test_name_is_neutral_and_asks_nothing_for_a_box_given_a_typed_name_and_serving_its_own_certificate(self):
        host = socket.gethostname()
        self.keep_web_certificate()
        common.install_web_certificate(box.box_made_certificate([host, f'{host}.local', OWN_NAME]))
        common.store_box_configuration(viin_box_address=OWN_NAME)
        self.answered(status='refused', reason='address_not_private')

        line = self.line('viindoo_name', wait=0)

        self.assertEqual((line['state'], line['reason'], line['action']), ('neutral', 'own_name', ''))

    def test_name_refused_for_an_address_that_is_not_private_is_warned_about(self):
        self.answered(status='refused', reason='address_not_private')

        self.assertEqual(self.lines(wait=0)['viindoo_name'], ['warning', 'address_not_private'])

    def line_of_the_name(self, **record):
        self.answered(**record)
        return self.line('viindoo_name', wait=0)

    def test_box_the_server_does_not_know_is_told_to_reset_it_then_pair_it(self):
        line = self.line_of_the_name(status='unavailable', reason='box_unknown')

        self.assertEqual((line['state'], line['reason'], line['action']), ('warning', 'box_unknown', 'reset_then_pair'))

    def test_name_that_ended_asks_one_thing_of_the_person_by_what_the_server_last_answered(self):
        answers = {
            'server not reached': ('unreachable:no_answer', 'check_server'),
            'limit reached': ('refused:limit_reached', 'ask_administrator'),
            'address not private': ('refused:address_not_private', 'use_own_certificate'),
            'any other answer': ('refused:server_error', 'contact_support'),
            'no answer kept': ('', 'contact_support'),
        }
        for case, (last_answer, action) in answers.items():
            with self.subTest(case):
                line = self.line_of_the_name(
                    status='issued', fqdn=VIINDOO_NAME, not_after='2020-01-31T00:00:00Z', check='ok',
                    last_answer=last_answer)

                self.assertEqual((line['state'], line['reason'], line['action']), ('warning', 'expired', action))

    def test_name_the_box_could_not_check_on_its_own_site_is_met_by_restarting_the_box(self):
        line = self.line_of_the_name(
            status='issued', fqdn=VIINDOO_NAME, not_after=NAME_ENDS, check='wrong_certificate')

        self.assertEqual((line['state'], line['reason'], line['action']),
                         ('warning', 'name_check_failed', 'restart_for_name'))

    def test_page_data_carries_the_name_its_end_and_its_state(self):
        common.store_box_configuration(viin_managed_name=VIINDOO_NAME)
        self.answered(status='issued', fqdn=VIINDOO_NAME, not_after=NAME_ENDS, check='ok')

        data = self.request('/viin_hw/status').get_json()

        name = data.get('advanced', {}).get('viindoo_name', {})
        self.assertEqual(
            (name.get('name'), name.get('not_after'), name.get('state')), (VIINDOO_NAME, NAME_ENDS, 'issued'))


class TestIdentityOfTheBox(SelfTestCase):
    """What the page says of who the box is: the identifier core gives it, its hardware address and its host name."""

    def identity(self):
        return self.request('/viin_hw/status').get_json()['advanced']['identity']

    def test_identity_names_the_identifier_of_core_the_hardware_address_and_the_host_name(self):
        with common.named('box-suite-host'), mock.patch.object(
                common.core('tools.helpers'), 'get_mac_address', return_value='02:00:5e:00:53:01'):
            identity = self.identity()

        self.assertEqual(
            (identity['identifier'], identity['mac_address'], identity['hostname']),
            (common.box_identifier(), '02:00:5e:00:53:01', 'box-suite-host'))

    def test_identity_holds_no_serial_number_apart_from_the_identifier(self):
        self.assertNotIn('serial_number', self.identity())

    def test_diagnostic_file_names_the_identifier_of_the_box(self):
        text, _name = common.layer('selftest').diagnostic()

        self.assertIn(common.box_identifier(), text)


class TestWifiNameOfTheBox(SelfTestCase):
    """The name of the Wi-Fi network is the one core reads from the radio."""

    def test_self_test_shows_the_network_core_says_the_radio_is_on(self):
        with box.network({'wlan0': '192.0.2.40'}), mock.patch.object(
                common.core('tools.wifi'), 'get_current', return_value='Workshop'):
            network = self.request('/viin_hw/status').get_json()['network']

        self.assertEqual((network['kind'], network['ssid']), ('wifi', 'Workshop'))

    def test_box_whose_radio_is_on_no_network_shows_no_name(self):
        with box.network({'wlan0': '192.0.2.40'}), mock.patch.object(
                common.core('tools.wifi'), 'get_current', return_value=None):
            network = self.request('/viin_hw/status').get_json()['network']

        self.assertEqual(network['ssid'], '')


class TestWifiNetworkNamedByItsOwnName(common.BoxCase):
    """The box page and the self-test name the Wi-Fi network the box is on, not the connection of NetworkManager
    that joins it: the connection of a network the person joined is the profile of the box, whatever the network is
    called."""

    def setUp(self):
        super().setUp()
        self.network = wifi_common.network_manager(self)

    def network_of_the_box(self, connection, addresses=None):
        """The `network` of the status the box gives while NetworkManager says the radio is on `connection`."""
        with box.network(addresses or {'wlan0': '192.0.2.40'}), mock.patch.object(
                common.core('tools.wifi'), 'get_current', return_value=connection):
            return self.request('/viin_hw/status').get_json()['network']

    def test_network_joined_from_the_page_is_named_by_its_own_name_and_not_by_the_profile_of_the_box(self):
        names = {
            'plain name': 'Workshop',
            'name in Vietnamese': 'Xưởng in số 3',
            'signs nmcli writes with a backslash': 'Shop:2\\x\\',
        }
        for case, name in names.items():
            with self.subTest(case):
                self.network.change(networks={name: WIFI_PASSWORD})
                with wifi_common.settled():
                    answer = self.call(WIFI_JOIN, essid=name, password=WIFI_PASSWORD, persistent=True)
                self.assertEqual(answer.get('status'), 'success', answer)

                # NetworkManager calls the connection of a kept network by the profile of the box.
                network = self.network_of_the_box(common.layer('wifi').PROFILE)

                self.assertEqual(network['ssid'], name)
                self.assertNotEqual(network['ssid'], common.layer('wifi').PROFILE)

    def test_network_being_joined_is_named_by_its_own_name_and_not_by_the_trial_profile(self):
        trial = common.layer('wifi').TRIAL_PROFILE
        self.network.hold_profile(trial, 'Workshop', WIFI_PASSWORD)

        network = self.network_of_the_box(trial)

        self.assertEqual(network['ssid'], 'Workshop')

    def test_access_point_is_named_by_its_own_name_whatever_connection_core_reports(self):
        network = self.network_of_the_box('Wired connection 1', {'wlan0': ACCESS_POINT_ADDRESS})

        self.assertEqual(network['kind'], 'access_point')
        self.assertTrue(network['ssid'].startswith('Viindoo-IoT'), network['ssid'])

    def test_connection_that_networkmanager_holds_no_profile_for_is_named_as_core_names_it(self):
        self.assertEqual(self.network_of_the_box('Office')['ssid'], 'Office')

    def test_diagnostic_details_of_the_network_line_name_the_network(self):
        self.network.hold_profile(common.layer('wifi').PROFILE, 'Workshop', WIFI_PASSWORD)
        with box.network({'wlan0': '192.0.2.40'}), mock.patch.object(
                common.core('tools.wifi'), 'get_current', return_value=common.layer('wifi').PROFILE):
            lines = self.request('/viin_hw/status').get_json()['selftest']['lines']

        details = next(line for line in lines if line['id'] == 'network')['details']
        self.assertEqual(details['ssid'], 'Workshop')


class TestPageDataOfCoreIsClosed(SelfTestCase):

    def test_page_data_of_core_with_its_keys_of_the_vendor_is_not_served(self):
        self.assertEqual(self.request(box.PAGE_DATA).status_code, 404)

    def test_page_reads_the_status_of_the_layer_with_the_log_levels_the_box_offers(self):
        status = self.request('/viin_hw/status').get_json()

        self.assertNotIn('debug', status['offered_log_levels']['root'])
        self.assertIn('debug', status['offered_log_levels']['odoo'])


class TestBoxLog(SelfTestCase):

    def test_failing_line_is_written_once_to_the_box_log_however_often_the_self_test_runs(self):
        with box.network({'eth0': SITE_ADDRESS}, gateway=ROUTER):
            self.lines(wait=0)

        with self.assertLogs(common.layer('selftest')._logger, logging.WARNING) as logged:
            self.lines(wait=0)
            self.lines(wait=0)

        network = [record for record in logged.records if record.args and record.args[0] == 'network']
        self.assertEqual(len(network), 1)


class TestDiagnosticFile(common.BoxCase):

    def test_diagnostic_file_holds_no_credential_settings_code_key_wifi_password_or_unlock_proof(self):
        key = common.make_certificate('box-suite-key').key_pem
        with common.box_log():
            self.box_with_server(CREDENTIAL)
        common.store_box_configuration(wifi_password=WIFI_PASSWORD)
        _answer, proof = self.unlock(box.settings_code(CREDENTIAL))
        self.request('/iot_drivers/ping', proof=proof)
        # What a command of core may print to the box log about what it was given.
        logging.getLogger(f'{common.CORE}.tools.helpers').error(
            'box suite: %s %s %s', WIFI_PASSWORD, box.settings_code(CREDENTIAL), key)

        response = self.request(box.DIAGNOSTIC)

        text = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response.headers.get('Content-Disposition', ''))
        secrets = {'credential': CREDENTIAL, 'settings code': box.settings_code(CREDENTIAL), 'unlock proof': proof,
                   'private key': key.splitlines()[1], 'wifi password': WIFI_PASSWORD}
        self.assertEqual([name for name, secret in secrets.items() if secret in text], [])


class TestWifiNetworkInTheDiagnosticFile(common.BoxCase):
    """What the diagnostic file tells support of the Wi-Fi network the box keeps to join again as it starts."""

    def setUp(self):
        super().setUp()
        self.network = wifi_common.network_manager(self)
        self.card = wifi_common.card_copies()[0]

    def join(self, name):
        with wifi_common.settled():
            answer = self.call(WIFI_JOIN, essid=name, password=WIFI_PASSWORD, persistent=True)
        self.assertEqual(answer.get('status'), 'success', answer)

    def kept_wifi(self):
        response = self.request(box.DIAGNOSTIC)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.get_data(as_text=True))['configuration']['kept_wifi'], response

    def test_diagnostic_file_names_the_network_the_box_keeps_and_never_its_password(self):
        names = {
            'plain name': 'Workshop',
            'signs nmcli writes with a backslash': 'Shop:2\\x\\',
            'name in Vietnamese': 'Xưởng in số 3',
            'spaces at either end of the name': ' Shop ',
        }
        for case, name in names.items():
            with self.subTest(case):
                self.network.change(networks={name: WIFI_PASSWORD})
                self.join(name)

                kept_wifi, response = self.kept_wifi()

                self.assertEqual(kept_wifi, {'card_copy': True, 'profile_network': name})
                self.assertNotIn(WIFI_PASSWORD, response.get_data(as_text=True))

    def test_diagnostic_file_names_the_network_kept_whole_whatever_locale_the_settings_of_the_box_name(self):
        name = 'Xưởng in số 3'
        wifi_common.put_on_the_card(self.card, self.network.hold_profile(WIFI_PROFILE, name, WIFI_PASSWORD))
        wifi_common.with_settings_naming_a_locale_the_box_lacks(self)

        kept_wifi, _response = self.kept_wifi()

        self.assertEqual(kept_wifi, {'card_copy': True, 'profile_network': name})

    def test_diagnostic_file_claims_no_network_kept_once_it_is_forgotten(self):
        self.network.change(networks={'Workshop': WIFI_PASSWORD})
        self.join('Workshop')

        self.request(WIFI_FORGET)

        kept_wifi, _response = self.kept_wifi()
        self.assertIs(kept_wifi['card_copy'], False)

    def test_page_data_tells_a_network_is_kept_only_while_one_is(self):
        def card_copy():
            return self.request(box.STATUS).get_json()['kept_wifi']['card_copy']

        self.network.change(networks={'Workshop': WIFI_PASSWORD})
        self.assertIs(card_copy(), False)

        self.join('Workshop')
        self.assertIs(card_copy(), True)

        self.request(WIFI_FORGET)
        self.assertIs(card_copy(), False)

    def test_diagnostic_file_is_whole_when_nmcli_fails_or_is_missing(self):
        wifi_common.put_on_the_card(self.card, self.network.hold_profile(WIFI_PROFILE, 'Workshop', None))
        cases = {
            'nmcli fails': lambda: self.network.change(broken=['nmcli']),
            'nmcli missing': lambda: (self.network.programs / 'nmcli').unlink(missing_ok=True),
        }
        for case, break_nmcli in cases.items():
            with self.subTest(case):
                break_nmcli()

                response = self.request(box.DIAGNOSTIC)

                self.assertEqual(response.status_code, 200)
                content = json.loads(response.get_data(as_text=True))
                self.assertEqual(content['configuration']['kept_wifi'], {'card_copy': True, 'profile_network': None})
                self.assertTrue(content['status']['selftest']['lines'])
                self.assertTrue(content['log'])


class TestClockAtTheStartOfAPairedBox(common.BoxCase):

    def test_paired_box_whose_clock_no_time_server_keeps_takes_its_server_time_whatever_its_certificate_dates(self):
        expired = common.make_certificate(
            'localhost', valid_from=common.utc_now() - 40 * DAY, valid_until=common.utc_now() - DAY)
        server = self.server(certificate=expired, clock=common.utc_now() + DAY)
        common.store_box_configuration(remote_server=server.url, token=CREDENTIAL)
        common.layer('trust').trust_certificate(expired.certificate)

        asked = common.in_new_process(clock_a_paired_box_sets_at_its_start)

        self.assertTrue(asked)
        self.assertAlmostEqual(asked[0], box.timestamp(server.clock), delta=120)

    def test_paired_box_takes_no_time_from_a_server_whose_certificate_is_for_another_name(self):
        other_name = common.make_certificate('other-host.example', names=['other-host.example'])
        server = self.server(certificate=other_name, clock=common.utc_now() + DAY)
        common.store_box_configuration(remote_server=server.url, token=CREDENTIAL)
        common.layer('trust').trust_certificate(other_name.certificate)

        self.assertEqual(common.in_new_process(clock_a_paired_box_sets_at_its_start), [])
