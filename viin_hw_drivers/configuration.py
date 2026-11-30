"""The configuration file of the box, read and changed without loading core.

Core reads its configuration when it is imported, and importing core starts its threads. What must happen
before that - the reset a person asks for with the card in hand - uses this file instead of core's helpers.
It offers the helpers that reset needs, under the names core gives them.
"""
import configparser
import sys
from pathlib import Path

SECTION = 'iot.box'
# What core keeps of the server a box is connected to.
SERVER_KEYS = (
    'remote_server', 'token', 'db_uuid', 'db_name', 'enterprise_code', 'screen_orientation', 'browser_url',
    'iot_handlers_etag', 'last_websocket_message_id',
)


def path_file(*parts):
    """A path beside the directory the box service starts from, where core places its own files."""
    return Path(sys.path[0]).parent.joinpath(*parts)


def _file():
    return path_file('odoo.conf')


def get_conf(key=None, section=SECTION):
    """The value of `key`, or the whole configuration when no key is given; ``None`` for a key not set."""
    conf = configparser.RawConfigParser()
    conf.read(_file())
    return conf.get(section, key, fallback=None) if key else conf


def update_conf(values, section=SECTION):
    """Set each key of `values`, or remove it when its value is empty."""
    conf = get_conf()
    if not conf.has_section(section):
        conf.add_section(section)
    for key, value in values.items():
        if value:
            conf.set(section, key, value)
        else:
            conf.remove_option(section, key)
    with open(_file(), 'w', encoding='utf-8') as file:
        conf.write(file)


def unlink_file(*names):
    """Remove files, each named as `path_file` places it; a file that is not there is left alone."""
    for name in names:
        path = path_file(name)
        if path.exists():
            path.unlink()


def disconnect_from_server():
    """Forget the server of the box; the box service is not restarted."""
    update_conf(dict.fromkeys(SERVER_KEYS, ''))
