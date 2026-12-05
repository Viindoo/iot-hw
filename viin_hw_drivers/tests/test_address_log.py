"""An outage of the local address of the box makes one line in its log, not one for each look."""
import errno
import logging
import socket
import threading
import time
from unittest import mock

import common
import services_common as box

SUMMARY = 'Still no local address'
ACCESS_POINT_ADDRESS = '10.11.12.1'
BACK = 'The box has a local address again'
OTHER_WARNING = 'The gateway answered nonsense'


class TestAddressOutage(common.BoxCase):

    def setUp(self):
        super().setUp()
        self.address = common.layer('address_log')
        self.helpers = common.core('tools.helpers')
        self.reached = False
        self.reached_as = '192.0.2.40'
        self.breaks = 0
        # An outage of its own for the test, and a watcher that looks often.
        self.enterContext(mock.patch.object(self.address, '_outage', self.address._Outage()))
        self.enterContext(mock.patch.object(self.address, 'LOOK_EVERY', 0.05))
        self.records = []

        class Collect(logging.Handler):
            def emit(handler, record):
                self.records.append(record)

        for name in (self.helpers.__name__, self.address.__name__):
            logger = logging.getLogger(name)
            handler = Collect(level=logging.DEBUG)
            self.addCleanup(logger.removeHandler, handler)
            self.addCleanup(logger.setLevel, logger.level)
            logger.addHandler(handler)
            logger.setLevel(logging.DEBUG)
        # Only the module of core's helpers sees a network that is not there; the rest of the process keeps its own.
        case = self

        class Network:
            def __getattr__(self, name):
                return getattr(socket, name)

            def socket(self, *arguments):
                return case.socket(*arguments)

        self.enterContext(mock.patch.object(self.helpers, 'socket', Network()))
        self.addCleanup(self.end_the_watchers)

    def end_the_watchers(self):
        """A watcher of a test ends before the test does: it looks for an address no more, once there is one."""
        self.reached = True
        for thread in threading.enumerate():
            if thread.name == 'ViinAddressWatch':
                thread.join(5)

    def socket(self, *arguments):
        """A socket that cannot reach any network until `reached`."""
        connection = mock.MagicMock()
        if self.breaks:
            self.breaks -= 1
            connection.connect.side_effect = RuntimeError('a failure that is no OSError')
        elif self.reached:
            connection.getsockname.return_value = (self.reached_as, 0)
        else:
            connection.connect.side_effect = OSError(errno.ENETUNREACH, 'Network is unreachable')
        return connection

    def messages(self, *needles):
        return [record.getMessage() for record in self.records
                if all(needle in record.getMessage() for needle in needles)]

    def wait_for(self, text):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not self.messages(text):
            time.sleep(0.02)
        return self.messages(text)

    def test_a_thousand_failed_looks_of_one_outage_make_one_warning(self):
        for _look in range(1000):
            self.assertIsNone(self.helpers.get_ip())

        self.assertEqual(len(self.messages('Could not get local IP address')), 1)

    def test_the_first_failure_keeps_its_error_for_the_person_who_reads_the_log(self):
        self.helpers.get_ip()

        self.assertIn('Network is unreachable', self.messages('Could not get local IP address')[0])

    def test_a_summary_comes_when_the_time_of_a_report_is_up_and_counts_the_looks_it_dropped(self):
        self.helpers.get_ip()
        self.enterContext(mock.patch.object(self.address, 'SUMMARY_EVERY', 0.1))
        for _look in range(20):
            self.helpers.get_ip()
        time.sleep(0.15)

        self.helpers.get_ip()

        summary = self.messages(SUMMARY)
        self.assertEqual(len(summary), 1, self.messages('local'))
        self.assertIn('Network is unreachable', summary[0])

    def test_another_warning_of_the_same_logger_always_gets_through(self):
        self.helpers.get_ip()
        for _look in range(50):
            logging.getLogger(self.helpers.__name__).warning(OTHER_WARNING)

        self.assertEqual(len(self.messages(OTHER_WARNING)), 50)

    def test_the_return_of_the_address_is_said_once_and_the_next_outage_warns_again(self):
        self.helpers.get_ip()
        self.helpers.get_ip()

        self.reached = True
        self.assertTrue(self.wait_for(BACK))
        time.sleep(0.3)
        self.assertEqual(len(self.messages(BACK)), 1)
        self.assertEqual([record.levelno for record in self.records if BACK in record.getMessage()], [logging.INFO])
        self.assertEqual(self.helpers.get_ip(), '192.0.2.40')

        self.reached = False
        self.helpers.get_ip()
        self.assertEqual(len(self.messages('Could not get local IP address')), 2)

    def test_a_look_of_the_watcher_that_raises_does_not_end_it(self):
        self.helpers.get_ip()

        self.breaks = 2
        self.reached = True

        self.assertTrue(self.wait_for(BACK))

    def test_a_watcher_that_cannot_start_leaves_the_failure_logged_and_the_next_one_begins_the_outage_again(self):
        with mock.patch.object(self.address.threading.Thread, 'start', side_effect=RuntimeError('no thread')):
            self.assertIsNone(self.helpers.get_ip())
        self.assertEqual(len(self.messages('Could not get local IP address')), 1)

        self.helpers.get_ip()

        self.assertEqual(len(self.messages('Could not get local IP address')), 2)

    def test_the_access_point_of_the_box_is_a_state_of_its_set_up_and_makes_no_summary(self):
        self.helpers.get_ip()
        self.enterContext(mock.patch.object(self.address, 'SUMMARY_EVERY', 0.05))
        with box.network({'wlan0': ACCESS_POINT_ADDRESS}):
            for _look in range(5):
                time.sleep(0.07)
                self.helpers.get_ip()

        self.assertEqual(self.messages(SUMMARY), [])
        self.assertEqual(len(self.messages('Could not get local IP address')), 1)

    def test_the_address_of_the_access_point_ends_the_outage_without_saying_the_address_is_back(self):
        self.helpers.get_ip()

        self.reached = True
        self.reached_as = ACCESS_POINT_ADDRESS
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.address._outage.began is not None:
            time.sleep(0.02)

        self.assertIsNone(self.address._outage.began)
        self.assertEqual(self.messages(BACK), [])

    def test_a_box_that_never_lost_its_address_logs_nothing_about_it(self):
        self.reached = True
        for _look in range(10):
            self.helpers.get_ip()
        time.sleep(0.2)

        self.assertEqual(self.messages('local'), [])


class TestCoreChangedTheMessage(common.BoxStateCase):
    """A core that logs the failure in other words is caught at the start, as a moved seam is."""
    start_options = {
        'core_changes': {'Could not get local IP address: %s': 'Could not read the local address: %s'},
        'probes': ['/iot_drivers/ping'],
    }

    def test_integrity_state_names_the_log_filter_and_the_box_still_starts(self):
        report = self.started_box()

        self.assertIs(report['integrity']['ok'], False)
        self.assertIn('address log', [problem['source'] for problem in report['integrity']['problems']])
        self.assertEqual(report['answers'], {'/iot_drivers/ping': 200})
