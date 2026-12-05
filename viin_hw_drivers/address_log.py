"""One line for an outage of the local address, not one for each look.

While the box has no network, core's `get_ip` warns "Could not get local IP address" at each call, and its loops call
it every few seconds (the box service itself, then the layer that replaces the Wi-Fi loop of core, then each page that
reads the status). The log sender of core keeps the first 1000 records of an outage in memory and drops the later
ones, so that one warning fills it, the lines that say why the box is offline are lost, and the server receives the
whole queue in a burst when the box is back.

A filter on the logger of core's helpers lets the first failure of an outage through, then a summary every
SUMMARY_EVERY seconds, and drops the repeats; a watcher looks for the address every LOOK_EVERY seconds from that first
failure and logs once that it is back. No other record of that logger is touched, and core is not changed. While the
box is on its own access point, which is a state of the set-up and no fault, the summaries are not logged.

The filter keys on the text core logs the failure with: `begin` refuses to put it where core no longer holds that text,
and the box then says so in its integrity state.
"""
import logging
import threading
import time
from pathlib import Path

import netifaces

from . import wifi
from .seams import core

_logger = logging.getLogger(__name__)

# The format core logs the failure with: a record is the one when its message, before the arguments, is this.
MESSAGE = 'Could not get local IP address: %s'
SUMMARY_EVERY = 600
LOOK_EVERY = 5
ACCESS_POINT_ADDRESS = wifi.ACCESS_POINT[0].partition('/')[0]


class _Outage:
    """What is known of the outage going on: when it began and how many looks failed in it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.began = None
        self.reported_at = None
        self.looks = 0
        self.looks_reported = 0


_outage = _Outage()


def _on_access_point():
    """Whether the only address of the box is the one of its own access point."""
    addresses = set()
    for name in netifaces.interfaces():
        for entry in netifaces.ifaddresses(name).get(netifaces.AF_INET, ()):
            address = entry.get('addr')
            if address and not address.startswith('127.'):
                addresses.add(address)
    return addresses == {ACCESS_POINT_ADDRESS}


class _OneWarning(logging.Filter):
    """Lets the first failure and a summary through, drops the other failures of the same outage.

    It runs inside core's own handler of the failure: whatever goes wrong in it lets the record through.
    """

    def filter(self, record):
        try:
            return self._limit(record)
        except Exception:  # a filter that raised would end the loop of core that logged
            return True

    def _limit(self, record):
        if record.msg != MESSAGE:
            return True
        now = time.monotonic()
        with _outage.lock:
            _outage.looks += 1
            if _outage.began is None:
                _outage.began = _outage.reported_at = now
                _outage.looks_reported = _outage.looks
                self._watch(_outage)
                return True
            if now - _outage.reported_at < SUMMARY_EVERY:
                return False
            _outage.reported_at = now
            if _on_access_point():
                return False
            record.msg = ('Still no local address, for %d minutes now (%d failed looks since the last report); '
                          'last error: %s')
            record.args = ((now - _outage.began) // 60, _outage.looks - _outage.looks_reported, *record.args)
            _outage.looks_reported = _outage.looks
            return True

    @staticmethod
    def _watch(outage):
        try:
            threading.Thread(target=_watch, args=(outage,), name='ViinAddressWatch', daemon=True).start()
        except Exception:  # no thread: the outage is not followed, and the next failure begins it again
            outage.began = None
            _logger.exception('The box could not start to watch for its local address')


def _watch(outage):
    """Look for the address until there is one, then say so once and end the outage."""
    helpers = core('tools.helpers')
    address = None
    while not address:
        time.sleep(LOOK_EVERY)
        try:
            address = helpers.get_ip()
        except Exception:  # a look that fails is one more look
            address = None
    with outage.lock:
        if outage is not _outage:
            return
        minutes = (time.monotonic() - outage.began) // 60
        outage.began = None
        outage.looks = outage.looks_reported = 0
    if address != ACCESS_POINT_ADDRESS:
        _logger.info('The box has a local address again after %d minutes without one', minutes)


def begin():
    """Put the filter on the logger of core's helpers; doing it again changes nothing.

    :raises RuntimeError: when core no longer logs the failure with the text the filter keys on
    """
    helpers = core('tools.helpers')
    if MESSAGE not in Path(helpers.__file__).read_text(encoding='utf-8'):
        raise RuntimeError(f'core no longer logs {MESSAGE!r}: one line a look is logged for an outage')
    logger = logging.getLogger(helpers.__name__)
    if not any(isinstance(known, _OneWarning) for known in logger.filters):
        logger.addFilter(_OneWarning())
