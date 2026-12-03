"""Seams of reporting: what the box tells its server reaches it, the live channel comes back by itself, and the box
takes from the live channel the commands of its server only."""
import inspect
import json
import logging
import threading

from .. import commands, reporting
from . import CORE, FunctionSeam, PartsSeam, SeamError, core, register

_logger = logging.getLogger(__name__)

MANAGER = f'{CORE}.main'
LIVE_CHANNEL = f'{CORE}.websocket_client'
# The one kind of message of the server that a box obeys: a command for one of its devices.
DEVICE_COMMAND = 'iot_action'


def _names(function):
    return set(inspect.unwrap(function).__code__.co_names)


class _ManagerSeam(FunctionSeam):
    """A method of core's device manager, which its loop must still reach by the names in `loop`."""

    module = MANAGER
    loop = ()

    def check(self):
        super().check()
        manager = self._resolve()[0]
        try:
            missing = set(self.loop) - _names(manager.run)
        except AttributeError:
            raise SeamError('Manager.run does not exist') from None
        if missing:
            raise SeamError('Manager.run does not use %s' % ', '.join(sorted(missing)))


@register
class ReportOutcome(_ManagerSeam):
    number = 5
    name = 'Manager._send_all_devices'
    parameters = ('self', 'server_url')
    loop = ('_send_all_devices', 'ws_channel', 'WebsocketClient')
    feature = ('the box knows whether its server took its last report, and gets its live channel although the '
               'server was not there when it started')

    def check(self):
        super().check()
        if 'ws_channel' not in _names(self._resolve()[2]):
            raise SeamError('does not keep the channel the server answers in ws_channel')

    def replacement(self, original):
        def _send_all_devices(manager, server_url=None):
            return reporting.deliver(
                lambda: original(manager), manager, bool(core('tools.helpers').get_odoo_server_url()))

        return _send_all_devices


@register
class ReportOwed(_ManagerSeam):
    number = 6
    name = 'Manager._get_changes_to_send'
    parameters = ('self',)
    loop = ('_get_changes_to_send', '_send_all_devices')
    feature = ('a report the server did not take, and one a part of the layer asks for, are sent without waiting '
               'for a device to change')

    def replacement(self, original):
        def _get_changes_to_send(manager):
            if threading.current_thread() is manager:
                reporting.device_loop_begun()
            changed = original(manager)
            return changed or (bool(core('tools.helpers').get_odoo_server_url()) and reporting.is_due())

        return _get_changes_to_send


def _hold_the_client(original):
    def init(client, channel, server_url=None):
        original(client, channel, server_url)
        reporting.hold(client)

    return init


def _report_then_subscribe(original):
    def on_open(client, ws):
        reporting.report_on_connection(client)
        original(client, ws)
        reporting.channel_opened()

    return on_open


def _device_commands_only(original):
    def on_message(client, ws, messages):
        try:
            found = json.loads(messages)
        except ValueError:
            return original(client, ws, messages)
        identifier = core('tools.helpers').get_identifier()
        kept = []
        for message in found:
            kind = message['message']['type']
            payload = message['message']['payload']
            if kind == DEVICE_COMMAND:
                if identifier in payload.get('iot_identifiers', []):
                    commands.from_server(payload)
                kept.append(message)
                continue
            # Core keeps the last message it was handed, for the next connection.
            client.last_message_id = message['id']
            _logger.info(
                'The box ignores a message of the type %s from its server: it takes device commands only', kind)
        return original(client, ws, json.dumps(kept)) if kept else None

    return on_message


def _note_closed(original):
    def on_close(client, ws, close_status_code, close_msg):
        reporting.channel_lost(f'closed ({close_status_code})')
        return original(client, ws, close_status_code, close_msg)

    return on_close


def _note_error(original):
    def on_error(ws, error):
        reporting.channel_lost(error)
        return original(ws, error)

    return on_error


def _client_class():
    """The class of core's live channel client: core wraps it in a function that needs a server."""
    module = core('websocket_client')
    client = getattr(module, 'WebsocketClient', None)
    return inspect.unwrap(client) if client is not None else None


class _Callback(FunctionSeam):
    """One of the functions core's live channel client hands to the library that runs its connection."""

    module = LIVE_CHANNEL

    def __init__(self, name, parameters, wrap, run_uses=None):
        super().__init__()
        self.name = name
        self.parameters = parameters
        self._wrap = wrap
        self._run_uses = run_uses

    def _resolve(self):
        client = _client_class()
        *path, attribute = self.name.split('.')
        if path:
            if not inspect.isclass(client):
                raise SeamError(f'{LIVE_CHANNEL}.WebsocketClient is not a class')
            if not hasattr(client, attribute):
                raise SeamError(f'{LIVE_CHANNEL}.{self.name} does not exist')
            return client, attribute, getattr(client, attribute)
        return super()._resolve()

    def check(self):
        super().check()
        if self._run_uses is None:
            return
        client = _client_class()
        run = getattr(client, 'run', None)
        if run is None:
            raise SeamError('WebsocketClient.run does not exist')
        if self._run_uses not in _names(run):
            raise SeamError(f'WebsocketClient.run does not hand {self._run_uses} to its connection')

    def replacement(self, original):
        return self._wrap(original)


@register
class LiveChannel(PartsSeam):
    number = 8
    target = (f'{LIVE_CHANNEL}: WebsocketClient.__init__, on_open, on_message, on_close, on_error')
    feature = ('each time the live channel connects, the server gets the devices the box has before the box '
               'subscribes; the box knows whether its live channel is connected; of the messages of its server the '
               'box takes the commands for its devices only')

    def __init__(self):
        self._callbacks = {callback.name: callback for callback in (
            _Callback('WebsocketClient.__init__', ('self', 'channel', 'server_url'), _hold_the_client),
            _Callback('WebsocketClient.on_open', ('self', 'ws'), _report_then_subscribe, 'on_open'),
            _Callback('WebsocketClient.on_message', ('self', 'ws', 'messages'), _device_commands_only, 'on_message'),
            _Callback('WebsocketClient.on_close', ('self', 'ws', 'close_status_code', 'close_msg'), _note_closed,
                      'on_close'),
            _Callback('on_error', ('ws', 'error'), _note_error),
        )}

    @property
    def parts(self):
        return tuple(self._callbacks)

    def check_part(self, part):
        self._callbacks[part].check()

    def apply_part(self, part):
        self._callbacks[part].apply()
