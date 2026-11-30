"""The commands the server of the box gave it, and what the box tells the server of how each ended.

A box obeys the commands its server sends over the live channel and tells the server how each ended, with its
credential. Whatever else a device reports - a scale that changes its value, a page that asks for an action - is
for the pages that listen to the device, and is told to nobody else.
"""
import collections
import contextlib
import threading

from .seams import core

# How many commands the box remembers: a command is answered within seconds, and the memory is bounded.
MAX_COMMANDS = 256

_known = collections.OrderedDict()
_lock = threading.Lock()
_local = threading.local()


def _key(identifier):
    return None if identifier in (None, '') or isinstance(identifier, (bool, dict, list)) else str(identifier)


def from_server(payload):
    """Remember the command of the server a message of the live channel carries.

    :param payload: the payload of the message: its ``session_id`` and ``action_unique_id`` name the command
    """
    with _lock:
        for name in ('session_id', 'action_unique_id'):
            key = _key(payload.get(name))
            if key is not None:
                _known[key] = True
                _known.move_to_end(key)
        while len(_known) > MAX_COMMANDS:
            _known.popitem(last=False)


def is_from_server(identifier):
    """Whether `identifier` names a command the server gave this box."""
    key = _key(identifier)
    with _lock:
        return key is not None and key in _known


@contextlib.contextmanager
def ending(identifier):
    """Name `identifier` the command that the events sent by the code in the block answer.

    The status of a print job is told some time after the command that printed it, and by then the printer may
    have been given another command: its events are tied to the command of their job.
    """
    before = getattr(_local, 'command', None)
    _local.command = identifier
    try:
        yield
    finally:
        _local.command = before


def answer(params):
    """What the box tells its server of an event, if the event ends a command of the server.

    :param params: the event, as core sends it to the server
    :return: the parameters to send, with the credential of the box and the command they answer; ``None`` when
        the event answers no command of the server, or the box has no credential
    """
    command = getattr(_local, 'command', None)
    if command is None:
        command = params.get('print_id', params.get('session_id'))
    if not is_from_server(command):
        return None
    token = core('tools.helpers').get_token()
    if not token:
        return None
    return {**params, 'print_id': command, 'token': token}
