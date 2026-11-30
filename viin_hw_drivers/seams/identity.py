"""Seams of identity: what the box says of itself to its server.

Its address and the software release it runs. Core's device manager computes both
when core is imported, before any seam applies, so each seam also corrects the
value the manager already holds: the first report of every start carries what
the box says of itself, not core's.
"""
import functools
import inspect
import ipaddress
import logging
import re
import socket

import netifaces

from .. import trust
from . import CORE, FunctionSeam, SeamError, core, register

_logger = logging.getLogger(__name__)

MANAGER = f'{CORE}.main'
HELPERS = f'{CORE}.tools.helpers'

# Where the address the box reports comes from, in the order it is chosen.
OWN_NAME = 'own_name'            # the name the installer gave the box
ADDRESS = 'address'              # an IPv4 address of the site's network
LOCAL_NAME = 'local_name'        # the box has no such address: its name on the local network
CORE_VALUE = 'core'              # the seam is not in place: what core computes

_HOST_NAME = re.compile(r'(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*')

# The functions of core each seam wraps, for the public functions below.
_originals = {}
_said = {}


def _helpers():
    return core('tools.helpers')


def _names(function):
    return set(inspect.unwrap(function).__code__.co_names)


def _tell_once(what, value, message, *arguments):
    """Log `message` when what the box says of `what` is not what it said last."""
    if _said.get(what) != value:
        _said[what] = value
        _logger.info(message, *arguments)


def browsable(address):
    """Whether a browser on the site's network can be sent to `address`.

    A host name is, an IPv4 address of a network is. A link-local, loopback,
    unspecified, multicast or reserved address is not, and no IPv6 address is:
    the server writes the address into links without brackets.
    """
    if not isinstance(address, str) or not address:
        return False
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return bool(_HOST_NAME.fullmatch(address)) and address != 'localhost' and not address.endswith('.localhost')
    return found.version == 4 and not (
        found.is_link_local or found.is_loopback or found.is_unspecified or found.is_multicast or found.is_reserved)


def _is_ip_address(value):
    try:
        ipaddress.ip_address(value)
    except (TypeError, ValueError):
        return False
    return True


def _site_addresses():
    """The IPv4 addresses of the site's network the box holds."""
    for name in sorted(netifaces.interfaces()):
        try:
            entries = netifaces.ifaddresses(name).get(netifaces.AF_INET, ())
        except ValueError:
            continue
        for entry in entries:
            if browsable(entry.get('addr')):
                yield entry['addr']


def _choose_address(core_value):
    helpers = _helpers()
    # Spelled as the lock spells the names by which a browser reaches the box. The name Viindoo issued for the box
    # is not reported: a till reaches the box by its address on the site's network, which needs no name service,
    # and the server keeps the name in the public name of the box.
    name = (helpers.get_conf(trust.BOX_ADDRESS_KEY) or '').strip().lower()
    if browsable(name):
        return {'address': name, 'source': OWN_NAME, 'core': core_value}
    # Only an address: core derives a name from the certificate zone of its vendor, which the box never reports.
    if _is_ip_address(core_value) and browsable(core_value):
        return {'address': core_value, 'source': ADDRESS, 'core': core_value}
    site = next(_site_addresses(), '')
    if site:
        return {'address': site, 'source': ADDRESS, 'core': core_value}
    return {'address': f'{socket.gethostname().lower()}.local', 'source': LOCAL_NAME, 'core': core_value}


def reported_address():
    """The address the box reports to its server, which the server hands to browsers.

    :return: ``address``, its ``source`` (OWN_NAME, ADDRESS, LOCAL_NAME, or CORE_VALUE when the seam of
        `Manager._get_domain` is not in place) and ``core``, the value core computes, kept to show what was set aside
    :rtype: dict
    """
    manager = core('main').manager
    original = _originals.get('domain')
    if original is None:
        value = manager._get_domain()
        return {'address': value, 'source': CORE_VALUE, 'core': value}
    return _choose_address(original(manager))


@functools.cache
def release_mark():
    """What the detailed version of the box ends with: `+viin.<release>`, `+viin` when the layer names none."""
    try:
        # Not at the top: loading the seams to check them must not start what the update file starts.
        from .. import update

        name = update.release()
    except Exception:  # the box reports no release name rather than failing
        _logger.exception('The release the box runs cannot be read: the box reports none')
        name = ''
    return f'+viin.{name}' if name else '+viin'


class _HeldByManager(FunctionSeam):
    """A function whose answer core's device manager keeps in `attribute` from the moment core is imported."""

    attribute = ''

    def _manager(self):
        try:
            return core('main').manager
        except (KeyError, AttributeError):
            raise SeamError("core's device manager does not exist") from None

    def check(self):
        super().check()
        manager = self._manager()
        if not hasattr(manager, self.attribute):
            raise SeamError(f'the device manager does not keep {self.attribute}')
        try:
            reported = _names(type(manager)._send_all_devices)
        except AttributeError:
            raise SeamError('Manager._send_all_devices does not exist') from None
        if self.attribute not in reported:
            raise SeamError(f'Manager._send_all_devices does not report {self.attribute}')

    def current(self, manager):
        raise NotImplementedError

    def apply(self):
        super().apply()
        manager = self._manager()
        setattr(manager, self.attribute, self.current(manager))


@register
class ReportedAddress(_HeldByManager):
    number = 7
    module = MANAGER
    name = 'Manager._get_domain'
    parameters = ('self',)
    attribute = 'domain'
    feature = ("the box reports the installer's own name, else an address of the site's network - also while it "
               'holds a Viindoo name - and never one a browser cannot open')

    def replacement(self, original):
        _originals['domain'] = original

        def _get_domain(manager):
            chosen = _choose_address(original(manager))
            _tell_once('address', (chosen['source'], chosen['address']),
                       'The box reports the address %s to its server (%s)', chosen['address'], chosen['source'])
            return chosen['address']

        return _get_domain

    def current(self, manager):
        return manager._get_domain()


@register
class ReportedVersion(_HeldByManager):
    number = 11
    module = HELPERS
    name = 'get_version'
    parameters = ('detailed_version',)
    attribute = 'version'
    feature = 'the version the box reports names the Viindoo release it runs'

    def replacement(self, original):
        _originals['version'] = original

        # The short form is left as core gives it: core reads it as a number.
        def get_version(detailed_version=False):
            version = original(detailed_version=detailed_version)
            return f'{version}{release_mark()}' if detailed_version and version else version

        return get_version

    def current(self, manager):
        return _helpers().get_version(detailed_version=True)
