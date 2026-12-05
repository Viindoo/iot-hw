"""The gate: how the layer takes its place before the box software starts.

The box loads this module first. `start` imports core while the threads core
starts on import are held, puts the layer in place, then lets them run. Run as a
program - `python3 boot.py --config <configuration file of the box>` - this file
checks the seams against the core that configuration names, and starts nothing.
"""
import argparse
import importlib
import importlib.machinery
import importlib.util
import logging
import os
import pkgutil
import sys

# Nothing but the standard library is imported up here: run as a program, this
# file trims the import path before any other library is loaded.
_logger = logging.getLogger(__name__)

PACKAGE = 'odoo.addons.viin_hw_drivers'
CORE = 'odoo.addons.iot_drivers'
# The seam declared by the file that closes and locks the routes of core, and the file that declares it.
CORE_ROUTES_SEAM = 13
ROUTES_FILE = 'controllers.routes'
# Two threads that import the USB package at once (the device thread of core and the receipt printer module of
# core) can each be handed a half-loaded module and both lose it: imported once before core's threads run, it is whole.
USB_LIBRARY = 'usb.core'


def _part(name):
    return importlib.import_module(f'{PACKAGE}.{name}')


def start():
    """Put the layer in place and let core start; a failure is logged and the box starts anyway."""
    problems = []
    try:
        _reset_if_asked()
    except Exception as error:  # the box starts whatever a step of the layer raises
        _logger.critical(
            'Viindoo layer integrity: the reset file of the card could not be looked for, or not honoured',
            exc_info=True)
        problems.append(('reset file', f'{type(error).__name__}: {error}'))
    try:
        _start(problems)
    except Exception as error:  # the box starts whatever a step of the layer raises
        _logger.critical('Viindoo layer integrity: the layer could not be put in place', exc_info=True)
        _report_unfinished(error)


def _report_unfinished(error):
    """Record in the state of the layer that the gate did not run to its end."""
    try:
        _part('seams').report_problem('gate', f'{type(error).__name__}: {error}')
    except Exception:  # the box starts whatever a step of the layer raises
        _logger.critical('Viindoo layer integrity: the state of the layer cannot be recorded', exc_info=True)


def _reset_if_asked():
    pairing = _part('pairing')
    marker = pairing.reset_file()
    if marker is None:
        return
    # Core, when it is loaded already, has read its configuration: only its own helpers can make it read again.
    pairing.reset(sys.modules.get(f'{CORE}.tools.helpers') or _part('configuration'), marker)
    _logger.warning(
        'Viindoo layer: %s was found on the card; this box forgot its server, its lock and the certificates '
        'it trusted', marker.name)


def _start(problems):
    seams = _part('seams')
    for source, message in problems:
        seams.report_problem(source, message)
    _guarded(seams, ROUTES_FILE, _expect_routes, seams)
    _guarded(seams, 'real-time limit', _lift_real_time_limit)
    gate = _thread_gate(seams)
    in_order = CORE not in sys.modules
    if in_order and gate:
        gate.open()
    withheld = released = ()
    try:
        if in_order:
            _guarded(seams, 'core', importlib.import_module, CORE)
            seams.load()
            seams.apply()
        else:
            seams.load()
            seams.refuse_load_order()
            _logger.critical(
                'Viindoo layer integrity: %s was loaded before the layer, so the layer changes nothing in it. '
                'Put viin_hw_drivers first in server_wide_modules.', CORE)
        _load_files(seams)
        _guarded(seams, 'USB library', _import_usb_library)
        _guarded(seams, 'page use', lambda: _part('page_use').begin())
        _guarded(seams, 'address log', lambda: _part('address_log').begin())
        _guarded(seams, 'box certificate', _keep_certificate,
                 restart_web_server=not in_order or _core_leaves_web_server())
    finally:
        if gate:
            gate.close()
            withheld = list(gate.withheld)
            released = gate.release()
    seams.mark_in_place()
    by_state = {}
    for seam in seams.integrity()['seams']:
        by_state.setdefault(seam['state'], []).append(seam['number'])
    _logger.info(
        'Viindoo layer in place: seams %s; threads held, then started: %s; threads never started: %s',
        by_state, [_thread_label(thread) for thread in released], [_thread_label(thread) for thread in withheld])


def _lift_real_time_limit():
    """Have core end no thread of the box service for its age.

    Core answers a thread past the limit by restarting the whole service, the tills' devices with it, and an
    idle connection is such a thread; the layer closes those itself. The value is set at every start, so a box
    updated in place has it without a change to its configuration file.
    """
    import odoo

    odoo.tools.config['limit_time_real'] = 0


def _thread_gate(seams):
    """The gate that holds the threads of core.

    :return: the gate, or ``None`` (and a problem of the layer) when its file cannot be loaded
    """
    try:
        return _part('seams.startup').gate
    except Exception as error:  # the box starts whatever a step of the layer raises
        _logger.critical(
            'Viindoo layer integrity: the threads of core cannot be held; they start before the layer is in place.',
            exc_info=True)
        seams.report_problem('gate', f'{type(error).__name__}: {error}')
        return None


def _expect_routes(seams):
    """Count the layer as incomplete until the file that closes and locks the routes of core has been loaded.

    Without it every route of core is served as core serves it, on a box that has a server too.
    """
    seams.expect(
        CORE_ROUTES_SEAM, ROUTES_FILE.replace('.', '/') + '.py',
        'not loaded: no route of the box software is closed or locked on this box')


def _thread_label(thread):
    return f'{type(thread).__module__}.{type(thread).__qualname__}({thread.name})'


def _guarded(seams, source, step, *args, **kwargs):
    """Run one step of the start; what fails is logged and recorded, and the start goes on."""
    try:
        step(*args, **kwargs)
    except Exception as error:  # the box starts whatever a step of the layer raises
        _logger.critical('Viindoo layer integrity: %s failed; the box starts without it.', source, exc_info=True)
        seams.report_problem(source, f'{type(error).__name__}: {error}')


def _load_files(seams):
    """Import every service file and controller file the layer holds, each on its own.

    A file that cannot be loaded costs what it provides and nothing else. A thread a file starts on import
    runs when those of core do, as the gate still holds them.
    """
    names = [found.name for found in pkgutil.iter_modules(sys.modules[PACKAGE].__path__)
             if not found.ispkg and found.name != 'boot']
    _guarded(seams, 'controllers', lambda: names.extend(
        f'controllers.{found.name}' for found in pkgutil.iter_modules(_part('controllers').__path__)))
    # Odoo gives the last word on a route to the controller defined last: no other file may open what the routes file
    # closes.
    for name in [*sorted(set(names) - {ROUTES_FILE}), ROUTES_FILE]:
        _guarded(seams, f'{name.replace(".", "/")}.py', _part, name)


def _import_usb_library():
    """Import the USB library whole, before the threads of core run; a box without it starts as core does."""
    try:
        importlib.import_module(USB_LIBRARY)
    except ModuleNotFoundError:
        _logger.warning('Viindoo layer: the USB library %s is not installed; core finds no USB device', USB_LIBRARY)


def _core_leaves_web_server():
    """Whether core starts no web server on this machine: it starts one on a box only."""
    system = sys.modules.get(f'{CORE}.tools.system')
    return bool(system and system.IS_TEST)


def _keep_certificate(restart_web_server):
    trust = _part('trust')
    try:
        if restart_web_server:
            trust.refresh_box_certificate()
        else:
            # Core restarts the web server as its first act, once its threads are let go; on a machine that is not a
            # box it does not, and the layer does.
            trust.ensure_box_certificate()
    finally:
        trust.CertificateKeeper(after_core_starts_web_server=not restart_web_server).start()


def _layer_without_start():
    """Make the files of the layer importable without running the file that starts it."""
    spec = importlib.machinery.ModuleSpec(PACKAGE, None, is_package=True)
    spec.submodule_search_locations = [os.path.dirname(os.path.abspath(__file__))]
    sys.modules[PACKAGE] = importlib.util.module_from_spec(spec)


def check(arguments=None):
    """Check every seam against the core of a configuration, start nothing, and return the exit code.

    A seam applied only once core has loaded its device handlers is checked against what is on the disk and
    printed as deferred.

    :param arguments: command-line arguments; ``None`` reads ``sys.argv``
    :return: 0 when every seam holds, 1 when a seam does not or a part of the layer is not loaded, 2 when core
        cannot be imported
    :rtype: int
    """
    parser = argparse.ArgumentParser(
        description='Check that the box software still has every symbol the Viindoo layer relies on.')
    parser.add_argument('-c', '--config', required=True, help='configuration file of the box (odoo.conf)')
    options = parser.parse_args(arguments)

    import odoo.tools

    odoo.tools.config.parse_config(['--config', options.config])
    _layer_without_start()
    seams = _part('seams')
    gate = _part('seams.startup').gate
    gate.open()
    try:
        try:
            importlib.import_module(CORE)
        except Exception as error:  # any failure to import core is reported as exit code 2
            print(f'{CORE} cannot be imported: {type(error).__name__}: {error}')  # noqa: T201
            return 2
        seams.load()
        _guarded(seams, ROUTES_FILE, _part, ROUTES_FILE)
        results = seams.check()
    finally:
        gate.close()
    for seam, reason in results:
        note = f': {reason} - off: {seam.feature}' if reason else ''
        if seam.after and not reason:
            note = f' - {seams.DEFERRED}: seam {seam.after} applies it once core has loaded its device handlers'
        print(f'seam {seam.number:>2}  {"FAILED" if reason else "ok":<6}  {seam.target}{note}')  # noqa: T201
    problems = seams.integrity()['problems']
    for problem in problems:
        print(f'FAILED   {problem["source"]}: {problem["message"]}')  # noqa: T201
    return int(bool(problems or any(reason for _seam, reason in results)))


if __name__ == '__main__':
    # The directory of this file must not answer the imports of the libraries the box runs on.
    sys.path[:] = [entry for entry in sys.path
                   if os.path.abspath(entry or os.curdir) != os.path.dirname(os.path.abspath(__file__))]
    sys.exit(check())
