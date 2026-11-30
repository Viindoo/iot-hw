{
    'name': 'Viindoo IoT Hardware Drivers',
    'category': 'IoT',
    'sequence': 6,
    'author': 'Viindoo',
    'website': 'https://viindoo.com',
    'summary': 'Starts the hardware services of a Viindoo IoT Box, connects it to its server and gives it its page',
    'description': """
Viindoo IoT Hardware Drivers
============================

This module runs on a Viindoo IoT Box, never in a database. The box loads it
before its hardware modules, so that they start under the control of Viindoo:

* the box software contacts the server of the box and the place where Viindoo
  publishes the box software, and no online service of another vendor;
* each box has a web certificate and a key of its own;
* a box is connected to its server with a one-time pairing code, over a
  connection it verifies whenever the address of the server is https;
* the box obeys the commands its server sends it for its devices and no other
  message of the server;
* once a box is connected, changing its settings - its server, its network, its
  log levels or its certificate, what a keyboard device is used as and its
  layout, restarting the box, changing what its screen shows and opening shell
  access - asks for the settings code that the administrators read on the box
  record in Viindoo;
* connected or not, a box refuses a change of its settings that a browser marks
  as asked by a page of another web site;
* whoever reaches the box on its network sees its page and its log, in English
  and in Vietnamese, and its screen shows where the box is connected and how to
  open its page; the box serves no database management and no route that
  replaces its software from elsewhere than Viindoo.

Editions Supported
==================

1. Community Edition
2. Viindoo Cloud

""",
    # The box serves the static files of a module that cannot be installed only when its manifest declares assets.
    'assets': {
        'viin_hw_drivers.assets': [
            'viin_hw_drivers/static/src/**/*',
            'viin_hw_drivers/static/img/**/*',
        ],
    },
    'installable': False,
    'license': 'OPL-1',
}
