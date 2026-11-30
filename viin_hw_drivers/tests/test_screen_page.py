"""The page the screen of the box shows when no till uses it, and the customer display the box serves."""
import json
import re
import socket
from unittest import mock

import common
import services_common as box

CREDENTIAL = 'suite-credential-screen'
STATUS_PAGE = '/status'
SCREEN_DATA = '/viin_hw/status?screen_page=1'
CUSTOMER_DISPLAY = '/hw_proxy/customer_facing_display'
ACTION = '/iot_drivers/action'
ACCESS_POINT_ADDRESS = '10.11.12.1'
SITE_ADDRESS = '192.0.2.10'
TEXTS = common.LAYER_MODULE / 'static' / 'src' / 'app' / 'i18n'
SCREEN_APP = common.LAYER_MODULE / 'static' / 'src' / 'app' / 'status.js'
SESSION = 'box-suite-screen-session'
SCREEN = 'box_suite_first_screen'
OTHER_SCREEN = 'box_suite_other_screen'
ORDER = {'orderlines': [{'name': 'Box suite product', 'qty': 2}], 'total': 'EUR 4.00'}


class TestPageOfTheScreen(common.BoxCase):

    def page(self):
        return self.request(STATUS_PAGE)

    def test_screen_that_no_till_uses_shows_a_page_of_the_box_that_answers(self):
        response = self.page()

        self.assertEqual(response.status_code, 200)
        self.assertIn('text/html', response.headers['Content-Type'])

    def test_page_names_no_vendor_of_core_and_loads_nothing_from_outside_the_box(self):
        text = self.page().get_data(as_text=True)

        self.assertFalse(box.names_the_vendor(text))
        self.assertEqual(box.outside_references(text), [])

    def test_page_runs_the_application_of_the_box_and_the_application_is_served(self):
        text = self.page().get_data(as_text=True)

        self.assertIn('/viin_hw_drivers/static/src/app/status.js', text)
        self.assertEqual(self.request('/viin_hw_drivers/static/src/app/status.js').status_code, 200)


class TestDataOfThePage(common.BoxCase):

    def data(self):
        return self.request(SCREEN_DATA).get_json()

    def test_page_tells_the_name_of_the_box(self):
        self.assertEqual(self.data()['advanced']['identity']['hostname'], socket.gethostname())

    def test_box_without_a_server_is_not_paired(self):
        self.assertIs(self.data()['server']['paired'], False)

    def test_box_that_has_a_server_tells_it(self):
        server = self.box_with_server(CREDENTIAL)

        found = self.data()['server']

        self.assertIs(found['paired'], True)
        self.assertEqual(found['address'], server.url)

    def test_box_on_its_own_access_point_gives_the_qr_codes_that_join_it_and_open_its_page(self):
        with box.network({'wlan0': ACCESS_POINT_ADDRESS}):
            data = self.data()

        self.assertEqual(data['network']['kind'], 'access_point')
        self.assertTrue(data['screen']['qr_wifi'].startswith('data:image/png;base64,'))
        self.assertTrue(data['screen']['qr_url'].startswith('data:image/png;base64,'))
        self.assertTrue(data['screen']['access_point_name'].startswith('Viindoo-IoT'))

    def test_box_on_a_network_of_the_site_gives_no_qr_code_that_joins_it(self):
        with box.network({'eth0': SITE_ADDRESS}), \
                mock.patch.object(common.core('tools.helpers'), 'get_ip', lambda: SITE_ADDRESS):
            data = self.data()

        self.assertIsNone(data['screen']['qr_wifi'])
        self.assertTrue(data['screen']['qr_url'].startswith('data:image/png;base64,'))


class TestTextsOfThePage(common.BoxStateCase):

    def keys_used(self):
        used = {key for key in re.findall(r"t\('(screen\.[a-z_.]+)'", SCREEN_APP.read_text()) if not key.endswith('.')}
        for state in ('connected', 'not_paired', 'access_point'):
            used |= {f'screen.group.{state}', f'screen.state.{state}'}
        return used | {'screen.how.not_paired', 'screen.how.access_point'}

    def test_every_text_the_page_shows_has_an_english_and_a_vietnamese_text(self):
        english = json.loads((TEXTS / 'en.json').read_text(encoding='utf-8'))
        vietnamese = json.loads((TEXTS / 'vi.json').read_text(encoding='utf-8'))

        for key in sorted(self.keys_used()):
            with self.subTest(key=key):
                self.assertTrue(english.get(key), key)
                self.assertTrue(vietnamese.get(key), key)
                self.assertNotEqual(english[key], vietnamese[key])

    def test_no_text_of_the_page_names_the_vendor_of_core(self):
        for name in ('en', 'vi'):
            text = (TEXTS / f'{name}.json').read_text(encoding='utf-8')
            with self.subTest(language=name):
                self.assertFalse(box.names_the_vendor(text))


class DisplaysCase(common.BoxCase):
    """Two screens of the box, the first of them the one core serves as the screen of the customer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        common.load_core_handlers()

    def setUp(self):
        super().setUp()
        main = common.core('main')
        self.enterContext(common.without_running('wlr-randr', 'sed', 'pkill', 'xdotool'))
        self.enterContext(common.without_starting('chromium'))
        others = {identifier: device for identifier, device in main.iot_devices.items()
                  if device.device_type == 'display'}
        for identifier in others:
            del main.iot_devices[identifier]
        self.addCleanup(main.iot_devices.update, others)
        driver = next(driver for driver in main.drivers if driver.connection_type == 'display')
        for identifier in (SCREEN, OTHER_SCREEN):
            main.iot_devices[identifier] = driver(
                identifier, {'identifier': identifier, 'name': identifier, 'x_screen': '0'})
            self.addCleanup(main.iot_devices.pop, identifier, None)

    def show(self, screen, order):
        return self.call(ACTION, session_id=SESSION, device_identifier=screen, data={'action': 'set', 'data': order})


class TestCustomerDisplay(DisplaysCase):

    def test_page_of_another_web_site_gives_the_order_without_the_unlock_proof_on_a_box_without_a_server(self):
        sent = {'Origin': common.ANOTHER_WEB_SITE}
        answer = self.request(
            ACTION, {'session_id': SESSION, 'device_identifier': SCREEN, 'data': {'action': 'set', 'data': ORDER}},
            sent=sent).get_json()['result']

        self.assertIsNot(answer, False)
        self.assertEqual(self.call(CUSTOMER_DISPLAY), ORDER)


class TestBoxWithoutAScreen(common.BoxCase):

    def test_customer_display_of_a_box_without_a_screen_is_not_available(self):
        common.load_core_handlers()
        main = common.core('main')
        others = {identifier: device for identifier, device in main.iot_devices.items()
                  if device.device_type == 'display'}
        for identifier in others:
            del main.iot_devices[identifier]
        self.addCleanup(main.iot_devices.update, others)

        response = self.request(CUSTOMER_DISPLAY, {})

        self.assertIn('ServiceUnavailable', response.get_json()['error']['data']['name'])
