"""The devices of the software box, as a paired server lists them: a receipt printer, a label printer, an office
printer, a scale and a scanner."""
import common
import services_common as box

CREDENTIAL = 'suite-credential-devices'
PRINTERS = {
    box.RECEIPT_PRINTER: 'receipt_printer', box.LABEL_PRINTER: 'label_printer', box.OFFICE_PRINTER: 'office_printer'}


class TestDevicesOfTheSoftwareBox(common.BoxCase):

    def test_box_lists_its_print_queues_as_printers_of_the_kind_their_names_say(self):
        box.wait_for_devices(*PRINTERS)
        devices = common.core('main').iot_devices

        self.assertEqual({name: devices[name].device_subtype for name in PRINTERS}, PRINTERS)
        self.assertEqual({devices[name].device_type for name in PRINTERS}, {'printer'})

    def test_server_the_box_is_paired_to_is_told_of_its_printers_its_scale_and_its_scanner(self):
        box.wait_for_devices(*PRINTERS, box.SCALE, box.SCANNER)
        server = self.box_with_server(CREDENTIAL)

        # Core reports the devices it last compared: have it look at them now.
        common.core('main').manager._get_changes_to_send()
        self.report_to(server)
        reports = [request['body']['params'] for request in server.requests if request['path'] == '/iot/setup']

        reported = reports[-1]['devices']
        self.assertEqual(
            {name: reported[name]['type'] for name in (*PRINTERS, box.SCALE, box.SCANNER)},
            {**dict.fromkeys(PRINTERS, 'printer'), box.SCALE: 'scale', box.SCANNER: 'scanner'})
        self.assertEqual({name: reported[name]['subtype'] for name in PRINTERS}, PRINTERS)
