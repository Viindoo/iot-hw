"""The configuration file of the box, read and changed without core: what the reset a person asks for with the card
in hand uses before core is loaded."""
import configparser
import sys
import tempfile
from pathlib import Path
from unittest import mock

import common

SERVER = 'https://server.example.com'
CREDENTIAL = 'suite-credential'


class TestConfigurationWithoutCore(common.BoxStateCase):

    def setUp(self):
        super().setUp()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='box-suite-')))
        # The file lies beside the directory the box service starts from, which is where core looks for it.
        (directory / 'odoo').mkdir()
        self.configuration = directory / 'odoo.conf'
        self.configuration.write_text(
            '[options]\nlimit_time_real = 5\n[iot.box]\n'
            f'remote_server = {SERVER}\ntoken = {CREDENTIAL}\nwifi_ssid = Shop\nviin_kept = 100%\n')
        self.enterContext(mock.patch.object(sys, 'path', [str(directory / 'odoo'), *sys.path]))
        self.box = common._layer_file('configuration')

    def parsed(self):
        parser = configparser.RawConfigParser()
        parser.read(self.configuration)
        return parser

    def test_value_is_read_as_the_file_holds_it_a_percent_sign_included(self):
        self.assertEqual(self.box.get_conf('viin_kept'), '100%')
        self.assertIsNone(self.box.get_conf('absent'))

    def test_key_set_to_an_empty_value_is_removed_and_the_other_keys_stay(self):
        self.box.update_conf({'wifi_ssid': '', 'new_key': 'value'})

        parser = self.parsed()
        self.assertFalse(parser.has_option('iot.box', 'wifi_ssid'))
        self.assertEqual(parser.get('iot.box', 'new_key'), 'value')
        self.assertEqual(parser.get('iot.box', 'token'), CREDENTIAL)
        self.assertEqual(parser.get('options', 'limit_time_real'), '5')

    def test_forgetting_the_server_clears_what_core_keeps_of_it_and_nothing_else(self):
        self.box.disconnect_from_server()

        parser = self.parsed()
        self.assertEqual({key for key in ('remote_server', 'token') if parser.has_option('iot.box', key)}, set())
        self.assertEqual(parser.get('iot.box', 'wifi_ssid'), 'Shop')

    def test_files_are_placed_beside_the_configuration_as_core_places_them(self):
        kept = self.configuration.parent / 'viin-kept.pem'
        kept.write_text('x')

        self.box.unlink_file('viin-kept.pem')
        self.box.unlink_file('viin-absent.pem')

        self.assertFalse(kept.exists())
        self.assertEqual(self.box.path_file('viin-kept.pem'), kept)

    def test_reset_the_layer_honours_forgets_the_server_with_no_help_of_core(self):
        pairing = common._layer_file('pairing')
        marker = self.configuration.parent / 'viindoo-reset'
        marker.write_text('')

        with common.without_running('sudo'):
            try:
                pairing.reset(self.box, marker)
            except OSError:
                # The marker is on a file system the box user may not change through sudo here.
                marker.unlink()

        self.assertFalse(self.parsed().has_option('iot.box', 'remote_server'))
        self.assertFalse(self.parsed().has_option('iot.box', 'token'))
