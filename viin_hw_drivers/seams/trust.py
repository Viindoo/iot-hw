"""Seams of trust: what core sends to the server of the box goes over a verified connection.

Core calls its server with `requests` and `websocket-client`, whatever module it does it from. One hook on each
library, scoped by the address it is asked for: the certificates the installer trusted for the server reach the
connections to that server, and vouch for no other host.
"""
import inspect
import logging
import sys

import requests

from .. import trust
from . import CORE, FunctionSeam, SeamError, register

_logger = logging.getLogger(__name__)

LIVE_CHANNEL = f'{CORE}.websocket_client'


def _web_address(url):
    """The http address of a websocket address, which is how a certificate is trusted for a server."""
    text = str(url or '')
    return 'http' + text[2:] if text.startswith(('ws://', 'wss://')) else text


@register
class ServerAuthorities(FunctionSeam):
    number = 10
    module = 'websocket'
    name = 'WebSocketApp.run_forever'
    feature = ('a server whose certificate the installer trusted gets its live channel, hence its printing; '
               'that certificate vouches for no other host')

    def check(self):
        owner, _attribute, function = self._resolve()
        try:
            parameters = inspect.signature(function).parameters
        except (TypeError, ValueError):
            raise SeamError(f'{self.target} is not a function') from None
        if 'sslopt' not in parameters or 'self' not in parameters:
            raise SeamError('run_forever takes no sslopt: the live channel cannot be verified by the layer')
        client = sys.modules.get(LIVE_CHANNEL)
        runner = getattr(inspect.unwrap(getattr(client, 'WebsocketClient', None)), 'run', None)
        if runner is None or 'run_forever' not in inspect.unwrap(runner).__code__.co_names:
            raise SeamError('WebsocketClient.run does not connect through run_forever')

    def replacement(self, original):
        def run_forever(app, *arguments, **options):
            if not options.get('sslopt') and not arguments[:1]:
                try:
                    options['sslopt'] = {'ca_certs': trust.authorities_for(_web_address(app.url))}
                except Exception:  # public authorities still verify the connection
                    # Core reads no certificate where it catches no error: the public authorities still verify
                    # every connection, and refuse the server whose certificate the installer trusted.
                    _logger.exception(
                        'The certificates trusted for the server cannot be used: public certificates only')
            return original(app, *arguments, **options)

        return run_forever


@register
class VerifiedServerCalls(FunctionSeam):
    number = 12
    module = 'requests'
    name = 'Session.send'
    parameters = ('self', 'request', 'kwargs')
    feature = ('core sends the credential of the box, and the results of its prints, to an https server over a '
               'verified connection only, redirections included')

    def replacement(self, original):
        def send(session, request, **options):
            try:
                options['verify'] = trust.authorities_for(request.url)
            except Exception as error:  # the connection fails as core expects of an unreachable server
                # The kind of failure core's log sender expects from a server it cannot reach, and reports sparingly.
                raise requests.exceptions.ConnectionError(
                    'the certificates trusted for the server cannot be used') from error
            return original(session, request, **options)

        return send
