"""The log levels the box page offers, which are those of core but for the one the box does not run at."""
from .seams import core

# The box-wide level "debug" is not offered: with it, core's log sender keeps the box service from stopping, and the
# box hangs at its next restart.
BOX_LEVELS_NOT_OFFERED = ('debug',)


def _homepage():
    return core('controllers.homepage')


def box_logger():
    """The name under which core's log-level route sets the level of the whole box."""
    return f'{_homepage().IOT_LOGGING_PREFIX}root'


def offered():
    """The levels the log-level dialog may offer, per kind of logger that core's log-level route sets.

    `root` is the whole box, `odoo` the box software, `interface` and `driver` each handler file of that kind;
    `parent` means "same as the box".
    """
    homepage = _homepage()
    return {
        'root': [level for level in homepage.AVAILABLE_LOG_LEVELS if level not in BOX_LEVELS_NOT_OFFERED],
        'odoo': list(homepage.AVAILABLE_LOG_LEVELS),
        'interface': list(homepage.AVAILABLE_LOG_LEVELS_WITH_PARENT),
        'driver': list(homepage.AVAILABLE_LOG_LEVELS_WITH_PARENT),
    }
