"""What the page of the screen of the box shows beside the status of the box: the name of its access point and the
QR codes that open the page of the box."""
import logging

from .seams import core

_logger = logging.getLogger(__name__)

ACCESS_POINT_ADDRESS = '10.11.12.1'
ON_ACCESS_POINT = 'access_point'


def _qr(data):
    """The image of a QR code as a data address; ``None`` when it cannot be made."""
    try:
        return core('tools.wifi').generate_qr_code_image(data)
    except Exception:  # the page shows no QR code rather than failing
        _logger.exception('A QR code of the screen of the box could not be made')
        return None


def information(network):
    """The extra data of the page of the screen.

    The QR code that joins the Wi-Fi is that of the access point of the box, which has no password: a network the
    box joins is never shown as a code.

    :param network: the ``network`` of the status of the box
    :return: ``access_point_name``, ``qr_wifi`` (``None`` unless the box is on its access point) and ``qr_url`` (the
        address of the page of the box, ``None`` without an address)
    :rtype: dict
    """
    wifi = core('tools.wifi')
    name = wifi.get_access_point_ssid()
    on_access_point = network['kind'] == ON_ACCESS_POINT
    address = ACCESS_POINT_ADDRESS if on_access_point else network['address']
    return {
        'access_point_name': name,
        'qr_wifi': _qr(f'WIFI:S:{name};T:nopass;;;') if on_access_point else None,
        'qr_url': _qr(f'http://{address}') if address else None,
    }
