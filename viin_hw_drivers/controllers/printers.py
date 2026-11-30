"""The route by which an installer adds a network printer that does not announce itself on the network of the box.

Such a printer - typically one that takes raw jobs on port 9100 - is never
found by the print server alone. The box gives it a print queue whose name
makes core's printer interface take it for the kind the installer chose; core
finds the queue at its next look at the printers and the server learns of the
printer then. What the caller sends is never logged nor sent back.
"""
import functools
import ipaddress
import logging
import re
import threading
import traceback

from odoo import http
from odoo.http import request

from odoo.addons.viin_hw_drivers import device_tests, lock, seams

_logger = logging.getLogger(__name__)

BOX_ERROR = {'status': 'failed', 'reason': 'box_error'}
DEFAULT_PORT = 9100
# What the installer chooses, the kind core then gives the printer, and the word a queue name needs for that kind.
KINDS = {
    'label': (device_tests.LABEL, device_tests.LABEL_MARK),
    'receipt': (device_tests.RECEIPT, device_tests.RECEIPT_NAMES[0].upper()),
    'office': (device_tests.OFFICE, ''),
}
MAX_ADDRESS = 255
MAX_NAME = 60
MAX_COPIES = 99
DEFAULT_NAME = 'Network_printer'
# Core lists a print queue it did not name itself only when its name says how the printer is reached.
SOCKET_WORD = 'socket'
# Taking a queue name and adding the queue must not interleave with another press.
_queues_lock = threading.Lock()

_IPV6 = re.compile(r'\[(?P<host>[0-9A-Fa-f:.]+)\](?::(?P<port>[0-9]{1,5}))?')
_OTHER = re.compile(r'(?P<host>[A-Za-z0-9.-]+)(?::(?P<port>[0-9]{1,5}))?')
_LABEL = re.compile(r'(?!-)[A-Za-z0-9-]{1,63}(?<!-)')
_NOT_IN_NAME = re.compile(r'[^A-Za-z0-9_-]+')


def _contained(endpoint):
    """Decorator of a route: an error the route did not foresee is answered BOX_ERROR, quoting nothing it was sent."""
    @functools.wraps(endpoint)
    def contained(*args, **kwargs):
        try:
            return endpoint(*args, **kwargs)
        except Exception as error:  # an unforeseen error answers BOX_ERROR and quotes nothing it was sent
            origin = traceback.extract_tb(error.__traceback__)[-1]
            _logger.error(
                '%s failed on this box: %s at %s:%s',
                request.httprequest.path, type(error).__name__, origin.filename, origin.lineno)
            return dict(BOX_ERROR)

    return contained


def _refused(reason):
    return {'status': 'refused', 'reason': reason}


def _ip(text):
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _host(text):
    """`text` as the host of a printer address; the box itself is never one.

    :return: the host, or None when `text` is none
    """
    found = _ip(text)
    if found is None:
        if text.replace('.', '').isdigit():
            return None
        labels = text.rstrip('.').split('.')
        if len(text) > 253 or not all(map(_LABEL.fullmatch, labels)) or text.lower().rstrip('.') == 'localhost':
            return None
        return text.lower().rstrip('.')
    if found.is_loopback or found.is_unspecified or found.is_multicast:
        return None
    return f'[{found}]' if found.version == 6 else str(found)


def device_uri(address):
    """The print-server address of a printer that takes raw jobs at `address`.

    :param address: a host name, an IPv4 address or an IPv6 address, with or without a port (an IPv6
        address with a port in brackets); the port is DEFAULT_PORT when none is given
    :return: the print-server address, or None when `address` is not a printer address
    """
    if not isinstance(address, str) or len(address) > MAX_ADDRESS:
        return None
    text = address.strip()
    bare = _ip(text)
    if bare is not None and bare.version == 6:
        found = {'host': text, 'port': None}
    else:
        found = _IPV6.fullmatch(text) or _OTHER.fullmatch(text)
    if not found:
        return None
    host = _host(found['host'])
    port = int(found['port'] or DEFAULT_PORT)
    if not host or not 0 < port < 65536:
        return None
    return f'socket://{host}:{port}'


def kind_by_name(queue):
    """The kind core's printer interface gives a printer known only by the name of its queue."""
    lowered = queue.lower()
    if any(word in lowered for word in device_tests.RECEIPT_NAMES):
        return device_tests.RECEIPT
    if any(word in lowered for word in device_tests.LABEL_NAMES):
        return device_tests.LABEL
    return device_tests.OFFICE


def _base_name(name, uri):
    """The start of the queue name: the name the installer gave, else one made of the address.

    :return: the start of the name, or '' when the name given is unusable
    """
    if name is None or name == '':
        host = uri.removeprefix('socket://').rsplit(':', 1)[0]
        return f'{DEFAULT_NAME}_{_NOT_IN_NAME.sub("_", host)}'.strip('_')[:MAX_NAME]
    if not isinstance(name, str) or len(name) > MAX_NAME:
        return ''
    return _NOT_IN_NAME.sub('_', name.strip()).strip('_-')


def _queue_name(base, mark, taken):
    """A queue name that starts with `base` and ends with `mark`.

    :param taken: the queue names in use, in lower case
    :return: a name not in `taken`, or '' when none is left
    """
    for copy in range(1, MAX_COPIES + 1):
        start = base if copy == 1 else f'{base}_{copy}'
        name = f'{start}_{mark}' if mark else start
        if name.lower() not in taken:
            return name
    return ''


def _printer_interface():
    """Core's printer interface, the class by which it names the devices it lists.

    :return: the class, or ``None`` when core has not loaded it
    """
    for interface in seams.core('main').interfaces.values():
        is_printer = getattr(interface, 'connection_type', '') == 'printer'
        if is_printer and callable(getattr(interface, 'get_identifier', None)):
            return interface
    return None


def _print_server():
    import cups

    return cups.Connection()


def add_network_printer(address, kind, name=None):
    """Give the printer that takes raw jobs at `address` a print queue core takes for a printer of `kind`.

    :param name: the start of the queue name; one is made of the address when none is given
    :return: {'status': 'added', 'queue', 'identifier', 'kind', 'appears_within'}, where `identifier` is the one
        core gives the device and `appears_within` the seconds within which core finds it;
        {'status': 'refused', 'reason': invalid_address, invalid_kind, invalid_name or already_added, with
        `queue` the queue the box already has for that address}; or {'status': 'failed', 'reason':
        print_server_unavailable or print_server_error}
    """
    if not isinstance(kind, str) or kind not in KINDS:
        return _refused('invalid_kind')
    uri = device_uri(address)
    if not uri:
        return _refused('invalid_address')
    wanted, mark = KINDS[kind]
    base = _base_name(name, uri)
    if base and SOCKET_WORD not in base.lower():
        base = f'{SOCKET_WORD}_{base}'[:MAX_NAME].strip('_-')
    if mark and mark.lower() in base.lower():
        mark = ''
    if not base or kind_by_name(f'{base}_{mark}' if mark else base) != wanted:
        return _refused('invalid_name')
    interface = _printer_interface()
    if not interface:
        return {'status': 'failed', 'reason': 'print_server_unavailable'}
    try:
        with _queues_lock:
            connection = _print_server()
            queues = connection.getPrinters()
            existing = next((queue for queue, attributes in sorted(queues.items())
                             if str(attributes.get('device-uri', '')).lower() == uri.lower()), None)
            if existing:
                return dict(_refused('already_added'), queue=existing)
            queue = _queue_name(base, mark, {queue.lower() for queue in queues})
            if not queue:
                return _refused('invalid_name')
            connection.addPrinter(name=queue, device=uri)
            connection.enablePrinter(queue)
            connection.acceptJobs(queue)
            connection.setPrinterUsersAllowed(queue, ['all'])
    except Exception as error:  # the print server raises many kinds of errors; the answer is a reason
        _logger.warning('The print server refused a new network printer: %s', type(error).__name__)
        return {'status': 'failed', 'reason': 'print_server_error'}
    _logger.info('A network printer was given the print queue %s, which core takes for a %s', queue, wanted)
    return {
        'status': 'added',
        'queue': queue,
        'identifier': interface.get_identifier(None, queue),
        'kind': wanted,
        'appears_within': interface._loop_delay,
    }


class BoxPrinters(http.Controller):

    @http.route('/viin_hw/printer_add', type='jsonrpc', auth='none', methods=['POST'], save_session=False)
    @_contained
    @lock.protected
    def printer_add(self, address=None, kind=None, name=None):
        """Add a network printer that does not announce itself: `add_network_printer`. It changes a setting."""
        return add_network_printer(address, kind, name)
