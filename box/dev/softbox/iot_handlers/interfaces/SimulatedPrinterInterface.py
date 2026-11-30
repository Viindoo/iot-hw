"""The printers of the software box: the printer handlers of core, over the print queues of the container.

Core loads no handler file where it is not on a Raspberry Pi, so the printers it lists on a box would never appear.
This file loads the files of core that make a print queue a printer - its driver and its interface - as core loads
them on a box. The queues are those of the container (`softbox_socket_office`, `softbox_socket_zpl`,
`softbox_socket_tm-m30`), each of which ends its jobs in a file; everything above them is the code of core.
"""
import importlib.util

from odoo.tools.misc import file_path

from odoo.addons.iot_drivers.tools import helpers

# The driver first: the interface of core asks for its drivers when it is created, not when it is loaded.
PRINTER_FILES = (('drivers', 'printer_driver_L'), ('interfaces', 'printer_interface_L'))

for kind, name in PRINTER_FILES:
    spec = importlib.util.spec_from_file_location(
        helpers.compute_iot_handlers_addon_name(kind, name), file_path(f'iot_drivers/iot_handlers/{kind}/{name}.py'))
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
