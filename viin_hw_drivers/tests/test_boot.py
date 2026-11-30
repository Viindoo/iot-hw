"""The gate: how the layer takes its place when the box starts, and where the suite itself may run."""
import configparser
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import common
import services_common as box

CORE_BEFORE_THE_LAYER = 'iot_drivers,viin_hw_drivers,web'
# The file of the layer that closes and locks the routes of core, and the seam it declares.
ROUTES_FILE = 'controllers.routes'
ROUTES_SEAM = 13
# The seams on the printer driver of core and the one on its keyboard driver, which wait for the handler files.
PRINTER_SEAMS = (19, 27, 31)
KEYBOARD_SEAM = 26
# The handler file of the software box that loads the printer files of core.
SOFTBOX_PRINTER_FILE = 'iot_handlers.interfaces.SimulatedPrinterInterface'
CORE = 'odoo.addons.iot_drivers.'
PAIRING_CODE_OF_CORE = 'odoo.addons.iot_drivers.connection_manager.'
# The seams the gate applies before it lets the threads of core go.
GATE_SEAMS = {1, 2, 3, 10, 12, 18}
# The file of the layer that holds the threads of core while the layer takes its place.
GATE_FILE = 'seams.startup'
PING = common.PING
# The library every USB device handler of core imports, which the layer imports whole before the threads of core run.
USB_LIBRARY = 'usb.core'


def start_report_with_the_usb_library():
    """Start a box and say whether the USB library is whole once its threads run.

    :return: the start report, with ``failed_handler_files`` (the handler files the box could not load) and
        ``usb_library`` (whether the library is loaded)
    """
    report = common.start_report()
    report['failed_handler_files'] = common.layer('seams.handlers').handler_files()['failed']
    report['usb_library'] = USB_LIBRARY in sys.modules
    return report


def start_report_with_the_order_of_the_controller_files():
    """Start a box and say in which order its controller files were loaded.

    :return: the start report, with ``controller_files`` (their names, first loaded first)
    """
    report = common.start_report()
    prefix = f'{common.LAYER}.controllers.'
    report['controller_files'] = [name.removeprefix(prefix) for name in sys.modules
                                  if name.startswith(prefix) and sys.modules[name]]
    return report


# A real-time limit short enough for a thread to pass it.
REAL_TIME_LIMIT_IN_THE_FILE = '5'


def start_with_a_real_time_limit_in_the_configuration():
    """Start a box whose configuration file holds a real-time limit.

    :return: ``limit`` (the limit core works with) and ``file_unchanged`` (whether the start left the file as it was)
    """
    directory = tempfile.mkdtemp(prefix='box-suite-')
    configuration = common.configuration_file(directory)
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(configuration)
    parser.set('options', 'limit_time_real', REAL_TIME_LIMIT_IN_THE_FILE)
    with configuration.open('w', encoding='utf-8') as file:
        parser.write(file)
    before = configuration.read_bytes()
    common.start(configuration)
    import odoo.http
    import odoo.service.server
    import odoo.tools

    return {'limit': odoo.tools.config['limit_time_real'], 'file_unchanged': configuration.read_bytes() == before}


class TestRealTimeLimit(common.BoxStateCase):

    def test_box_runs_with_no_real_time_limit_whatever_its_configuration_holds_and_leaves_the_file_as_it_is(self):
        started = common.in_new_process(start_with_a_real_time_limit_in_the_configuration)

        self.assertEqual(started['limit'], 0)
        self.assertIs(started['file_unchanged'], True)


class TestDocumentedOrder(common.BoxStateCase):

    def test_no_thread_of_core_runs_before_the_layer_is_in_place(self):
        threads = self.started_box()['threads']

        core_threads = [thread for thread in threads if thread['thread'].startswith(CORE)]
        self.assertTrue(core_threads)
        for thread in core_threads:
            with self.subTest(thread=thread['thread']):
                self.assertLessEqual(GATE_SEAMS, set(thread['seams_applied'] or ()))

    def test_pairing_code_thread_of_core_never_runs(self):
        started = [thread['thread'] for thread in self.started_box()['threads']]

        self.assertTrue([name for name in started if name.startswith(CORE)])
        self.assertEqual([name for name in started if name.startswith(PAIRING_CODE_OF_CORE)], [])

    def test_box_without_a_server_contacts_no_host_but_the_publisher_of_its_software_when_it_starts(self):
        self.assertLessEqual(set(self.started_box()['asked']), {common.SOFTWARE_PUBLISHER})


class TestUsbLibraryImportedBeforeTheThreadsOfCore(common.BoxStateCase):

    def test_box_has_the_usb_library_whole_and_loses_no_handler_file(self):
        started = common.in_new_process(start_report_with_the_usb_library)

        self.assertEqual(started['failed_handler_files'], [])
        self.assertIs(started['usb_library'], True)


class TestStartOfABoxThatHasAServer(common.BoxStateCase):

    def start_with(self, server):
        """Start the box with `server` for its server.

        :return: what `common.start_report` says of the box
        """
        self.keep_web_certificate()
        # Paired the way core pairs and still on the certificate of the image: what makes core ask its vendor for one.
        common.install_web_certificate(common.make_certificate(common.SHIPPED_COMMON_NAME))
        common.store_box_configuration(remote_server=server.url, token='suite-credential', db_uuid='suite-database')
        return common.in_new_process(common.start_report_of_a_box_with_a_server)

    def test_box_contacts_no_host_but_its_server_and_the_publisher_of_its_software_when_it_starts(self):
        server = self.server()

        started = self.start_with(server)

        self.assertTrue(server.requests)
        self.assertIn(server.host, started['asked'])
        self.assertLessEqual(set(started['asked']), {server.host, common.SOFTWARE_PUBLISHER})


class TestUpdateCheckOfCoreWhenTheBoxStarts(common.BoxCase):

    def test_box_that_has_a_server_on_another_series_leaves_its_code_as_it_is(self):
        server = self.server(kind=box.ServerOfASeries, series=common.OTHER_SERIES)
        common.store_box_configuration(remote_server=server.url, token='suite-credential')
        upgrade = common.core('tools.upgrade')

        with common.an_address(), common.core_update_possible() as updated:
            upgrade.check_git_branch()

        self.assertEqual(updated, [])

    def test_check_of_core_moves_the_code_of_a_box_on_another_series_as_the_arrangement_makes_it(self):
        server = self.server(kind=box.ServerOfASeries, series=common.OTHER_SERIES)
        common.store_box_configuration(remote_server=server.url, token='suite-credential')
        upgrade = common.core('tools.upgrade')

        # Control of the test above: the same arrangement, with core's own check called past its guard, does move
        # the code, which shows that the layer, not the arrangement, keeps a box on its series.
        with common.an_address(), common.core_update_possible() as updated:
            upgrade.check_git_branch.__wrapped__()

        self.assertIn('checkout', [step[0] for step in updated])


class TestCoreListedBeforeTheLayer(common.BoxStateCase):
    start_options = {'server_wide_modules': CORE_BEFORE_THE_LAYER, 'probes': [PING]}

    def test_box_still_starts(self):
        self.assertEqual(self.started_box()['answers'], {PING: 200})

    def test_wrong_order_is_flagged(self):
        integrity = self.started_box()['integrity']

        self.assertIs(integrity['load_order_ok'], False)
        self.assertIs(integrity['ok'], False)


class TestRoutesFileNotInPlace(common.BoxStateCase):
    start_options = {'without': [ROUTES_FILE], 'probes': [PING]}

    def test_box_still_starts(self):
        self.assertEqual(self.started_box()['answers'], {PING: 200})

    def test_integrity_state_names_the_file_that_closes_and_locks_the_routes(self):
        integrity = self.started_box()['integrity']

        self.assertIs(integrity['ok'], False)
        self.assertIn(ROUTES_FILE.replace('.', '/') + '.py', [problem['source'] for problem in integrity['problems']])


class TestControllerFilesThatCannotBeListed(common.BoxStateCase):
    start_options = {'without': ['controllers'], 'probes': [PING]}

    def test_integrity_state_says_that_no_route_of_core_is_closed_or_locked(self):
        integrity = self.started_box()['integrity']

        routes = [problem['message'] for problem in integrity['problems']
                  if problem['source'] == ROUTES_FILE.replace('.', '/') + '.py']
        self.assertTrue([message for message in routes if message.startswith('not loaded')], routes)


class TestRoutesThatCoreRenamed(common.BoxStateCase):

    def test_standalone_check_fails_the_seam_of_the_routes_and_no_other(self):
        check = common.seam_check(core_changes={'def ping(self):': 'def ping_again(self):'})

        self.assertEqual(check.exit_code, 1, check.output)
        self.assertEqual([number for number, holds in check.holds.items() if not holds], [ROUTES_SEAM])


class TestStandaloneCheckOnAMachineThatIsNotABox(common.BoxStateCase):

    def test_machine_with_no_pairing_thread_and_no_linux_only_route_passes_the_check(self):
        check = common.seam_check()

        self.assertEqual(check.exit_code, 0, check.output)
        self.assertTrue(check.holds[2])
        self.assertTrue(check.holds[ROUTES_SEAM])

    def test_seams_that_wait_for_the_device_handlers_of_core_are_deferred(self):
        check = common.seam_check()

        self.assertEqual(check.deferred, {19, 26, 27, 31})


class TestIntegrityOfTheLayer(common.BoxStateCase):

    def test_every_seam_is_applied_or_deferred_or_not_needed_and_the_layer_is_ok(self):
        integrity = self.started_box()['integrity']

        self.assertIs(integrity['ok'], True, integrity['problems'])
        self.assertEqual(
            set(common.seam_states(integrity)),
            {*range(1, 16), 18, 19, 23, 24, 25, 26, 27, 28, 29, 30, 31} - {14})

    def assert_seams_follow_the_printer_driver(self, started, driver_registered):
        """The seams on the printer driver of core are applied where the box registered it, and not needed where it
        did not; the one on the keyboard driver is not needed, as no file loads it."""
        self.assertIs(started['printer_driver'], driver_registered)
        states = common.seam_states(started['integrity'])
        printer_state = 'applied' if driver_registered else 'not_needed'

        self.assertEqual(
            {number: states[number] for number in PRINTER_SEAMS}, dict.fromkeys(PRINTER_SEAMS, printer_state))
        self.assertEqual(states[KEYBOARD_SEAM], 'not_needed')
        self.assertEqual(
            {state for number, state in states.items() if number not in (*PRINTER_SEAMS, KEYBOARD_SEAM)}, {'applied'})
        self.assertIs(started['integrity']['ok'], True)

    def test_seams_on_the_printer_driver_are_applied_on_a_box_that_loads_it(self):
        self.assert_seams_follow_the_printer_driver(self.started_box(), True)

    def test_seams_on_the_printer_driver_are_not_needed_on_a_box_that_loads_no_printer_file(self):
        started = common.in_new_process(common.start_report, without=[SOFTBOX_PRINTER_FILE])

        self.assert_seams_follow_the_printer_driver(started, False)


class TestControllerFilesOfTheLayer(common.BoxStateCase):

    def test_file_that_closes_and_locks_the_routes_of_core_is_loaded_after_all_the_others(self):
        files = common.in_new_process(start_report_with_the_order_of_the_controller_files)['controller_files']

        self.assertGreater(len(files), 1)
        self.assertEqual(files[-1], ROUTES_FILE.removeprefix('controllers.'))


class TestGateThatCannotBeLoaded(common.BoxStateCase):
    start_options = {'without': [GATE_FILE], 'probes': [PING]}

    def test_box_still_starts(self):
        self.assertEqual(self.started_box()['answers'], {PING: 200})

    def test_integrity_is_not_ok_on_a_box_whose_gate_did_not_run(self):
        self.assertIs(self.started_box()['integrity']['ok'], False)


class TestSuiteOutsideTheSoftwareBox(unittest.TestCase):

    def setUp(self):
        super().setUp()
        common.require_software_box()
        # A real box has all that the software box has, but the file the software box leaves in its container.
        absent = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='box-suite-')), 'laid-out')
        self.enterContext(mock.patch.object(common, 'SOFTWARE_BOX', absent))

    def test_no_test_of_the_suite_runs(self):
        ran = []

        class TestOfTheSuite(common.BoxCase):

            def test_that_changes_the_machine(self):
                ran.append(self.id())

        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(TestOfTheSuite).run(result)

        self.assertEqual(ran, [])
        self.assertEqual(len(result.errors), 1)
        self.assertFalse(result.wasSuccessful())

    def test_no_box_is_started_in_the_process_of_the_tests(self):
        with self.assertRaises(common.NotTheSoftwareBox):
            common.start()

    def test_no_box_is_started_in_a_process_of_its_own(self):
        with self.assertRaises(common.NotTheSoftwareBox):
            common.in_new_process(common.start_report)

    def test_standalone_check_is_not_run(self):
        with self.assertRaises(common.NotTheSoftwareBox):
            common.seam_check()
