# Software box

The software box runs the real code of a Viindoo IoT Box - the box modules of Odoo Community
(`iot_drivers`) and, loaded before them, the Viindoo layer of this repository - in a container on a Linux x86
workstation. No Raspberry Pi is needed: the container reproduces the file layout of a box and
does not pretend to be a board, so core takes it for a test server. Core then loads no handler file
of its own and starts no web server; the layer loads the simulated devices below and the web server
of the box page.

It is a development tool. Nothing in this directory is installed on a customer's box.

Never start the box code on a bare workstation instead: it runs system commands through `sudo`
(it restarts the web server, sets the password of a user, changes the Wi-Fi) on the machine it
runs on.

## What you need

- Docker, usable by your user.
- A git repository of core whose checked-out branch, or the branch `SOFTBOX_BRANCH` names,
  ends at the commit to run. A full clone, a shallow clone and a bare repository all work; a
  linked work tree does not, because its repository is not inside it. The software box only
  reads this repository, and every start prints the core commit it runs.

## Commands

All commands are `softbox.sh` in this directory. `SOFTBOX_CORE` is the path of the core
repository; `softbox.sh help` lists every parameter.

| Goal | Command |
|---|---|
| Build the image | `SOFTBOX_CORE=/path/to/core ./softbox.sh build` |
| Start the box | `SOFTBOX_CORE=/path/to/core ./softbox.sh start` |
| Read its output | `./softbox.sh logs --follow` |
| Run a command in the running box | `./softbox.sh exec curl -s http://127.0.0.1:8069/iot_drivers/ping` |
| Switch the box off and on, keeping what it stored | `./softbox.sh restart` |
| Stop the box and remove its container | `./softbox.sh stop` |
| Run the whole box suite | `SOFTBOX_CORE=/path/to/core ./softbox.sh suite` |
| Run one test method | `SOFTBOX_CORE=/path/to/core ./softbox.sh suite test_pairing.TestRefusals.test_code_the_server_does_not_know_is_refused_as_invalid_code` |
| Run one command in the box layout | `SOFTBOX_CORE=/path/to/core ./softbox.sh run python3 -c "import odoo"` |
| Check the seams of the layer against the core the configuration names, starting nothing | `SOFTBOX_CORE=/path/to/core ./softbox.sh run python3 /home/pi/iot-hw/viin_hw_drivers/boot.py --config /home/pi/odoo.conf` |
| Remove the image | `./softbox.sh rmi` |

`suite` and `run` each use a container of their own, removed when the command ends, and return
the exit code of the command: zero when the suite passed. `rmi` leaves the Debian base image
and the build cache of docker, which other images may share.

The image is built once. It has to be rebuilt only when a file of this directory changes or
when core changes the package lists of its box image (`packages.txt` and `requirements.txt` of
`addons/iot_box_image/configuration`). An edit in the layer or a new core
commit needs no rebuild: both trees are read when a container starts, so the next `start`,
`suite` or `run` uses them.

## Core alone, or the layer first

`SOFTBOX_MODULES=layer` (the default) writes the configuration of a Viindoo box:

    addons_path = /home/pi/odoo/addons,/home/pi/iot-hw
    server_wide_modules = viin_hw_drivers,iot_drivers,web

In this mode the container also runs `box/system/apply.sh` of the layer, as the installer of the
image does, so the system files of the layer are in place: the web server configuration that takes
the place of `conf.d/iot.conf` of core and the blocks under `/etc/nginx/viindoo/` (including
`name.conf.template`, which installing a public name needs), `rc.local`, the service files, the
roll-back guard and the box-down page. It runs after the files of core and refuses what it refuses
on a box: if it fails, the container does not start. The container runs no init system, so the
installed units are files only.

Before the system files of the layer, the container lays out what the image of core leaves for them
to deal with: the `rc.local` and the web server configuration of core, the removal of the default
site of the web server, and the SSH certificate authority that the image script of core trusts (a
`TrustedUserCAKeys` line in `/etc/ssh/sshd_config` and `/etc/ssh/ca.pub`). That is why
`./softbox.sh run bash /home/pi/iot-hw/box/build/check_release.sh image /` tells whether a box laid
out like an image keeps nothing a Viindoo box must not. The simulated devices of the software box itself are
not a finding there: the check leaves them alone where the file `/var/lib/softbox/laid-out` says it is a software
box, and refuses them anywhere else.

`SOFTBOX_MODULES=core` keeps the configuration core ships, without the layer. Core alone calls
hosts that a Viindoo box must never reach, so this mode runs without a network only.

## The box suite

`suite` runs `python3 -m unittest` as the box user (`odoo`), in `viin_hw_drivers/tests` of the layer,
with core importable. Without arguments it discovers every `test*.py` there; arguments are
passed on, so a module, a class, a method or any option of unittest can be given. A run in
which no test ran fails, so a mistyped selection cannot pass for a verdict.

The test files are loaded as top-level modules: `test_pairing`, not
`viin_hw_drivers.tests.test_pairing`. Nothing is imported or started before them, so a test
decides itself when the configuration is parsed and when the box modules are loaded. A helper
shared by several test files is imported by its plain name (`import common`).

Nothing of core is replaced for the suite: a test that loads the box modules gets the real
threads of core, which restart the web server and talk to the print server of the container.

## Simulated devices

The devices that core can only find on real hardware are replaced by handler files in
`iot_handlers/`. They are built on the `Driver` and `Interface` classes of core and answer
through its event manager, so every part of the box above the hardware runs unchanged.

| Device | Identifier | How to use it, inside the container |
|---|---|---|
| Scale | `simulated_scale` | write the weight in kilograms to `/var/lib/softbox/scale-weight` |
| Barcode scanner | `simulated_scanner` | append one line per scan to `/var/lib/softbox/scanner-scans` |

    ./softbox.sh exec sh -c 'echo 1.250 > /var/lib/softbox/scale-weight'
    ./softbox.sh exec sh -c 'echo 8934567890123 >> /var/lib/softbox/scanner-scans'

A device is plugged in for as long as its file exists: delete the file to unplug it, create it
again to plug it back.

Core loads no handler file of its own where it is not on a Raspberry Pi (it takes the machine for a
test server), so the simulated devices and the printers below are the only devices of the software box. `SOFTBOX_HANDLERS`
says where the container copies the handler files:

- `layer` - into `viin_hw_drivers/iot_handlers/` of the layer copy, which the layer loads after
  the handlers of core. This is the default when the layer is loaded, and it gives the box its
  simulated devices. Handlers that a server sends to the box do not replace them.
- `core` - into the handler directory of the core copy, which core loads itself. This is the
  default for core alone. With the layer loaded it gives the same devices, but handlers that a
  server sends to the box replace this directory.
- `none` - nowhere.

The printers are core's own: `SimulatedPrinterInterface.py` loads the printer files of core (its driver and its
interface), which core loads on a board only, and the box service starts the interface. The container runs a real
print server with three raw queues, which that interface finds like any other queue:

| Queue | Kind core gives it |
|---|---|
| `softbox_socket_office` | office printer |
| `softbox_socket_zpl` | label printer |
| `softbox_socket_tm-m30` | receipt printer |

Core lists a queue it did not name itself only when its name says how the printer is reached, which
is why each name holds the word `socket`.

Every job ends, byte for byte, in `/var/lib/softbox/prints/<queue>-job-<number>`.

## What is not simulated

- Screens and the browser on them. The box reports the screen core gives a box without a
  monitor.
- Wi-Fi and the access point of the box. The page of core says "Not Connected" when the
  container has no network. The tests of the Wi-Fi stand a NetworkManager and a radio in for them.
- The memory disks of `/etc`, `/var` and `/tmp`. The file system is one: `/root_bypass_ramdisks`
  leads to the same files as `/`.
- The init system. No service unit runs; the entry point does what the unit of the box
  service, the start script and the cron line of the image do. Restarting the device and
  setting the clock do not work.
- The serial number of the board. Core gives a test server the identifier `test_identifier`, whatever
  `SOFTBOX_SERIAL` (the content of the board file) says, so two software boxes cannot be paired to one
  server at the same time.
- The Raspberry Pi itself. The commands that only a board runs (`wlr-randr`, `labwc`, `hostapd`)
  are not there.
- USB, serial and Bluetooth buses, cameras, payment terminals.
- The certificate of the web server. The container generates one when it lays out the box, once
  per container, with the subject of the certificate the image ships and a key of its own.
  `restart` keeps it; `stop` and `start` make a new one.

## What the container is allowed

The containers get no privileged mode, no host device, no host network, no docker socket and
no volume. `softbox.sh` states each right next to the reason for it:

- No network unless `SOFTBOX_NETWORK` names a docker network, and never the host network:
  `softbox.sh` refuses `SOFTBOX_NETWORK=host` before it creates a container. Ports are
  published on `127.0.0.1` only, through `SOFTBOX_PUBLISH`.
- Six capabilities instead of the default set, all about users and files inside the
  container: changing user, signalling its own processes, owning and reading files.
- An empty memory file system in place of `/sys`, and no AppArmor profile: the entry point
  writes the file of the board there (`/sys/firmware/devicetree/base/serial-number`), which the
  suite reads to know it runs in the software box, and the default profile of docker forbids
  every access under `/sys/firmware`, even inside a memory file system.
- Two read-only mounts: the core repository and the layer tree. Both are copied inside the
  container, so a run writes nothing to the host, not even a bytecode cache.

Inside the container the box user has `sudo` without a password, as on a box.

One line in the output of the box comes from these limits and is expected: `sudo: unable to send
audit message` for each command core runs through sudo. The command itself runs.

## Files

| File | Role |
|---|---|
| `softbox.sh` | the commands above, and every right a container gets |
| `Dockerfile` | the image: Debian with the packages of the box image |
| `packages/` | the Debian packages left out of, and added to, the list of the box image, and the Python libraries installed in a newer version, each with its reason |
| `container/entrypoint.sh` | lays out the box inside the container, then runs the box, the suite or a command |
| `container/print-backend.sh` | writes each print job to a file |
| `container/sudoers` | `sudo` without a password for the box user |
| `iot_handlers/` | the simulated scale and scanner, and the loader of the printer files of core |
