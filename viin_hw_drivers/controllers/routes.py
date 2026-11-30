"""What the box does with each route of core: close it, lock it, keep it from other web sites, or leave it to core.

Core is not changed. For each controller of core that has a route to change,
this file makes a controller that inherits from it - the way Odoo lets a module
change the routes of another. What decides is the address of a route, whatever
core names the method that serves it.

ROUTES is the table of the routes of the box module of core, and of the
addresses by which the `web` module of core manages databases: of those, one the
table does not list is not served, and `CoreRoutes` reports every difference
between the table and what core registers. Two kinds of routes are outside the
table and served as core serves them: the other routes of `web`, and the routes
that the device driver files of core define, each for its own device.

The route by which a page uses a device stays core's, but for what the box
keeps of it: a choice in SETTING_ACTIONS is a setting, restarting the box is one,
and so is whatever changes the screen of the box - an address that is neither a
page of the server of the box nor one of the box, or an action a page of another
web site asks.
"""
import collections
import functools
import importlib
import inspect
import logging
import socket
from urllib.parse import urlsplit

from odoo import http
from odoo.http import request
from odoo.tools import config

from odoo.addons.viin_hw_drivers import lock, pairing, seams, trust, wifi

_logger = logging.getLogger(__name__)

CLOSED = 'closed'        # core's method is not served: the address answers "not found", or a method of the layer's
LOCKED = 'locked'        # a setting: `lock.protected` says which requests it runs for
STOCK = 'stock'          # served as core serves it
# From the fate that gives least to the one that gives most.
FATES = (CLOSED, LOCKED, STOCK)

# A row of ROUTES: the method of core that serves the address, the fate of the route, whether the route answers
# the pages of another web site where core lets it (without `other_sites` it allows no other origin), and whether core
# serves it on a Raspberry Pi only.
Route = collections.namedtuple('Route', ('method', 'fate', 'other_sites', 'linux_only'), defaults=(False, False))

# The controller files core loads with its box module: each of their routes is in ROUTES, or is not served.
BOX_CONTROLLERS = ('odoo.addons.iot_drivers.controllers',)
# The module the page of core is built on. Of its routes, ROUTES has the ones under DATABASES and no other.
WEB_CONTROLLERS = 'odoo.addons.web.controllers'
DATABASES = '/web/database'

CONNECT = '/iot_drivers/connect_to_server'
DISCONNECT = '/iot_drivers/server_clear'
JOIN_WIFI = '/iot_drivers/update_wifi'
FORGET_WIFI = '/iot_drivers/wifi_clear'
# The parameters of core's JOIN_WIFI method, in its order: the layer serves the route with these and no other. Core
# taking one more, one less, or these in another order is a difference of the seam.
WIFI_PARAMETERS = ('self', 'essid', 'password')
DEVICE_ACTION = '/iot_drivers/action'
# The parameter in which DEVICE_ACTION takes the action a device is asked for, as an object.
ACTION_PARAMETER = 'data'
# The parameter that names the device, or the box itself.
DEVICE_PARAMETER = 'device_identifier'
# The actions of DEVICE_ACTION that are settings of the box, kept across its restarts: whether a keyboard device
# is used as a scanner, and its layout. They are locked like the routes that are settings.
SETTING_ACTIONS = ('update_is_scanner', 'update_layout')
# The action of DEVICE_ACTION that restarts the box, when the device it names is the box itself.
RESTART_ACTION = 'restart_odoo'
# The action of DEVICE_ACTION that gives the screen of the box the address it shows, and the key of that address.
# The box keeps the address across its restarts: it is a setting unless `_is_own_page`.
SCREEN_ACTION = 'update_url'
SCREEN_ADDRESS = 'url'
# The other actions that change the screen of the box: the page of the server of a till, or the box page, asks them.
SCREEN_ACTIONS = ('open', 'open_kiosk', 'close', 'rotate_screen')
# What DEVICE_ACTION answers on a box without a server, where no unlock proof exists, for an address of the screen
# that is a setting.
OTHER_ADDRESS = {'status': 'forbidden', 'reason': 'other_address'}
# The port of the web server of the box, per scheme; it hands requests on to the box service.
WEB_SERVER_PORTS = {'http': 80, 'https': 443}

ROUTES = {
    # Online services of the vendor of core: its customer credential, a remote tunnel, a payment terminal.
    '/iot_drivers/save_credential': Route('save_credential', CLOSED),
    '/iot_drivers/clear_credential': Route('clear_credential', CLOSED),
    '/iot_drivers/enable_ngrok': Route('enable_remote_connection', CLOSED, linux_only=True),
    '/iot_drivers/disable_ngrok': Route('disable_remote_connection', CLOSED, linux_only=True),
    '/iot_drivers/is_ngrok_enabled': Route('is_ngrok_enabled', CLOSED, linux_only=True),
    '/iot_drivers/six_payment_terminal_add': Route('add_six_terminal', CLOSED),
    '/iot_drivers/six_payment_terminal_clear': Route('clear_six_terminal', CLOSED),
    # Software of the box taken from elsewhere than a Viindoo release: the driver files.
    '/iot_drivers/load_iot_handlers': Route('load_iot_handlers', CLOSED),
    # What core's page reads is what the page of the layer reads from the layer.
    '/iot_drivers/data': Route('get_homepage_data', CLOSED),
    # Database management: a box has no database.
    f'{DATABASES}/selector': Route('selector', CLOSED),
    f'{DATABASES}/manager': Route('manager', CLOSED),
    f'{DATABASES}/create': Route('create', CLOSED),
    f'{DATABASES}/duplicate': Route('duplicate', CLOSED),
    f'{DATABASES}/drop': Route('drop', CLOSED),
    f'{DATABASES}/backup': Route('backup', CLOSED),
    f'{DATABASES}/restore': Route('restore', CLOSED),
    f'{DATABASES}/change_password': Route('change_password', CLOSED),
    f'{DATABASES}/list': Route('list', CLOSED),
    # Core's own version check asks its vendor, and its update follows the code branch of the server: the layer
    # serves these two addresses with methods of its own.
    '/iot_drivers/version_info': Route('get_version_info', CLOSED, linux_only=True),
    '/iot_drivers/update_git_tree': Route('update_git_tree', CLOSED, linux_only=True),
    # Settings: the server of the box, its network, its log levels, a restart, shell access.
    CONNECT: Route('connect_to_odoo_server', LOCKED),
    DISCONNECT: Route('clear_server_configuration', LOCKED),
    JOIN_WIFI: Route('update_wifi', LOCKED, linux_only=True),
    FORGET_WIFI: Route('clear_wifi_configuration', LOCKED, linux_only=True),
    '/iot_drivers/log_levels_update': Route('update_log_level', LOCKED),
    '/iot_drivers/restart_odoo_service': Route('odoo_service_restart', LOCKED),
    '/iot_drivers/generate_password': Route('generate_password', LOCKED, linux_only=True),
    # The pages of the box and what they read.
    '/': Route('index', STOCK),
    '/logs': Route('logs_page', STOCK),
    '/status': Route('status_page', STOCK),
    '/iot_drivers/ping': Route('ping', STOCK),
    '/iot_drivers/wifi': Route('get_available_wifi', STOCK, linux_only=True),
    '/iot_drivers/iot_logs': Route('get_iot_logs', STOCK),
    '/iot_drivers/log_levels': Route('log_levels', STOCK),
    '/iot_drivers/download_logs': Route('download_logs', STOCK),
    # Devices: the pages of the server call these from the browser of a user, as another web site than the box.
    '/hw_proxy/hello': Route('hello', STOCK, other_sites=True),
    '/hw_proxy/status_json': Route('status_json', STOCK, other_sites=True),
    DEVICE_ACTION: Route('action', STOCK, other_sites=True),
    '/iot_drivers/event': Route('event', STOCK, other_sites=True),
}


def _defined_in(controller, *packages):
    return controller.__module__.startswith(tuple(f'{package}.' for package in packages))


def _is_core(controller):
    return _defined_in(controller, *BOX_CONTROLLERS, WEB_CONTROLLERS)


def _manages_databases(address):
    return address == DATABASES or address.startswith(f'{DATABASES}/')


def _core_controllers():
    """The controller classes of core that ROUTES may be about.

    :return: (the classes, why one of their packages could not be imported)
    """
    problems = []
    for package in (*BOX_CONTROLLERS, WEB_CONTROLLERS):
        try:
            importlib.import_module(package)
        except Exception as error:  # a package that fails to import is a difference of the seam, not a crash
            problems.append(f'{package} cannot be imported ({type(error).__name__})')
    found, pending = [], [http.Controller]
    while pending:
        controller = pending.pop()
        pending.extend(controller.__subclasses__())
        if _is_core(controller) and controller not in found:
            found.append(controller)
    return sorted(found, key=lambda controller: (controller.__module__, controller.__qualname__)), problems


def _addresses(controller, name):
    """Where Odoo serves the method `name` of `controller`.

    :return: the addresses of the nearest class that gives any, or ()
    """
    for owner in controller.__mro__:
        routing = getattr(vars(owner).get(name), 'original_routing', None) or {}
        if routing.get('routes'):
            return tuple(routing['routes'])
    return ()


def _endpoints(controller):
    """The routes ROUTES is about that `controller` itself defines, or defines again.

    :return: [(method name, addresses)]
    """
    whole = _defined_in(controller, *BOX_CONTROLLERS)
    found = []
    for name, member in vars(controller).items():
        addresses = _addresses(controller, name) if inspect.isfunction(member) else ()
        if addresses and (whole or any(map(_manages_databases, addresses))):
            found.append((name, addresses))
    return found


def _fate(addresses):
    """The fate of a method served at `addresses`.

    :return: of the fates of its addresses, the one that gives least
    """
    fates = {ROUTES[address].fate if address in ROUTES else CLOSED for address in addresses}
    return min(fates, key=FATES.index)


def _answers_other_sites(addresses):
    return all(address in ROUTES and ROUTES[address].other_sites for address in addresses)


def _route(addresses):
    """The route decorator of the layer for a method served at `addresses`.

    It leaves the routing of core as it is, but for a method that does not
    answer other web sites: there it allows no other origin, whatever core does.
    """
    return http.route() if _answers_other_sites(addresses) else http.route(cors=None)


class _NotServed:
    """Takes the place of a method of core that the box must not serve.

    Odoo routes an attribute of a controller only when it is a method: read on a controller, this one is none. Read
    on a class it is `routing`, because Odoo reads the routing of every class that defines the name.
    """

    def __init__(self, routing):
        self._routing = routing

    def __get__(self, controller, owner=None):
        return self._routing if controller is None else None


# The controllers that no class of the layer extends. Core's `toggleable` knows the controller of the device routes by
# the name of its class, and Odoo renames a controller another class extends: it would take it for no controller.
IN_PLACE = ('DriverController',)


def _lock_in_place(controller):
    """Give the routes of `controller` their fate in the controller itself, which no other class extends.

    Its routes are served as core serves them: the device route runs `_use_device`, and a route that answers no
    other web site allows no other origin.
    """
    for name, addresses in _endpoints(controller):
        function = vars(controller)[name]
        if getattr(function, 'viin_in_place', False):
            continue
        if not _answers_other_sites(addresses):
            function.original_routing['cors'] = None
        if DEVICE_ACTION in addresses:
            function = _run_around(function, _use_device)
        function.viin_in_place = True
        setattr(controller, name, function)


def _run_around(method, runner):
    """`method`, which runs as `runner` lets it."""
    @functools.wraps(method)
    def endpoint(self, *args, **kwargs):
        return runner(functools.partial(method, self), *args, **kwargs)

    return endpoint


def _lock(controller):
    """The controller that inherits from `controller` to give its routes their fate.

    :return: the controller, or None when core serves all the routes as they are
    """

    def original(self, name):
        return getattr(super(owner, self), name)

    def served(name, addresses, fate):
        run = _runner(addresses)

        def endpoint(self, *args, **kwargs):
            return run(original(self, name), *args, **kwargs)

        endpoint.__name__ = endpoint.__qualname__ = name
        if fate == LOCKED:
            endpoint = lock.protected(endpoint)
            if {CONNECT, DISCONNECT} & set(addresses):
                # The lock is asked twice: before the wait, so that a request it refuses never waits, and once
                # no other change of the server is under way, which is the answer that counts.
                endpoint = lock.protected(_one_at_a_time(endpoint))
        return _route(addresses)(endpoint)

    body = {}
    for name, addresses in _endpoints(controller):
        fate = _fate(addresses)
        if fate == CLOSED:
            body[name] = _NotServed(_route(addresses)(vars(controller)[name]))
        elif fate == LOCKED or DEVICE_ACTION in addresses or not _answers_other_sites(addresses):
            body[name] = served(name, addresses, fate)
    if not body:
        return None
    owner = type(f'{controller.__name__}Lock', (controller,), {
        '__module__': __name__,
        '__doc__': f'The routes of {controller.__name__} that the box closes, locks or keeps from other web sites.',
        **body,
    })
    return owner


def _runner(addresses):
    """How the layer serves the route of core at `addresses`.

    :return: a function of core's method and its arguments
    """
    if DISCONNECT in addresses:
        return _leave_server
    if CONNECT in addresses:
        return _change_server
    if JOIN_WIFI in addresses:
        return _join_wifi
    if FORGET_WIFI in addresses:
        return _forget_wifi
    if DEVICE_ACTION in addresses:
        return _use_device
    return _as_core


def _as_core(method, *args, **kwargs):
    return method(*args, **kwargs)


def _one_at_a_time(endpoint):
    """`endpoint`, run while no other change of the server of the box is under way, a pairing attempt included."""
    @functools.wraps(endpoint)
    def alone(*args, **kwargs):
        with pairing.changing_server():
            return endpoint(*args, **kwargs)

    return alone


def _asked(data):
    """What a device is asked for in `data`, the object a page sends.

    :return: the request as a dict, empty when `data` holds none
    """
    return data if isinstance(data, dict) else {}


def _is_page(path):
    """Whether `path` leads, on the box, to no route that ROUTES closes or locks.

    A browser and the box fold a path before it is matched - doubled slashes,
    dot segments, a slash at the end: a path they may fold is no page.
    """
    folded = path.strip('/')
    if folded and {'', '.', '..'} & set(folded.split('/')):
        return False
    route = ROUTES.get(f'/{folded}')
    return route is None or route.fate == STOCK


def _is_own_page(address):
    """Whether `address` leads the browser of the screen to the server of the box, or to a page the box serves.

    The server is the one the box holds a credential of, at the very scheme,
    host and port the box knows it by. The box is one of `lock.box_hosts`, on
    the port of its web server or of the box service.
    """
    found = lock.origin(address, plain=True)
    if not found:
        return False
    scheme, host, port = found
    if lock.is_locked() and found == lock.origin(seams.core('tools.helpers').get_conf(trust.SERVER_KEY)):
        return True
    on_box = port == WEB_SERVER_PORTS[scheme] or (scheme, port) == ('http', config['http_port'])
    return on_box and host in lock.box_hosts() and _is_page(urlsplit(address).path)


def _screen_takes(address):
    """Whether the current request may give the screen of the box `address`.

    Without an address core opens again the one the box keeps. A request that
    proves an unlock gives any address; every other request, and so every
    request on a box without a server, gives one that `_is_own_page`.
    """
    return not address or (lock.is_locked() and lock.is_unlocked()) or _is_own_page(address)


def _is_own_origin(sender):
    """Whether a page at `sender`, as `lock.origin` spells it, is a page of the server of the box or of the box."""
    if not sender:
        return False
    helpers = seams.core('tools.helpers')
    scheme, host, port = sender
    if lock.is_locked() and sender == lock.origin(helpers.get_odoo_server_url()):
        return True
    on_a_port_of_the_box = port == WEB_SERVER_PORTS[scheme] or (scheme, port) == ('http', config['http_port'])
    return host in lock.box_hosts() and on_a_port_of_the_box


def _asked_by_own_page():
    """Whether the current request is not one a browser sent for a page of a web site that is neither the server of
    the box nor the box.

    A request that carries no mark of a page - a script, a browser for an address a person types - is not one.
    """
    headers = request.httprequest.headers
    senders = [lock.origin(sender) for sender in map(headers.get, ('Origin', 'Referer')) if sender is not None]
    if senders:
        return all(_is_own_origin(sender) for sender in senders)
    return (headers.get('Sec-Fetch-Site') or 'none').strip().lower() in lock.OWN_SITE


def _page_may_change_screen():
    """Whether the current request may change the screen of the box: it proves an unlock, or a page of the server
    of the box or of the box asks."""
    return (lock.is_locked() and lock.is_unlocked()) or _asked_by_own_page()


def _screen_refusal():
    return lock.refusal() if lock.is_locked() else lock.refusal(lock.OTHER_SITE)


def _use_device(action, *args, **kwargs):
    """Run core's device action, unless it changes a setting of the box and the request may not change the settings."""
    asked = _asked(kwargs.get(ACTION_PARAMETER))
    name = asked.get('action')
    if not isinstance(name, str):
        return action(*args, **kwargs)
    if name == RESTART_ACTION and kwargs.get(DEVICE_PARAMETER) == seams.core('tools.helpers').get_identifier():
        # Core restarts the box for any page that asks: the box asks for the settings code, as for its own route.
        if lock.from_other_site():
            return lock.refusal(lock.OTHER_SITE)
        if not lock.is_unlocked():
            return lock.refusal()
    if name in SETTING_ACTIONS and not lock.is_unlocked():
        return lock.refusal()
    if name == SCREEN_ACTION and not _screen_takes(asked.get(SCREEN_ADDRESS)):
        return lock.refusal() if lock.is_locked() else lock.refusal(OTHER_ADDRESS)
    if name in SCREEN_ACTIONS and not _page_may_change_screen():
        return _screen_refusal()
    return action(*args, **kwargs)


def _leave_server(disconnect, *args, **kwargs):
    """Make the box forget the layer's keys for its server, then run core's "disconnect".

    The layer forgets what it keeps for the server and keeps the settings of
    the box (`pairing.clear_viindoo_configuration`), so that the box can be
    connected elsewhere. Core then forgets the server and restarts the box service: it ends
    up forgetting both, and what the layer kept is gone before the restart is scheduled.
    """
    try:
        pairing.clear_viindoo_configuration()
    except Exception:  # core still disconnects when the layer cannot forget its keys
        _logger.exception('The box could not forget everything it kept for its server; core forgets the server')
    return disconnect(*args, **kwargs)


def _join_wifi(_core_join, essid, password=None, persistent=False):
    """Start to join a Wi-Fi network as `wifi.join` does, and answer how to open the box itself.

    Core's route also answers an address: its server's, or else the one the
    box has on its current network. Neither leads to the box once it has
    joined: the box does not know its new address when it answers, the join
    runs in the background. Its host name is its own for life, and a browser
    on the network finds it by the name `<host name>.local`.

    :param password: empty or missing for a network without one; passed as it is otherwise
    :return: core's `status` and `message`, and `box` (`host_name`, `local_name` and `url`, the address by
        which a browser opens the box); `refused` with its reason for a name or a password `wifi.refusal`
        refuses; `failed` with reason `busy`, not started, while the box changes its Wi-Fi by itself
    """
    password = '' if password is None else password
    reason = wifi.refusal(essid, password)
    if reason:
        return {'status': 'refused', 'reason': reason}
    if not wifi.join(essid, password, keep=bool(persistent)):
        return {'status': 'failed', 'reason': 'busy'}
    host_name = socket.gethostname().lower()
    return {
        'status': 'success',
        'message': f'Connecting to {essid}',
        'box': {'host_name': host_name, 'local_name': f'{host_name}.local', 'url': f'http://{host_name}.local'},
    }


def _forget_wifi(forget, *args, **kwargs):
    """Run core's "forget the saved network", which empties core's keys, then forget the network the box keeps."""
    answer = forget(*args, **kwargs)
    wifi.forget()
    return answer


def _change_server(connect, *args, **kwargs):
    """Run core's "connect", then drop the certificates trusted for a server the box leaves.

    The box trusts only what the installer trusted for its server; a call that leaves the server as it was (a
    refusal, the same server again) keeps them.
    """
    helpers = seams.core('tools.helpers')
    server = helpers.get_conf('remote_server')
    try:
        return connect(*args, **kwargs)
    finally:
        if helpers.get_conf('remote_server') != server:
            trust.forget_certificates(helpers)


def _parameter_changes(expected, found):
    """How the parameter names `found` differ from `expected`.

    :return: one phrase per difference: names added, names removed, another order
    """
    changes = []
    added = [parameter for parameter in found if parameter not in expected]
    removed = [parameter for parameter in expected if parameter not in found]
    if added:
        changes.append(f'adds {", ".join(added)}')
    if removed:
        changes.append(f'removes {", ".join(removed)}')
    kept = [parameter for parameter in found if parameter in expected]
    if kept != [parameter for parameter in expected if parameter in found]:
        changes.append(f'changes the order of {", ".join(kept)}')
    return changes


def _wifi_differences(name, method):
    """What `_join_wifi` relies on that core's JOIN_WIFI, served by `method`, does not give."""
    found = []
    parameters = tuple(inspect.signature(method).parameters)
    if parameters != WIFI_PARAMETERS:
        found.append(
            f'{JOIN_WIFI} ({name}) takes ({", ".join(parameters)}), not ({", ".join(WIFI_PARAMETERS)}): core '
            f'{" and ".join(_parameter_changes(WIFI_PARAMETERS, parameters))}, and the layer serves the route with '
            f'the parameters it knows')
    return found + wifi.core_differences()


def _differences():
    """What core registers that ROUTES does not expect, and what ROUTES expects that core does not give.

    :return: one line per difference
    """
    controllers, differences = _core_controllers()
    served = {}
    for controller in controllers:
        for name, addresses in _endpoints(controller):
            for address in addresses:
                served.setdefault(address, name)
                if controller.__name__ in IN_PLACE and address in ROUTES and ROUTES[address].fate != STOCK:
                    differences.append(f'{address} is served by {controller.__name__}, which the layer does not '
                                       f'extend: it can only be served as core serves it')
            takes_the_action = ACTION_PARAMETER in inspect.signature(vars(controller)[name]).parameters
            if DEVICE_ACTION in addresses and not takes_the_action:
                differences.append(
                    f'{DEVICE_ACTION} ({name}) does not take the action of a device in `{ACTION_PARAMETER}`: '
                    f'{", ".join(SETTING_ACTIONS)} are not locked and {SCREEN_ACTION} takes any address')
            if JOIN_WIFI in addresses:
                differences += _wifi_differences(name, vars(controller)[name])
    for address, name in sorted(served.items()):
        if address not in ROUTES:
            differences.append(f'{address} ({name}) is not listed: it answers "not found"')
        elif name != ROUTES[address].method:
            expected, fate = ROUTES[address][:2]
            differences.append(f'{address} is served by {name}, not by {expected}: it stays {fate}')
    on_a_board = seams.core('tools.system').IS_RPI
    differences += [
        f'{address} ({route.method}, {route.fate}) is not a route of core'
        for address, route in sorted(ROUTES.items())
        if address not in served and (on_a_board or not route.linux_only)
    ]
    return differences


@seams.register
class CoreRoutes(seams.Seam):
    number = 13
    target = 'routes of the controllers of iot_drivers; database routes of web'
    feature = ('the routes of the box module of core and the database addresses of web are those the layer '
               'lists, each closed, locked or kept from other web sites as listed; one it does not list answers '
               '"not found"; a setting is changed for no page of another web site; of the device route, the '
               'choices the box keeps for a keyboard device are locked, and the screen takes an address that is '
               'no page of the server of the box or of the box from an unlocked request only, and so is whatever a '
               'page of another web site asks of the screen, and restarting the box; the Wi-Fi route takes the '
               'parameters of core')

    def check(self):
        differences = _differences()
        if differences:
            raise seams.SeamError('; '.join(differences))

    def apply(self):
        """Nothing is left to do: the controllers that settle the routes exist since this file was loaded."""


def _lock_all():
    locks = []
    for controller in _core_controllers()[0]:
        try:
            if controller.__name__ in IN_PLACE:
                _lock_in_place(controller)
                continue
            found = _lock(controller)
        except Exception as error:  # a failing seam or file costs that one only
            _logger.critical(
                'Viindoo layer integrity: the routes of %s could be neither closed nor locked.',
                controller.__name__, exc_info=True)
            seams.report_problem(f'routes of {controller.__name__}', f'{type(error).__name__}: {error}')
            continue
        if found:
            locks.append(found)
    return locks


# Odoo finds a controller through the class it inherits from, which does not keep it alive: this list does.
LOCKS = _lock_all()
seams.apply(only=(CoreRoutes.number,))
