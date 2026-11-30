"""Seams of the network: the name of the access point of the box, the hosts the box looks at the network to, and
who joins the box to a Wi-Fi network."""
import logging
from pathlib import Path
from urllib.parse import urlsplit

from .. import wifi
from . import CORE, PartsSeam, Replaced, SeamError, core, register

_logger = logging.getLogger(__name__)

HELPERS = f'{CORE}.tools.helpers'
WIFI = f'{CORE}.tools.wifi'
ACCESS_POINT_NAME = 'Viindoo-IoT'
INTERFACE = 'wlan0'
NETWORK_INTERFACES = Path('/sys/class/net')
# Hosts of the vendor of core, which the box never looks at.
VENDOR_DOMAIN = 'odoo.com'


def access_point_name():
    """The name of the access point of the box: Viindoo-IoT and the hardware address of its Wi-Fi interface.

    :return: the name; without the address when the interface gives none
    """
    try:
        address = (NETWORK_INTERFACES / INTERFACE / 'address').read_text(encoding='ascii').strip().lower()
    except (OSError, ValueError):
        address = ''
    digits = address.replace(':', '')
    return f'{ACCESS_POINT_NAME}-{digits}' if len(digits) == 12 and digits.isalnum() else ACCESS_POINT_NAME


def _access_point_named(_original):
    def get_access_point_ssid():
        return access_point_name()

    return get_access_point_ssid


def _is_vendor_host(host):
    host = str(host or '').lower().rstrip('.')
    return host == VENDOR_DOMAIN or host.endswith(f'.{VENDOR_DOMAIN}')


def _server_host():
    return urlsplit(core('tools.helpers').get_odoo_server_url() or '').hostname


def _network_of_the_server(original):
    def check_network(host=None):
        if _is_vendor_host(host):
            host = _server_host()
            if not host:
                return None
        return original(host)

    return check_network


def _no_image_check(_original):
    def check_image():
        _logger.debug('The box does not ask the vendor of core which image is the latest')
        return False

    return check_image


def _no_reconnection(_original):
    def reconnect(ssid=None, password=None, force_update=False):
        # The layer joins the box to its network and starts the access point: core's loop leaves both alone.
        return bool(core('tools.helpers').get_ip())

    return reconnect


@register
class AccessPointName(Replaced):
    number = 28

    def __init__(self):
        super().__init__(WIFI, 'get_access_point_ssid', (), _access_point_named)

    feature = 'the access point of the box announces a name of Viindoo, in its configuration, its QR code and its page'


@register
class NetworkProbe(PartsSeam):
    number = 29
    target = f'{HELPERS}.check_network and check_image'
    feature = 'the box looks at the network to its own server, never to a host of the vendor of core'

    def __init__(self):
        self._replaced = {
            'check_network': Replaced(HELPERS, 'check_network', ('host',), _network_of_the_server),
            'check_image': Replaced(HELPERS, 'check_image', (), _no_image_check),
        }

    @property
    def parts(self):
        return tuple(self._replaced)

    def check_part(self, part):
        self._replaced[part].check()

    def apply_part(self, part):
        self._replaced[part].apply()


@register
class WifiOwner(Replaced):
    number = 30

    def __init__(self):
        super().__init__(WIFI, 'reconnect', ('ssid', 'password', 'force_update'), _no_reconnection)

    feature = ('the layer joins the box to its Wi-Fi network and starts its access point after the wait it keeps; '
               'core does not rejoin and does not start the access point on its own')

    def check(self):
        super().check()
        differences = wifi.core_differences()
        if differences:
            raise SeamError('; '.join(differences))
