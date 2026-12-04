"""What an installer reaches at the address of the box: the Viindoo page, its log page and the page of its screen.

The routes stay core's addresses, so that whatever already calls them gets the
Viindoo answer. The version and update routes answer for the Viindoo release of
the box instead of core's own update. The box-wide log level "debug" is not
offered: with it, core's log sender keeps the box service from stopping, and the
box hangs at its next restart.
"""
import functools
import logging
import socket
import traceback
from pathlib import Path

import jinja2

from odoo import http
from odoo.http import request

from odoo.addons.iot_drivers.controllers import homepage
from odoo.addons.viin_hw_drivers import lock, log_levels, page_use, selftest, update

_logger = logging.getLogger(__name__)

MODULE = Path(__file__).resolve().parents[1]
STATIC_URL = f'/{MODULE.name}/static/'
# The page application and its stylesheet; the page shows the self-test on its own while the application is absent.
APP = 'src/app/main.js'
SCREEN_APP = 'src/app/status.js'
STYLESHEET = 'src/app/css/viindoo.css'
# The icon of the tab: browsers ask for it at /favicon.ico, and the pages of the box declare it by its static address.
ICON = 'img/icon.png'
ICON_TYPE = 'image/png'
ICON_MAX_AGE = 86400
LEVEL_NOT_OFFERED = {'status': 'refused', 'reason': 'level_not_offered'}
BOX_ERROR = {'status': 'failed', 'reason': 'box_error'}
NO_STORE = [('Cache-Control', 'no-store')]

# What every page of the application carries in itself, ahead of the application: it shows what happened when a
# script of the page does not load (see the file).
START_GUARD = (MODULE / 'views' / 'start_guard.js').read_text(encoding='utf-8')

_templates = jinja2.Environment(loader=jinja2.FileSystemLoader(str(MODULE / 'views')), autoescape=True)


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
            if request.dispatcher.routing_type != 'http':
                return dict(BOX_ERROR)
            return request.make_json_response(BOX_ERROR, headers=NO_STORE, status=500)

    return contained


def _static(path):
    """The address of a static file of the module.

    :return: the address, or '' when the box does not have the file
    """
    return STATIC_URL + path if (MODULE / 'static' / path).is_file() else ''


def _page(template, **values):
    html = _templates.get_template(template).render(start_guard=START_GUARD, **values)
    return request.make_response(html, headers=[('Content-Type', 'text/html; charset=utf-8'), *NO_STORE])


def version_info(software):
    """What the version route answers.

    Core's three keys keep their meaning for the release of the box: the box
    software is up to date when no release is offered, the image when no
    release asks for a newer one.

    :param software: an `update.status()`
    :return: the answer of the route
    """
    last = software['last_check'] or {}
    offered = software['offered'] or {}
    return {
        'status': 'success',
        'odooIsUpToDate': not offered,
        'imageIsUpToDate': last.get('state') != update.NEEDS_NEW_IMAGE,
        'currentCommitHash': software['running']['odoo_commit'],
        'release': software['release'],
        'offered': offered.get('release', ''),
        'update_state': selftest.update_state(software),
        'update': software,
    }


class BoxPage(homepage.IotBoxOwlHomePage):

    @http.route()
    def index(self):
        return _page(
            'index.html', app=_static(APP), stylesheet=_static(STYLESHEET), box_name=socket.gethostname())

    @http.route()
    def logs_page(self):
        return _page('logs.html', box_name=socket.gethostname())

    @http.route()
    def status_page(self):
        """The page the screen of the box shows when no till uses it."""
        return _page('status.html', app=_static(SCREEN_APP), stylesheet=_static(STYLESHEET))

    @http.route()
    def get_iot_logs(self):
        """The log page reads it regularly while shown: each read is a use of the box page, noted by `page_use`."""
        page_use.note(request.httprequest)
        return super().get_iot_logs()

    @http.route('/iot_drivers/version_info', type='http', auth='none', save_session=False)
    @_contained
    @lock.refusing_other_sites
    def viindoo_version_info(self, check='1'):
        """The release the box runs and whether one is offered.

        The look for a release ends in the background: `update.busy` says it is under way.

        :param check: '0' answers from the last look; any other value starts a look now
        """
        software = update.status() if check == '0' else update.check_now()
        return request.make_json_response(version_info(software), headers=NO_STORE)

    @http.route('/iot_drivers/update_git_tree', type='jsonrpc', auth='none', methods=['POST'], save_session=False)
    @_contained
    @lock.protected
    def viindoo_update(self):
        """Look for a release and apply the one found: the box restarts into it. It changes what the box runs."""
        return {'status': 'started', 'update': update.apply_now()}

    @http.route()
    def update_log_level(self, name, value):
        box_logger = log_levels.box_logger()
        if name == box_logger and value in log_levels.BOX_LEVELS_NOT_OFFERED:
            _logger.warning('A box-wide log level that the box does not offer was refused')
            return dict(LEVEL_NOT_OFFERED)
        answer = super().update_log_level(name, value)
        if name == box_logger:
            # The web server logs every request under `werkzeug`, which the dialog offers no level for: it follows
            # the box-wide level as it follows the box software's.
            self._update_logger_level('werkzeug', value, homepage.AVAILABLE_LOG_LEVELS)
        return answer


class BoxIcon(http.Controller):

    @http.route('/favicon.ico', type='http', auth='none', methods=['GET'], save_session=False)
    def favicon(self):
        """The icon of the tab, for the browsers that ask for it at the root of the site, whatever the page."""
        path = MODULE / 'static' / ICON
        try:
            content = path.read_bytes()
        except OSError:
            return request.not_found()
        return request.make_response(
            content, headers=[('Content-Type', ICON_TYPE), ('Cache-Control', f'public, max-age={ICON_MAX_AGE}')])
