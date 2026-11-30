"""Seams of the events a device sends: the readings the box confirms to its server, and what the box tells its
server of the commands the server gave it.

When a page of the server reads a device with a value-request token and asks for confirmation, the box sends the
value it is about to hand to the browser to its own server first. Of every other event, the server hears only
those that end one of its own commands.
"""
import ast
import functools
import inspect
from pathlib import Path

from odoo.tools.misc import file_path

from .. import attestation, commands, pairing
from . import CORE, FunctionSeam, PartsSeam, SeamError, core, register
from .handlers import HandlerFiles, not_loaded

ACTION_ROUTE = 'controllers.driver'
EVENT_MANAGER = f'{CORE}.event_manager'
PRINTER_MODULE = f'{CORE}.iot_handlers.drivers.printer_driver_L'
PRINTER_HANDLER = 'iot_drivers/iot_handlers/drivers/printer_driver_L.py'


def _constants(code):
    """Every constant of `code`, those grouped in tuples included."""
    found, pending = set(), list(code.co_consts)
    while pending:
        constant = pending.pop()
        if isinstance(constant, tuple):
            pending.extend(constant)
        elif isinstance(constant, str):
            found.add(constant)
    return found


class _DeviceChanged(FunctionSeam):
    module = EVENT_MANAGER
    name = 'EventManager.device_changed'
    parameters = ('self', 'device', 'data')
    # Core builds the event from the device's data and the data of the action under way, then keeps it and
    # wakes the pages that wait: what the layer adds is read, and sent, before that happens.
    uses = frozenset({'data', 'device_identifier', 'request', 'params', 'events', 'append', 'sessions', 'set',
                      'send_to_controller'})
    keys = frozenset({'data'})

    def check(self):
        super().check()
        original = inspect.unwrap(self._resolve()[2])
        missing = sorted(self.uses - set(original.__code__.co_names))
        missing += sorted(self.keys - _constants(original.__code__))
        if missing:
            raise SeamError('does not build and hand out its event as the layer expects: %s' % ', '.join(missing))
        if 'request' not in original.__globals__:
            raise SeamError(f'{self.module} does not hold the request under way')

    def replacement(self, original):
        request = original.__globals__['request']

        def device_changed(event_manager, device, data=None):
            # What core takes as the data of the event when the caller gives none.
            asked = data or (request.params.get('data', {}) if request else {})
            # One copy of the device's data: the value told to the server is the value the page gets, even when
            # the driver changes its data while the server is answered.
            reading = attestation.seen(device)
            try:
                attestation.confirm(reading, asked)
            finally:
                released = original(event_manager, reading, data)
            return released

        return device_changed


class _SendToController(FunctionSeam):
    module = EVENT_MANAGER
    name = 'send_to_controller'
    parameters = ('params', 'method', 'server_url')

    def replacement(self, original):
        def send_to_controller(params, method='send_websocket', server_url=None):
            answered = commands.answer(params)
            if answered is not None:
                return original(answered, method)
            return None

        return send_to_controller


@register
class ConfirmedReadings(PartsSeam):
    number = 9
    target = f'{EVENT_MANAGER}.EventManager.device_changed and send_to_controller'
    feature = ('the box tells its server the value of each reading the server asked it for, before the page gets '
               'it, and tells it how each of its commands ended; no other event of a device is sent to the server; '
               'each event names the start of the box service it comes from')

    DEVICE_CHANGED = 'EventManager.device_changed'
    SEND = 'send_to_controller'
    parts = (DEVICE_CHANGED, SEND)

    def __init__(self):
        self._seams = {self.DEVICE_CHANGED: _DeviceChanged(), self.SEND: _SendToController()}

    def check_part(self, part):
        self._seams[part].check()
        if part == self.DEVICE_CHANGED:
            try:
                action = core(ACTION_ROUTE).DriverController.action
            except (KeyError, AttributeError):
                raise SeamError(f'{CORE}.{ACTION_ROUTE}.DriverController.action does not exist') from None
            if 'data' not in inspect.signature(action).parameters:
                raise SeamError('the action route does not take the data of the action as `data`')

    def apply_part(self, part):
        self._seams[part].apply()
        # Only a box whose events are confirmed may say so when it pairs.
        if part == self.DEVICE_CHANGED:
            pairing.declare_confirms_readings()


def _command_of_the_job(original):
    """`_check_job_status`, whose events answer the command that printed the job, not the last one the printer took."""
    @functools.wraps(original)
    def _check_job_status(driver, job_id):
        command = driver.job_action_ids.get(job_id)
        with commands.ending(command):
            return original(driver, job_id)

    return _check_job_status


@register
class PrintConfirmation(PartsSeam):
    number = 27
    target = f'PrinterDriver._check_job_status in {PRINTER_MODULE}'
    feature = ('the status of a print job told to the server answers the command of that job, not the last '
               'command the printer was given')
    after = HandlerFiles.number
    parts = ('_check_job_status',)

    def check_part(self, part):
        try:
            source = Path(file_path(PRINTER_HANDLER)).read_text(encoding='utf-8')
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError) as error:
            raise SeamError(f'{PRINTER_HANDLER} cannot be read ({type(error).__name__})') from None
        methods = {node.name: [argument.arg for argument in node.args.args]
                   for cls in tree.body if isinstance(cls, ast.ClassDef) and cls.name == 'PrinterDriver'
                   for node in cls.body if isinstance(node, ast.FunctionDef)}
        if methods.get('_check_job_status') != ['self', 'job_id']:
            raise SeamError('PrinterDriver._check_job_status(self, job_id) does not exist')
        if 'job_action_ids' not in source:
            raise SeamError('PrinterDriver does not keep the command of each job in job_action_ids')

    def apply_part(self, part):
        drivers = [driver for driver in core('main').drivers if driver.__module__ == PRINTER_MODULE]
        if not drivers:
            raise not_loaded('its printer driver')
        for driver in drivers:
            function = vars(driver)['_check_job_status']
            if not getattr(function, 'viin_job_command', False):
                wrapped = _command_of_the_job(function)
                wrapped.viin_job_command = True
                driver._check_job_status = wrapped
