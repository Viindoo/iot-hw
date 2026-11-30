"""What became of the reports of the box to its server, the reports a part of the layer asks for, and the live
channel the server gives."""
import json
import threading
import time
import types

import common
import services_common as box

CREDENTIAL = 'suite-credential-reports-5K2M'
CHANNEL = 'box-suite-channel'
SETUP = '/iot/setup'
# What core keeps trying for a server that does not answer: five attempts of five seconds, half a second apart.
CORE_ATTEMPTS_BOUND = 40


def address_the_box_has():
    """Give the box an address, as a box on a network has: core reports to its server from such a box only."""
    helpers = common.core('tools.helpers')
    helpers.get_ip = lambda: '192.0.2.10'


def follow_the_reports_of_a_box():
    """Start a box and have it report to servers that take, refuse, are down or never answer.

    :return: a dict with the `outcome` the box kept after each report (keys 'taken', 'refused', 'down',
        'silent'), 'sent_unasked' (reports sent while nothing changed and nobody asked), 'sent_when_asked'
        (reports sent once a part of the layer asked for one) and 'waited_for_silent' (seconds the report
        to the silent server held its caller)
    """
    common.start()
    address_the_box_has()
    reporting = common.layer('reporting')
    manager = common.core('main').manager
    taking = common.FakeServer(channel=CHANNEL)
    happened = {}

    def report_to(server_url):
        common.store_box_configuration(remote_server=server_url, token=CREDENTIAL)
        manager._send_all_devices()
        return reporting.outcome()

    happened['refused'] = report_to(common.FakeServer().url)
    happened['down'] = report_to(f'http://127.0.0.1:{common.closed_port()}')
    happened['taken'] = report_to(taking.url)

    def reports():
        return len([request for request in taking.requests if request['path'] == SETUP])

    # Long enough for core's device loop to pass twice over whatever is still changing.
    time.sleep(7)
    settled = reports()
    time.sleep(7)
    happened['sent_unasked'] = reports() - settled
    before = reports()
    reporting.request_report()
    try:
        common.wait_until(lambda: reports() > before, 'the report a part of the layer asked for', 15)
    except AssertionError:
        pass
    happened['sent_when_asked'] = reports() - before

    silent = box.SilentServer()
    started = time.monotonic()
    happened['silent'] = report_to(silent.url)
    happened['waited_for_silent'] = time.monotonic() - started
    return happened


class TestReportOutcome(common.BoxStateCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.happened = common.in_new_process(follow_the_reports_of_a_box)

    def test_report_the_server_takes_is_known_as_accepted_and_nothing_is_owed(self):
        outcome = self.happened['taken']

        self.assertEqual(outcome['state'], 'accepted')
        self.assertIs(outcome['owed'], False)
        self.assertIsNotNone(outcome['accepted_at'])

    def test_report_a_server_answers_without_taking_it_is_known_as_refused_and_stays_owed(self):
        outcome = self.happened['refused']

        self.assertEqual(outcome['state'], 'refused')
        self.assertIs(outcome['owed'], True)

    def test_report_to_a_server_that_is_down_is_known_as_unreachable_and_stays_owed(self):
        outcome = self.happened['down']

        self.assertEqual(outcome['state'], 'unreachable')
        self.assertIs(outcome['owed'], True)

    def test_report_asked_for_by_a_part_of_the_layer_is_sent_though_nothing_changed(self):
        self.assertEqual(self.happened['sent_unasked'], 0)
        self.assertGreaterEqual(self.happened['sent_when_asked'], 1)

    def test_server_that_never_answers_holds_the_report_no_longer_than_core_keeps_trying(self):
        self.assertLess(self.happened['waited_for_silent'], CORE_ATTEMPTS_BOUND)
        self.assertEqual(self.happened['silent']['state'], 'unreachable')
        self.assertIs(self.happened['silent']['owed'], True)


class FakeClient(threading.Thread):
    """Stands for the live channel client of core: a thread that holds a channel and a socket it can close."""

    def __init__(self, channel, stays=False, server_url=None):
        super().__init__(daemon=True)
        self.channel = channel
        self.closed = []
        self.ws = types.SimpleNamespace(close=lambda: self.closed.append(True))
        self._stays = threading.Event()
        if not stays:
            self._stays.set()

    def run(self):
        self._stays.wait(60)

    def let_go(self):
        self._stays.set()


def follow_the_live_channel():
    """Start a box and drive its live channel: the state before a client, a client that died before the server gave
    a channel, a client that holds another channel, and a connection that reports before it subscribes.

    :return: a dict of what happened, each part under its own key
    """
    common.start()
    address_the_box_has()
    reporting = common.layer('reporting')
    websocket = common.core('websocket_client')
    manager = common.core('main').manager
    server = common.FakeServer(channel=CHANNEL)
    common.store_box_configuration(remote_server=server.url, token=CREDENTIAL)
    happened = {'at_first': reporting.channel()['state']}

    created = []

    def factory(channel, server_url=None):
        created.append(FakeClient(channel, stays=True))
        return created[-1]

    real = websocket.WebsocketClient
    websocket.WebsocketClient = factory
    try:
        dead = FakeClient('')
        dead.start()
        dead.join()
        reporting.hold(dead)
        happened['held_without_a_channel'] = reporting.channel()['state']
        manager.ws_channel = ''
        manager._send_all_devices()
        happened['new_client'] = {
            'created': len(created), 'channel': created[0].channel if created else None,
            'started': bool(created and created[0].ident is not None),
            'kept': reporting.client() is (created[0] if created else None),
            'state': reporting.channel()['state'],
        }

        held = created[0] if created else reporting.client()
        server.channel = 'box-suite-other-channel'
        manager._send_all_devices()
        happened['other_channel'] = {
            'created': len(created), 'channel': held.channel, 'closed': len(held.closed),
            'state': reporting.channel()['state'],
        }

        manager._send_all_devices()
        happened['same_channel'] = {'created': len(created), 'closed': len(held.closed)}
        held.let_go()
    finally:
        websocket.WebsocketClient = real

    server.channel = CHANNEL
    client_class = real.__wrapped__
    client = client_class.__new__(client_class)
    client.channel, client.last_message_id, client.connect_timestamp = '', 0, 0
    setups_when_subscribing, subscribed = [], []

    def send(message):
        setups_when_subscribing.append(len([r for r in server.requests if r['path'] == SETUP]))
        subscribed.append(json.loads(message))

    before = len([request for request in server.requests if request['path'] == SETUP])
    client_class.on_open(client, types.SimpleNamespace(send=send))
    happened['connection'] = {
        'setups_before': before, 'setups_when_subscribing': setups_when_subscribing,
        'subscribed': subscribed, 'state': reporting.channel()['state'],
    }
    reporting.channel_lost('x' * 500)
    lost = reporting.channel()
    happened['lost'] = {'state': lost['state'], 'error_length': len(lost['error'])}
    return happened


class TestLiveChannel(common.BoxStateCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.happened = common.in_new_process(follow_the_live_channel)

    def test_box_that_holds_no_live_channel_client_says_it_is_off(self):
        self.assertEqual(self.happened['at_first'], 'off')

    def test_client_that_holds_no_channel_is_waiting_for_the_server_to_give_one(self):
        self.assertEqual(self.happened['held_without_a_channel'], 'waiting')

    def test_channel_the_server_gives_after_the_first_client_died_starts_a_new_client_on_it(self):
        found = self.happened['new_client']

        self.assertEqual(found, {'created': 1, 'channel': CHANNEL, 'started': True, 'kept': True,
                                 'state': 'connecting'})

    def test_client_that_runs_with_another_channel_is_given_the_new_one_and_made_to_connect_again(self):
        found = self.happened['other_channel']

        self.assertEqual(found, {'created': 1, 'channel': 'box-suite-other-channel', 'closed': 1,
                                 'state': 'connecting'})

    def test_client_whose_channel_the_server_confirms_is_left_alone(self):
        self.assertEqual(self.happened['same_channel'], {'created': 1, 'closed': 1})

    def test_connection_reports_to_the_server_before_it_subscribes_to_the_channel_the_report_gave(self):
        found = self.happened['connection']

        self.assertEqual(found['setups_when_subscribing'], [found['setups_before'] + 1])
        [message] = found['subscribed']
        self.assertEqual(message['event_name'], 'subscribe')
        self.assertEqual(message['data']['channels'], [CHANNEL])
        self.assertEqual(found['state'], 'connected')

    def test_channel_that_loses_its_connection_says_it_reconnects_and_keeps_a_short_reason(self):
        self.assertEqual(self.happened['lost']['state'], 'reconnecting')
        self.assertLessEqual(self.happened['lost']['error_length'], 200)
