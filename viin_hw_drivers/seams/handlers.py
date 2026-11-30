"""Seams of the device handlers: the handler files of the layer, the status ticket of a receipt printer, the owner
of a device, the listing of the devices of an interface and the USB keyboards and scanners of core.

Core loads its handler files from one directory, which an update of core empties of every file core does not
ship. The files of the layer stay in the layer and are loaded right after those of core.
"""
import ast
import contextlib
import functools
import importlib.util
import inspect
import json
import logging
import os
import re
import sys
import threading
from pathlib import Path

from odoo import http
from odoo.tools.func import reset_cached_properties
from odoo.tools.misc import file_path

from . import CORE, FunctionSeam, PartsSeam, Replaced, Seam, SeamError, SeamNotNeeded, core, register, report_problem
from . import apply as apply_seams

_logger = logging.getLogger(__name__)

LAYER = __name__.rsplit('.', 2)[0]
LAYER_DIRECTORY = Path(__file__).resolve().parent.parent
HANDLER_KINDS = ('interfaces', 'drivers')
CORE_HANDLERS = f'{CORE}.iot_handlers'
LAYER_HANDLERS = f'{LAYER}.iot_handlers'
PRINTER_HANDLER = 'iot_drivers/iot_handlers/drivers/printer_driver_L.py'
PRINTER_DRIVER = 'PrinterDriver'
STATUS_TICKET = '_printer_status_content'
STATUS_TICKET_SEAM = 19
PRINT_CONFIRMATION_SEAM = 27
KEYBOARD_DEVICES_SEAM = 26
PRINT_DOCUMENT_NAME_SEAM = 31
PRINTER_MODULE = f'{CORE_HANDLERS}.drivers.printer_driver_L'
_WHITESPACE = re.compile(r'\s+')
# What core's status ticket says of the box, each as the text core prints and the one a Viindoo box prints instead.
TICKET_TITLE = 'title'
STATUS_TICKET_WORDS = {
    TICKET_TITLE: ('IoT Box', 'Viindoo IoT Box'),
    'server quality': ('To Odoo server:', 'To the server:'),
    'no pairing code': ('Odoo not connected', 'The box is not connected to a server'),
    'box without a network': ('the IoT Box is correc-\ntly connected', 'the box is correctly\nconnected'),
}
MAX_ERROR = 300
# The directory the box service is given under /run before each start: in memory, kept while the box is on.
OWNERS_FILE = Path('/run/odoo/viin-device-owners.json')
MAX_OWNER = 256

_files = {'loaded': False, 'core': [], 'layer': [], 'failed': []}
_files_lock = threading.Lock()


def handler_files():
    """The handler files of this box.

    :return: ``{'loaded', 'core', 'layer', 'failed'}``; `loaded` is whether core has loaded the handlers yet,
        `core` and `layer` the files found in each tree, each as ``<interfaces or drivers>/<file name>``, `failed`
        a list of ``{'file', 'origin' (core or layer), 'error'}`` for those that could not be loaded
    :rtype: dict
    """
    with _files_lock:
        return {
            'loaded': _files['loaded'],
            'core': list(_files['core']),
            'layer': list(_files['layer']),
            'failed': [dict(failure) for failure in _files['failed']],
        }


def _describe(error):
    return f'{type(error).__name__}: {error}'[:MAX_ERROR]


def _core_files(kind):
    """The files core loads from its handler directory `kind` on this machine, as core lists them."""
    directory = file_path(f'iot_drivers/iot_handlers/{kind}')
    return sorted(core('tools.helpers').get_handlers_files_to_load(directory)), Path(directory)


def _layer_files(kind):
    """The handler files of the layer, which carry no operating system in their names."""
    directory = LAYER_DIRECTORY / 'iot_handlers' / kind
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.glob('*.py') if not path.name.startswith('_'))


class _FailedFiles(logging.Handler):
    """Collects the handler files core says it could not load: core logs each, and keeps none."""

    def __init__(self, names):
        super().__init__(logging.ERROR)
        self._names = names
        self._thread = threading.get_ident()
        self.failed = {}

    def emit(self, record):
        if record.thread != self._thread or not record.exc_info or not isinstance(record.args, tuple):
            return
        for argument in record.args:
            if isinstance(argument, str) and argument in self._names:
                self.failed[argument] = _describe(record.exc_info[1])


def _load_layer_file(kind, path):
    name = f'{LAYER_HANDLERS}.{kind}.{path.stem}'
    # A handler file that another one imported is loaded already, and must not register its devices twice.
    if name in sys.modules:
        return
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:  # cleans up, then raises again
        del sys.modules[name]
        raise


class SkippedHandler(Exception):
    """Raised by a handler file of the layer that has nothing to do on this machine: it is not an error."""


def _load_layer_files():
    for kind in HANDLER_KINDS:
        for path in _layer_files(kind):
            listed = f'{kind}/{path.name}'
            try:
                _load_layer_file(kind, path)
            except SkippedHandler:
                _logger.info('The handler file %s of the Viindoo layer is not needed on this machine', listed)
                continue
            except Exception as error:  # a failing seam or file costs that one only
                with _files_lock:
                    _files['layer'].append(listed)
                _logger.exception('Unable to load the handler file %s of the Viindoo layer', listed)
                with _files_lock:
                    _files['failed'].append({'file': listed, 'origin': 'layer', 'error': _describe(error)})
            else:
                with _files_lock:
                    _files['layer'].append(listed)


def _after_core_files(failed):
    with _files_lock:
        _files.update(loaded=True, core=[], layer=[], failed=[])
    for kind in HANDLER_KINDS:
        names, _directory = _core_files(kind)
        with _files_lock:
            _files['core'].extend(f'{kind}/{name}' for name in names)
            _files['failed'].extend(
                {'file': f'{kind}/{name}', 'origin': 'core', 'error': failed[name]} for name in names if name in failed)


def _step(what, step, *arguments):
    """Run one thing the layer does once core has loaded its handler files; what fails costs that thing only."""
    try:
        step(*arguments)
    except Exception as error:  # a failing seam or file costs that one only
        _logger.critical(
            'Viindoo layer integrity: %s failed once the device handlers were loaded.', what, exc_info=True)
        report_problem(what, _describe(error))


@register
class HandlerFiles(FunctionSeam):
    number = 4
    module = f'{CORE}.tools.helpers'
    name = 'load_iot_handlers'
    parameters = ()
    feature = ('the box loads the device handlers of the Viindoo layer, and knows which handler files could not '
               'be loaded')

    def check(self):
        super().check()
        helpers, _attribute, loader = self._resolve()
        if not isinstance(getattr(helpers, '_logger', None), logging.Logger):
            raise SeamError(f'{self.module} has no logger to say which files it could not load')
        used = set(inspect.unwrap(loader).__code__.co_names)
        if not {'get_handlers_files_to_load', 'exec_module', 'exception'} <= used:
            raise SeamError('does not list its files with get_handlers_files_to_load, or does not log those it '
                            'cannot load')
        try:
            listed = tuple(inspect.signature(helpers.get_handlers_files_to_load).parameters)
        except (AttributeError, TypeError, ValueError):
            raise SeamError(f'{self.module}.get_handlers_files_to_load does not exist') from None
        if len(listed) != 1:
            raise SeamError(f'{self.module}.get_handlers_files_to_load does not take one directory')

    def replacement(self, original):
        def load_iot_handlers():
            helpers = core('tools.helpers')
            names = set()
            with contextlib.suppress(Exception):
                names = {name for kind in HANDLER_KINDS for name in _core_files(kind)[0]}
            watch = _FailedFiles(names)
            helpers._logger.addHandler(watch)
            try:
                original()
            finally:
                helpers._logger.removeHandler(watch)
            _step('the list of handler files', _after_core_files, watch.failed)
            _step('the handler files of the layer', _load_layer_files)
            # The printer driver and the keyboard driver of core exist at this point.
            apply_seams(only=(
                STATUS_TICKET_SEAM, KEYBOARD_DEVICES_SEAM, PRINT_CONFIRMATION_SEAM, PRINT_DOCUMENT_NAME_SEAM))
            # Odoo routes the controllers of the handler files only once its routing is built again.
            _step('the routes of the handler files', reset_cached_properties, http.root)

        return load_iot_handlers


def not_loaded(what):
    """The error of a seam about a driver class core did not load.

    A machine that is not a box loads none of the handler files of core: that is no failure of the seam.
    """
    if core('tools.system').IS_TEST:
        return SeamNotNeeded(f'core loads no handler file on this machine, so it did not load {what}')
    return SeamError(f'core did not load {what}')


def _printer_driver(tree):
    return next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == PRINTER_DRIVER), None)


def _status_ticket_texts(tree):
    """The texts of the status ticket function of the printer handler `tree`.

    :return: the texts, or ``None`` when the handler has no such function
    """
    driver = _printer_driver(tree)
    for member in driver.body if driver else ():
        if isinstance(member, ast.FunctionDef) and member.name == STATUS_TICKET:
            if [argument.arg for argument in member.args.args] != ['self']:
                return None
            return [constant.value.decode('ascii', 'replace') if isinstance(constant.value, bytes)
                    else constant.value for constant in ast.walk(member)
                    if isinstance(constant, ast.Constant) and isinstance(constant.value, (str, bytes))]
    return None


def _viindoo_ticket(original, words):
    """`_printer_status_content` with the words of a Viindoo box in place of `words`.

    :return: the title and the body of the ticket, as bytes
    """
    def _printer_status_content(driver):
        title, body = original(driver)
        for part, (core_words, layer_words) in list(words.items()):
            if part == TICKET_TITLE:
                title = title.replace(core_words.encode(), layer_words.encode(), 1)
            else:
                body = body.replace(core_words.encode(), layer_words.encode(), 1)
        return title, body

    _printer_status_content.viin_ticket_words = words
    return _printer_status_content


@register
class StatusTicket(PartsSeam):
    number = STATUS_TICKET_SEAM
    target = f'{PRINTER_DRIVER}.{STATUS_TICKET} in {CORE_HANDLERS}.drivers.printer_driver_L'
    feature = 'the status ticket of a printer names the box a Viindoo IoT Box'
    after = HandlerFiles.number
    parts = tuple(STATUS_TICKET_WORDS)

    def __init__(self):
        self._words = {}

    def check_part(self, part):
        try:
            texts = _status_ticket_texts(ast.parse(Path(file_path(PRINTER_HANDLER)).read_bytes()))
        except (OSError, SyntaxError, ValueError) as error:
            raise SeamError(f'{PRINTER_HANDLER} cannot be read ({type(error).__name__})') from None
        if texts is None:
            raise SeamError(f'{PRINTER_HANDLER} has no {PRINTER_DRIVER}.{STATUS_TICKET}(self)')
        core_words = STATUS_TICKET_WORDS[part][0]
        if not any(core_words in text for text in texts):
            raise SeamError(f'{PRINTER_DRIVER}.{STATUS_TICKET} does not print {core_words!r}')

    def apply_part(self, part):
        drivers = [
            driver for driver in core('main').drivers
            if driver.__module__ == f'{CORE_HANDLERS}.drivers.printer_driver_L' and driver.__name__ == PRINTER_DRIVER]
        if not drivers:
            raise not_loaded('its printer driver')
        for driver in drivers:
            function = vars(driver)[STATUS_TICKET]
            if getattr(function, 'viin_ticket_words', None) is not self._words:
                setattr(driver, STATUS_TICKET, functools.wraps(function)(_viindoo_ticket(function, self._words)))
        self._words[part] = STATUS_TICKET_WORDS[part]


def _document_names(tree):
    """What the printer driver of `tree`, the handler file, gives as the name of each document it starts.

    :return: one item for each call of `startDocument`: the name when it is written in the call, ``None`` when it is
        not (a variable, a computation)
    """
    driver = _printer_driver(tree)
    names = []
    for call in ast.walk(driver) if driver else ():
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'startDocument':
            name = call.args[2] if len(call.args) > 2 else None
            names.append(name.value if isinstance(name, ast.Constant) and isinstance(name.value, str) else None)
    return names


def _calls_connection(tree):
    """Whether the printer driver of `tree` opens its connection to the print server with the name `Connection`."""
    driver = _printer_driver(tree)
    return any(isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'Connection'
               for call in ast.walk(driver)) if driver else False


def _connection_naming_documents_without_spaces(connection):
    """A `connection` class that starts each document under a name with no whitespace in it."""
    class Connection(connection):
        viin_document_names = True

        def startDocument(self, printer, job_id, document_name, document_format, last_document):  # noqa: N802
            if isinstance(document_name, str):
                document_name = _WHITESPACE.sub('-', document_name.strip())
            return super().startDocument(printer, job_id, document_name, document_format, last_document)

    Connection.__name__ = connection.__name__
    Connection.__qualname__ = connection.__qualname__
    return Connection


@register
class PrintDocumentName(PartsSeam):
    """The print server of Debian 12 in its version 2.4.2-3+deb12u10 ends when it starts a document whose name holds
    a space, and core names every document it prints "Odoo print job".

    The seam is no longer needed once core names its documents without whitespace: it then reports itself as not
    needed and replaces nothing. Remove it, its tests and its row in the design (B1) at that time.
    """

    number = PRINT_DOCUMENT_NAME_SEAM
    target = f'Connection of the printer driver, its startDocument, in {PRINTER_MODULE}'
    feature = 'a print reaches the printer whatever name core gives its document: the print server keeps running'
    after = HandlerFiles.number
    parts = ('startDocument',)

    def check_part(self, part):
        try:
            tree = ast.parse(Path(file_path(PRINTER_HANDLER)).read_bytes())
        except (OSError, SyntaxError, ValueError) as error:
            raise SeamError(f'{PRINTER_HANDLER} cannot be read ({type(error).__name__})') from None
        names = _document_names(tree)
        if not names:
            raise SeamNotNeeded(f'{PRINTER_DRIVER} starts no document through the print server')
        if all(name is not None and not _WHITESPACE.search(name) for name in names):
            raise SeamNotNeeded(f'{PRINTER_DRIVER} names its documents without whitespace')
        if not _calls_connection(tree):
            raise SeamError(f'{PRINTER_DRIVER} does not open its connection with `Connection()`')

    def apply_part(self, part):
        drivers = [
            driver for driver in core('main').drivers
            if driver.__module__ == PRINTER_MODULE and driver.__name__ == PRINTER_DRIVER]
        if not drivers:
            raise not_loaded('its printer driver')
        for driver in drivers:
            # Core keeps the file it loads out of `sys.modules`: its names are those of the functions it defines.
            names = inspect.unwrap(vars(driver)['__init__']).__globals__
            connection = names.get('Connection')
            if connection is None:
                raise SeamError(f'{PRINTER_MODULE} has no `Connection`')
            if not getattr(connection, 'viin_document_names', False):
                names['Connection'] = _connection_naming_documents_without_spaces(connection)


class _Owners:
    """The session that last took each device, kept where a restart of the box service finds it again."""

    def __init__(self):
        self._lock = threading.Lock()
        self._known = None
        self._reported = False

    def _load(self):
        if self._known is None:
            try:
                stored = json.loads(OWNERS_FILE.read_text())
            except (OSError, ValueError):
                stored = {}
            self._known = {
                device: owner for device, owner in (stored.items() if isinstance(stored, dict) else ())
                if isinstance(owner, str) and 0 < len(owner) <= MAX_OWNER}
        return self._known

    def _store(self):
        temporary = OWNERS_FILE.with_name(f'{OWNERS_FILE.name}.new')
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as file:
                json.dump(self._known, file)
            os.replace(temporary, OWNERS_FILE)
        except OSError as error:
            if not self._reported:
                self._reported = True
                _logger.warning(
                    'The owners of the devices cannot be kept in %s (%s): after a restart of the box service a '
                    'device is given back to nobody', OWNERS_FILE, type(error).__name__)
                report_problem('device owners', _describe(error))

    def of(self, device):
        with self._lock:
            return self._load().get(device)

    def remember(self, device, owner):
        with self._lock:
            known = self._load()
            if not isinstance(owner, str) or not 0 < len(owner) <= MAX_OWNER:
                owner = None
            if known.get(device) == owner:
                return
            if owner is None:
                del known[device]
            else:
                known[device] = owner
            self._store()


_owners = _Owners()


def device_owner(identifier):
    """The session that last took the device `identifier`.

    :return: the session, or ``None`` when none did since the box was switched on
    """
    return _owners.of(identifier)


def _give_owner_back(original):
    def initialise(driver, identifier, device):
        original(driver, identifier, device)
        try:
            owner = _owners.of(identifier)
            if owner is not None:
                driver.data['owner'] = owner
        except Exception:  # the failure is recorded; it must not stop the box
            _logger.exception('The owner of the device %s could not be given back', identifier)

    return initialise


def _remember_owner(original):
    def action(controller, *arguments, **parameters):
        try:
            return original(controller, *arguments, **parameters)
        finally:
            # Core names the caller the owner of the device before it runs, or refuses, the action.
            try:
                session, identifier = (
                    parameters.get(name, arguments[position] if position < len(arguments) else None)
                    for position, name in enumerate(('session_id', 'device_identifier')))
                if isinstance(identifier, str) and identifier in core('main').iot_devices:
                    _owners.remember(identifier, session)
            except Exception:  # the failure is recorded; it must not stop the box
                _logger.exception('The owner of a device could not be remembered')

    return action


class _Wrapped(FunctionSeam):

    def __init__(self, module, name, parameters, wrap):
        super().__init__()
        self.module = module
        self.name = name
        self.parameters = parameters
        self._wrap = wrap

    def replacement(self, original):
        return self._wrap(original)


@register
class DeviceOwner(PartsSeam):
    number = 15
    target = f'{CORE}.driver.Driver.__init__ and {CORE}.controllers.driver.DriverController.action'
    feature = 'after a restart of the box service a device is given back to the station that used it'

    def __init__(self):
        self._wrapped = {wrapped.name: wrapped for wrapped in (
            _Wrapped(f'{CORE}.driver', 'Driver.__init__', ('self', 'identifier', 'device'), _give_owner_back),
            _Wrapped(
                f'{CORE}.controllers.driver', 'DriverController.action',
                ('self', 'session_id', 'device_identifier', 'data'), _remember_owner),
        )}

    @property
    def parts(self):
        return tuple(self._wrapped)

    def check_part(self, part):
        self._wrapped[part].check()

    def apply_part(self, part):
        self._wrapped[part].apply()


KEYBOARD_HANDLER = 'iot_drivers/iot_handlers/drivers/keyboard_usb_driver_L.py'
KEYBOARD_DRIVER = 'KeyboardUSBDriver'
# How core's keyboard driver opens the display it translates keys through. The layer opens it the same way, ahead of
# core, so that both mean the same display; the seam check pins both values in core's file.
DISPLAY_AUTHORITY = '/run/lightdm/pi/xauthority'
DISPLAY_NAME = ':0.0'
MAX_FAILURES = 256

_failures = set()
_failures_lock = threading.Lock()


class DisplayNotReady(Exception):
    """The display a USB keyboard or scanner reads its keys through does not exist yet."""


def _log_failure(interface, identifier, error):
    """Log the first failure of a device of an interface, per kind of error, in full: the next looks repeat it.

    The wait for the display is not a failure: it is said once at info level, with no traceback.
    """
    key = (type(interface).__name__, str(identifier), type(error).__name__)
    with _failures_lock:
        first = key not in _failures
        if first:
            if len(_failures) >= MAX_FAILURES:
                _failures.clear()
            _failures.add(key)
    if isinstance(error, DisplayNotReady):
        # A display that is not up yet is the expected wait of a box that starts before X: no fault to read.
        _logger.log(logging.INFO if first else logging.DEBUG,
                    'The device %s of the interface %s waits for the display', key[1], key[0])
    elif first:
        _logger.warning(
            'The device %s of the interface %s cannot be started (%s); it is tried again at each look, and this kind '
            'of failure of this device is logged in full once', key[1], key[0], key[2], exc_info=error)
    else:
        _logger.debug('The device %s of the interface %s cannot be started again (%s)', key[1], key[0], key[2])


def _forget_failures(interface, identifier):
    with _failures_lock:
        for key in [key for key in _failures if key[:2] == (type(interface).__name__, str(identifier))]:
            _failures.discard(key)


def _add_device_that_tries_again(original):
    def add_device(interface, identifier, device):
        try:
            result = original(interface, identifier, device)
        except Exception as error:  # a driver may raise any error: the device is tried again at the next look
            # Left out of what the interface holds as detected: the next look finds it new.
            _log_failure(interface, identifier, error)
            interface._detected_devices.discard(identifier)
            return None
        _forget_failures(interface, identifier)
        return result

    add_device.viin_tries_again = True
    return add_device


def _remove_device_that_may_fail(original):
    def remove_device(interface, identifier):
        try:
            return original(interface, identifier)
        except Exception as error:  # a driver may raise any error: the device is tried again at the next look
            _log_failure(interface, identifier, error)
            return None

    remove_device.viin_tries_again = True
    return remove_device


@register
class DeviceListing(PartsSeam):
    number = 25
    target = f'{CORE}.interface.Interface.add_device and remove_device'
    feature = ('a device whose driver cannot start is tried again at each look, a device that cannot be '
               'disconnected is reported, and the other devices of the interface are listed')

    def __init__(self):
        self._wrapped = {
            'Interface.add_device': Replaced(
                f'{CORE}.interface', 'Interface.add_device', ('self', 'identifier', 'device'),
                _add_device_that_tries_again),
            'Interface.remove_device': Replaced(
                f'{CORE}.interface', 'Interface.remove_device', ('self', 'identifier'),
                _remove_device_that_may_fail),
        }

    @property
    def parts(self):
        return tuple(self._wrapped)

    def check_part(self, part):
        self._wrapped[part].check()
        interface = self._wrapped[part]._resolve()[0]
        update = getattr(interface, 'update_iot_devices', None)
        used = set(inspect.unwrap(update).__code__.co_names) if update else set()
        if not {'_detected_devices', part.rpartition('.')[2]} <= used:
            raise SeamError(f'update_iot_devices does not keep its detected devices before it calls {part}')

    def apply_part(self, part):
        self._wrapped[part].apply()


def _keyboard_tree():
    try:
        return ast.parse(Path(file_path(KEYBOARD_HANDLER)).read_bytes())
    except (OSError, SyntaxError, ValueError) as error:
        raise SeamError(f'{KEYBOARD_HANDLER} cannot be read ({type(error).__name__})') from None


def _keyboard_class(tree):
    return next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == KEYBOARD_DRIVER), None)


def _assigned_names(body):
    return {
        target.id for member in body if isinstance(member, ast.Assign) for target in member.targets
        if isinstance(target, ast.Name)}


def _stores_display(node):
    """Whether `node` is the assignment target `KeyboardUSBDriver.display`."""
    if not (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)):
        return False
    return node.attr == 'display' and isinstance(node.value, ast.Name) and node.value.id == KEYBOARD_DRIVER


def _open_display(driver_class, xlib):
    """Keep on `driver_class` the display core keeps there, opened as core opens it.

    :raises DisplayNotReady: when no display opens
    """
    if getattr(driver_class, 'display', 0):
        return
    os.environ['XAUTHORITY'] = DISPLAY_AUTHORITY
    display = xlib.XOpenDisplay(bytes(DISPLAY_NAME, 'utf-8'))
    if not display:
        raise DisplayNotReady('no display is open yet: the box tries again at its next look')
    driver_class.display = display


def _with_display_and_own_input_devices(original, driver_class):
    def init(driver, identifier, device):
        _open_display(driver_class, original.__globals__['xlib'])
        # Core keeps the input devices of every driver in one list that is never emptied: a driver made after its
        # device was plugged back would walk the device that was unplugged.
        driver.input_devices = []
        original(driver, identifier, device)

    init.viin_own_input_devices = True
    return init


@register
class KeyboardDevices(Seam):
    number = KEYBOARD_DEVICES_SEAM
    target = f'{KEYBOARD_DRIVER}.__init__ in {CORE_HANDLERS}.drivers.keyboard_usb_driver_L'
    feature = ('a USB keyboard or scanner is listed once the display exists, and a device plugged back reads its own '
               'input devices only')
    after = HandlerFiles.number

    def check(self):
        tree = _keyboard_tree()
        driver = _keyboard_class(tree)
        if driver is None:
            raise SeamError(f'{KEYBOARD_HANDLER} has no {KEYBOARD_DRIVER}')
        constructors = [
            member for member in driver.body if isinstance(member, ast.FunctionDef) and member.name == '__init__']
        if len(constructors) != 1 or [argument.arg for argument in constructors[0].args.args] != [
                'self', 'identifier', 'device']:
            raise SeamError(f'{KEYBOARD_DRIVER}.__init__ does not take (self, identifier, device)')
        if 'input_devices' not in _assigned_names(driver.body):
            raise SeamError(f'{KEYBOARD_DRIVER} does not keep its input devices in input_devices')
        if 'xlib' not in _assigned_names(tree.body):
            raise SeamError(f'{KEYBOARD_HANDLER} has no xlib')
        constants = {node.value for node in ast.walk(constructors[0]) if isinstance(node, ast.Constant)}
        opened = any(isinstance(node, ast.Attribute) and node.attr == 'XOpenDisplay' for node in ast.walk(tree))
        kept = any(_stores_display(node) for node in ast.walk(tree))
        if not (opened and kept and {DISPLAY_AUTHORITY, DISPLAY_NAME} <= constants):
            raise SeamError(f'{KEYBOARD_DRIVER} does not open its display as the layer does: XOpenDisplay of '
                            f'{DISPLAY_NAME} with {DISPLAY_AUTHORITY}, kept in {KEYBOARD_DRIVER}.display')

    def apply(self):
        module = f'{CORE_HANDLERS}.drivers.keyboard_usb_driver_L'
        drivers = [
            driver for driver in core('main').drivers
            if driver.__module__ == module and driver.__name__ == KEYBOARD_DRIVER]
        if not drivers:
            raise not_loaded('its keyboard driver')
        for driver in drivers:
            function = vars(driver)['__init__']
            if not getattr(function, 'viin_own_input_devices', False):
                driver.__init__ = functools.wraps(function)(_with_display_and_own_input_devices(function, driver))
