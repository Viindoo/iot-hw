"""What the box tells its server, and what became of it.

Core reports the box and its devices when one of them changes, retries a
report a few times, and builds its live channel client once, with the channel
the server had given when the box started. This file keeps what became of each
report, has a report that is still owed sent again, lets any part of the layer
ask for one, and gives the live channel the channel the server gives later.
"""
import logging
import threading
import time

from . import trust
from .seams import core

_logger = logging.getLogger(__name__)

# What became of a report.
NEVER = 'never'                # the box has sent none since it started
ACCEPTED = 'accepted'          # the server took it, and answered the channel of the box
REFUSED = 'refused'            # the server answered, and did not take it: it does not know this box
UNREACHABLE = 'unreachable'    # no answer the box could read came back

# The live channel, by which the server sends its print and screen commands.
OFF = 'off'                    # the box had no server when it started
WAITING = 'waiting'            # the server has not given a channel yet
CONNECTING = 'connecting'
CONNECTED = 'connected'
RECONNECTING = 'reconnecting'

# Set once the device loop of core runs: core has then made the live channel client it makes at the end of its start,
# or none.
_device_loop = threading.Event()

# A report the server did not take is sent again after RETRY_FIRST seconds, then each time after twice as long,
# RETRY_LONGEST at most: core logs every failed report in full, and a server may stay down for a night.
RETRY_FIRST = 5
RETRY_LONGEST = 60
MAX_ERROR = 200


def _age(stamp):
    """Whole seconds on the monotonic clock since `stamp`.

    :return: the seconds; ``None`` when there is no stamp
    """
    return None if stamp is None else max(0, int(time.monotonic() - stamp))


class _NoAnswer(str):
    """Stands for the channel in a report: core replaces it with the channel the server answers, and with nothing
    when no answer it could read came back."""


class _Ledger:
    """Which reports ended how, and whether the server is still owed one."""

    def __init__(self):
        self._lock = threading.Lock()
        self._begun = 0
        self._asked = 0
        # (number, state, time, monotonic time) of the latest report that ended. The wall clock of the box is wrong
        # after every start until a time server or the server corrects it; the monotonic time is what an age is
        # worked out from.
        self._last = (0, NEVER, None, None)
        # (number, how many reports had been asked for when it began, time, monotonic time) of the latest report
        # the server took.
        self._accepted = (0, 0, None, None)
        self._failed = 0
        self._retry_at = 0.0
        self._delay = RETRY_FIRST

    def begin(self):
        """Start counting a report.

        :return: ``(number, asked)``: the number of the report, and how many reports the layer had asked for by then
        """
        with self._lock:
            self._begun += 1
            return self._begun, self._asked

    def end(self, number, asked, state):
        """Record how the report `number` ended; a report may end twice, the second time for good."""
        with self._lock:
            before = self._last[1]
            if number >= self._last[0]:
                self._last = (number, state, time.time(), time.monotonic())
            if state == ACCEPTED:
                if number > self._accepted[0]:
                    self._accepted = (number, asked, time.time(), time.monotonic())
                self._delay = RETRY_FIRST
            elif number > self._failed:
                self._failed = number
                self._retry_at = time.monotonic() + self._delay
                self._delay = min(self._delay * 2, RETRY_LONGEST)
            after = self._last[1]
        if after != before and after == REFUSED:
            _logger.warning('The server answered the report of this box without taking it: it does not know this box')
        elif after != before and after == ACCEPTED:
            _logger.info('The server took the report of this box')

    def ask(self):
        with self._lock:
            self._asked += 1
            self._retry_at = 0.0

    def _owed(self):
        return self._asked > self._accepted[1] or self._failed > self._accepted[0]

    def due(self):
        with self._lock:
            return self._owed() and time.monotonic() >= self._retry_at

    def outcome(self):
        with self._lock:
            return {
                'state': self._last[1],
                'at': self._last[2],
                'at_age': _age(self._last[3]),
                'accepted_at': self._accepted[2],
                'accepted_age': _age(self._accepted[3]),
                'owed': self._owed(),
            }


class _Channel:

    def __init__(self):
        self.lock = threading.Lock()
        self.client = None
        self.state = OFF
        self.since = None
        self.since_stamp = None
        self.error = ''

    def turn(self, state, error=''):
        with self.lock:
            if self.state != state:
                self.state, self.since, self.since_stamp = state, time.time(), time.monotonic()
            self.error = error


_ledger = _Ledger()
_channel = _Channel()
# Set on the thread of a connection of the live channel while it reports, before it subscribes.
_connecting = threading.local()


def outcome():
    """What became of the reports of the box to its server since the box started.

    A time is in seconds since 1970 on the clock of the box; a time and an age are ``None`` for never.

    :return: ``state`` (``never``, ``accepted``, ``refused`` or ``unreachable``: how the latest report ended),
        ``at`` (when it ended), ``accepted_at`` (when the server last took a report), ``owed`` (whether a report is
        still to be sent), ``at_age`` and ``accepted_age`` (whole seconds since those two moments, on the monotonic
        clock, so a later correction of the clock of the box does not move them)
    :rtype: dict
    """
    return _ledger.outcome()


def request_report():
    """Ask for a report of the box and its devices to the server, whether anything changed or not.

    For a part of the layer that changed what the server shows of the box: the
    kind of a device, a name, a certificate. Returns at once; the report is sent
    by the device loop of core, and again until the server took it.
    """
    _ledger.ask()


def is_due():
    """Whether the device loop has a report to send now, although nothing it watches changed."""
    return _ledger.due()


def report():
    """Report the box and all its devices to the server now, on the calling thread.

    The report carries what the box has at this moment. A failure is logged by core, never raised: a report the
    server did not take stays owed, and the device loop sends it again.

    :return: `outcome()`
    """
    try:
        manager = core('main').manager
        # Core reports what it last compared: this makes it look at the devices, the address and the version now.
        manager._get_changes_to_send()
        manager._send_all_devices()
    except Exception:  # a report that cannot be sent stays owed
        _ledger.ask()
        _logger.exception('The box could not send its report to the server')
    return outcome()


def deliver(send, manager, has_server):
    """Run one report of core and keep what became of it.

    :param send: the report of core, called without arguments
    :param manager: core's device manager, which keeps the channel the server answered
    :param has_server: whether the box has a server to report to
    :raises Exception: what `send` raises
    """
    if not has_server:
        return send()
    number, asked = _ledger.begin()
    known = manager.ws_channel
    manager.ws_channel = answer = _NoAnswer()
    try:
        send()
    finally:
        given = manager.ws_channel
        if given is answer:
            manager.ws_channel = known
            _ledger.end(number, asked, UNREACHABLE)
        else:
            _ledger.end(number, asked, ACCEPTED if given and isinstance(given, str) else REFUSED)
    open_channel()
    return None


def hold(client):
    """Keep the live channel client core made, and say whether it has a channel to subscribe to."""
    with _channel.lock:
        _channel.client = client
    _channel.turn(CONNECTING if client.channel else WAITING)


def client():
    """The live channel client of core, a thread.

    :return: the client; ``None`` on a box that had no server when it started
    """
    return _channel.client


def device_loop_begun():
    """Say that the device loop of core runs: what core makes of the live channel at the end of its start is made."""
    _device_loop.set()


def open_channel():
    """Give the live channel the channel the server gave, and start the client when it does not run.

    Core builds its client once, at the end of its start, with the channel the server has given by then: empty when
    the server did not answer. Until then there is no client to give a channel to, and this makes none: a second one
    would subscribe beside the one core makes next. A client that has not got the channel the server gives now
    subscribes to it at its next connection, and is made to connect again at once.

    :return: whether the channel has a client that runs
    """
    manager = core('main').manager
    channel = manager.ws_channel
    if not channel or not isinstance(channel, str) or getattr(_connecting, 'active', False):
        return False
    kept = _channel.client
    if kept is None and not _device_loop.is_set():
        return False
    try:
        if kept is not None and kept.ident is None:
            kept.channel = channel
            return False
        if kept is None or not kept.is_alive():
            created = core('websocket_client').WebsocketClient(channel)
            if created is None:
                return False
            hold(created)
            created.start()
            return True
        if kept.channel != channel:
            kept.channel = channel
            _channel.turn(CONNECTING)
            # The client connects again by itself, and subscribes to the channel it holds then.
            getattr(kept, 'ws', None) and kept.ws.close()
    except Exception:  # the live channel is retried at the next report
        _logger.exception('The live channel of this box could not be started')
        return False
    return True


def channel():
    """The state of the live channel.

    :return: ``state`` (``off``, ``waiting``, ``connecting``, ``connected`` or ``reconnecting``), ``since`` (when it
        took that state, in seconds since 1970 on the clock of the box), ``since_age`` (whole seconds since then, on
        the monotonic clock) - both ``None`` while off - and ``error`` (what the channel last failed on, empty when
        connected)
    :rtype: dict
    """
    with _channel.lock:
        return {
            'state': _channel.state, 'since': _channel.since, 'since_age': _age(_channel.since_stamp),
            'error': _channel.error,
        }


def report_on_connection(connected):
    """Report the box and all its devices as the live channel client gets a connection.

    Called before the channel subscribes: the server takes a box that subscribes
    for a box that still has every device it had, so it must know better first.
    The client then subscribes to the channel the server gave in that report.

    :param connected: the live channel client that got the connection
    """
    with _channel.lock:
        first = _channel.client is not connected
    if first:
        hold(connected)
    _connecting.active = True
    try:
        report()
    finally:
        _connecting.active = False
    channel = core('main').manager.ws_channel
    if channel and isinstance(channel, str):
        connected.channel = channel


def channel_opened():
    _channel.turn(CONNECTED)


def channel_lost(error):
    """Record that the live channel lost its connection; core's client connects again by itself."""
    text = ' '.join(str(error).split())[:MAX_ERROR]
    with _channel.lock:
        waiting = _channel.state in (OFF, WAITING)
    if not waiting:
        _channel.turn(RECONNECTING, text)


# What the server shows of the box may depend on the certificate the box serves.
trust.on_certificate_change(request_report)
