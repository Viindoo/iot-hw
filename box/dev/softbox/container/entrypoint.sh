#!/usr/bin/env bash
# Entry point of the software box. It lays out the files a box has, starts the services
# a box runs beside its own, then runs one of:
#   box              the box service, as the service unit of the image starts it
#   suite [ARG...]   the box suite of the layer, through "python3 -m unittest"
#   run COMMAND...   one command
# The last two run as the box user and their exit code is the exit code of the container.
set -o errexit
set -o nounset
set -o pipefail

readonly CORE_REMOTE=/mnt/core
readonly LAYER_SOURCE=/mnt/layer
readonly CORE_DIR=/home/pi/odoo
readonly LAYER_DIR=/home/pi/iot-hw
readonly CONF=/home/pi/odoo.conf
readonly BOX_IMAGE=addons/iot_box_image
readonly OVERLAY="${BOX_IMAGE}/overwrite_after_init"
readonly STATE_DIR=/var/lib/softbox
readonly LAID_OUT="${STATE_DIR}/laid-out"
readonly SERIAL_FILE=/sys/firmware/devicetree/base/serial-number
readonly LAYER_FIRST_MODULES=viin_hw_drivers,iot_drivers,web
# Core lists a print queue it did not name itself only when the name says how the printer is reached.
readonly PRINT_QUEUES="softbox_socket_office softbox_socket_zpl softbox_socket_tm-m30"
readonly AS_BOX_USER=(setpriv --reuid=odoo --regid=odoo --init-groups env HOME=/home/pi USER=odoo LOGNAME=odoo)

SOFTBOX_MODULES="${SOFTBOX_MODULES:-layer}"
SOFTBOX_HANDLERS="${SOFTBOX_HANDLERS:-${SOFTBOX_MODULES}}"
SOFTBOX_SERIAL="${SOFTBOX_SERIAL:-10000000c0ffee01}"

# unittest reports success when it ran no test at all, which a mistyped selection would turn
# into a verdict; the runner answers that case with a failure.
readonly SUITE_RUNNER='
import sys
import unittest

program = unittest.main(module=None, argv=["python3 -m unittest", *sys.argv[1:]], exit=False)
if not program.result.testsRun:
    sys.exit("softbox: no test ran")
sys.exit(not program.result.wasSuccessful())
'

fail() {
    echo "softbox: $*" >&2
    exit 1
}

core_git() {
    "${AS_BOX_USER[@]}" git -C "${CORE_DIR}" "$@"
}

layer_git() {
    "${AS_BOX_USER[@]}" git -C "${LAYER_DIR}" "$@"
}

# Core reads the board serial only on a Raspberry Pi kernel, so the container reports `test_identifier`; the file is
# laid out because the suite checks for it. Core also reads the link state for its page. Both live under
# /sys, which holds no board here: the container gets an empty memory file system there.
lay_out_board() {
    if ! { mkdir -p "$(dirname "${SERIAL_FILE}")" 2> /dev/null \
            && printf '%s\0' "${SOFTBOX_SERIAL}" > "${SERIAL_FILE}" 2> /dev/null; }; then
        fail "cannot write ${SERIAL_FILE}: the container needs a memory file system on /sys" \
             "and must not run under the default AppArmor profile (softbox.sh sets both)"
    fi
    ip -o link show | awk '{
        name = $2; sub(/[@:].*/, "", name)
        for (field = 3; field < NF; field++) if ($field == "state") print name, tolower($(field + 1))
    }' | while read -r name state; do
        mkdir -p "/sys/class/net/${name}"
        echo "${state}" > "/sys/class/net/${name}/operstate"
    done
}

# The paths of core a box keeps are the ones of the installer library of the layer, read from it here and not
# spelled a second time. It is read in a subshell: the library defines names this script defines as well.
core_sparse_paths() {
    (
        # shellcheck source=box/install/lib.sh
        source "${LAYER_SOURCE}/box/install/lib.sh"
        printf '%s\n' "${CORE_SPARSE_PATHS}"
    )
}

# The clone, the sparse paths and the two steps after it are the ones of the image scripts of core.
clone_core() {
    [ -n "${SOFTBOX_CORE_BRANCH:-}" ] || fail "SOFTBOX_CORE_BRANCH is not set"
    "${AS_BOX_USER[@]}" git clone --quiet --branch "${SOFTBOX_CORE_BRANCH}" --no-local --no-checkout --depth 1 \
        "${CORE_REMOTE}" "${CORE_DIR}" \
        || fail "cannot clone branch ${SOFTBOX_CORE_BRANCH} of the core repository mounted on ${CORE_REMOTE}"
    core_git config core.sparsecheckout true
    core_sparse_paths \
        | "${AS_BOX_USER[@]}" tee "${CORE_DIR}/.git/info/sparse-checkout" > /dev/null
    core_git read-tree -mu HEAD
    cp "${CORE_DIR}/${BOX_IMAGE}/configuration/odoo.conf" "${CONF}"
}

# The files the image copies over the system, limited to the services the software box runs and to the files
# the layer takes the place of: the start-up script and the web server configuration.
lay_out_system() {
    local certificate_name
    core_git archive HEAD \
        "${OVERLAY}/etc/cups" "${OVERLAY}/etc/nginx" "${OVERLAY}/etc/rc.local" "${OVERLAY}/var/www" \
        | tar --extract --directory / --strip-components 3 --no-same-owner --no-overwrite-dir
    # The image script of core removes the default site of the web server: its own configuration is in conf.d.
    rm -f /etc/nginx/sites-enabled/default

    # The image ships a certificate whose private key is public. The software box keeps its
    # subject, by which core tells it from a real one, and generates a key of its own.
    certificate_name="$(core_git show "HEAD:${OVERLAY}/etc/ssl/certs/nginx-cert.crt" \
        | openssl x509 -noout -subject -nameopt multiline | sed -n 's/^ *commonName *= *//p')"
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=${certificate_name}" \
        -keyout /etc/ssl/private/nginx-cert.key -out /etc/ssl/certs/nginx-cert.crt 2> /dev/null

    mkdir -p /var/run/odoo
    chown odoo:odoo /var/run/odoo
}

# The software box is an image of the oldest version its release accepts.
write_image_version() {
    python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["min_image"])' \
        "${LAYER_DIR}/box-release.json" > /var/odoo/iotbox_version \
        || fail "the release pointer of the layer names no image version"
}

# The image trusts the SSH certificate authority that core's image script makes, by the line that script appends
# to the configuration of the SSH server. The software box runs no SSH server; it holds the same two files, with
# the line as the script of core writes it, so that the layer takes out of them what it takes out of an image.
lay_out_ssh_certificate_authority() {
    local line
    line="$(core_git show "HEAD:${BOX_IMAGE}/overwrite_before_init/etc/init_image.sh" \
        | sed -n 's/^echo \(TrustedUserCAKeys [^ ]*\) *>>.*/\1/p')"
    [ -n "${line}" ] || return 0
    mkdir -p /etc/ssh
    printf 'Port 22\n%s\n' "${line}" > /etc/ssh/sshd_config
    echo "# the public key of the certificate authority of an image" > /etc/ssh/ca.pub
}

# Core serves the log of the box from /var/log/odoo/odoo-server.log on a board, and from odoo.log in the parent of its
# working directory on any other machine, which is what the container is for it. The log file is made, and linked at
# that place from each directory the box, the suite and a command run in.
link_log_file_for_core() {
    local directory
    install --owner odoo --group odoo --mode 0644 /dev/null /var/log/odoo/odoo-server.log
    for directory in / /home "${LAYER_DIR}/viin_hw_drivers"; do
        ln --symbolic --force /var/log/odoo/odoo-server.log "${directory}/odoo.log"
    done
}

# The layer becomes a repository of its own inside the container: the tree on the host is
# mounted read-only and may be a work tree whose repository is not reachable from here.
copy_layer() {
    [ -d "${LAYER_SOURCE}" ] || fail "no layer tree is mounted on ${LAYER_SOURCE}"
    mkdir -p "${LAYER_DIR}"
    rsync --recursive --links --perms --times --exclude=/.git --exclude=__pycache__ \
        "${LAYER_SOURCE}/" "${LAYER_DIR}/"
    chown -R odoo:odoo "${LAYER_DIR}"
    layer_git init --quiet --initial-branch "${SOFTBOX_CORE_BRANCH}"
    layer_git add --all
    layer_git -c user.name=softbox -c user.email=softbox@localhost \
        commit --quiet --allow-empty --message "Layer tree copied into the software box"
}

configure_modules() {
    case "${SOFTBOX_MODULES}" in
        core) ;;
        layer)
            # The configuration of core has a single section at this point, so appended lines belong to it.
            sed -i '/^server_wide_modules/d' "${CONF}"
            printf 'addons_path = %s\nserver_wide_modules = %s\n' \
                "${CORE_DIR}/addons,${LAYER_DIR}" "${LAYER_FIRST_MODULES}" >> "${CONF}"
            ;;
        *) fail "SOFTBOX_MODULES must be layer or core, not ${SOFTBOX_MODULES}" ;;
    esac
    chown odoo:odoo "${CONF}"
}

# The system files of the layer, laid out by the installer script of the image. It runs after the
# files of core, as in the image, and stops at the first thing it refuses. Nothing is skipped for the
# container: the card is not read-only here, no unit is started, and the installer reloads the
# init system only when one runs.
lay_out_layer_system() {
    local installer="${LAYER_DIR}/box/system/apply.sh"
    [ -f "${installer}" ] || fail "the layer has no system file installer: ${installer} is missing"
    bash "${installer}" || fail "the system file installer of the layer failed"
}

install_simulated_handlers() {
    local repository handlers
    case "${SOFTBOX_HANDLERS}" in
        none) return ;;
        core) repository="${CORE_DIR}"; handlers=addons/iot_drivers/iot_handlers ;;
        layer) repository="${LAYER_DIR}"; handlers=viin_hw_drivers/iot_handlers ;;
        *) fail "SOFTBOX_HANDLERS must be layer, core or none, not ${SOFTBOX_HANDLERS}" ;;
    esac
    mkdir -p "${repository}/${handlers}/interfaces" "${repository}/${handlers}/drivers"
    cp --recursive /usr/share/softbox/iot_handlers/. "${repository}/${handlers}/"
    chown -R odoo:odoo "${repository}/${handlers}"
    (cd /usr/share/softbox/iot_handlers && find . -type f -printf "/${handlers}/%P\n") \
        | "${AS_BOX_USER[@]}" tee --append "${repository}/.git/info/exclude" > /dev/null

    echo "0.000" > "${STATE_DIR}/scale-weight"
    : > "${STATE_DIR}/scanner-scans"
    chown odoo:odoo "${STATE_DIR}/scale-weight" "${STATE_DIR}/scanner-scans"
}

# The printer handlers of core need the print server and the system message bus when they are loaded.
start_services() {
    local waited=0 queue message
    # What the services of a container that is started again left behind would keep them from starting.
    rm -f /run/dbus/pid /run/nginx.pid /run/cups/cups.sock /var/run/odoo/odoo.pid
    mkdir -p /run/dbus
    dbus-uuidgen --ensure
    dbus-daemon --system --fork
    cupsd
    until [ -S /run/cups/cups.sock ]; do
        waited=$((waited + 1))
        [ "${waited}" -le 30 ] || fail "the print server did not start"
        sleep 1
    done
    for queue in ${PRINT_QUEUES}; do
        message="$(lpadmin -p "${queue}" -E -v "softbox:/${queue}" -D "Simulated printer of the software box" 2>&1)" \
            || fail "cannot create the print queue ${queue}: ${message}"
    done
}

# The service unit of the image: the box user, the error stream appended to the log file,
# a new start five seconds after a failure. The loop beside it is the cron line of the image.
run_box() {
    local status service="" stopping=""
    while true; do
        rm -f /var/run/odoo/sessions/*
        sleep 60
    done &
    trap 'stopping=yes; kill "${service}" 2> /dev/null' TERM INT
    while true; do
        "${AS_BOX_USER[@]}" /usr/bin/python3 "${CORE_DIR}/odoo-bin" --config "${CONF}" \
            > /dev/null 2> >(tee --append /var/log/odoo/odoo-server.log >&2) &
        service=$!
        status=0
        wait "${service}" || status=$?
        if [ -n "${stopping}" ]; then
            wait "${service}" 2> /dev/null || true
            break
        fi
        [ "${status}" -ne 0 ] || break
        sleep 5
    done
}

run_suite() {
    local tests="${LAYER_DIR}/viin_hw_drivers/tests"
    [ -d "${tests}" ] || fail "the layer has no box suite: ${tests} is missing"
    cd "${tests}"
    exec "${AS_BOX_USER[@]}" PYTHONPATH="${CORE_DIR}" python3 -c "${SUITE_RUNNER}" "$@"
}

run_command() {
    [ $# -gt 0 ] || fail "run needs a command"
    cd /home/pi
    exec "${AS_BOX_USER[@]}" PYTHONPATH="${CORE_DIR}" "$@"
}

main() {
    local command="${1:-box}"
    [ $# -eq 0 ] || shift
    case "${command}" in
        box | suite | run) ;;
        *) fail "unknown command ${command}: use box, suite or run" ;;
    esac
    # /sys is empty again at every start; the rest is laid out once, so that starting a
    # stopped container again is the restart of a box that keeps what it stored.
    lay_out_board
    if [ ! -e "${LAID_OUT}" ]; then
        clone_core
        lay_out_system
        copy_layer
        write_image_version
        link_log_file_for_core
        lay_out_ssh_certificate_authority
        configure_modules
        [ "${SOFTBOX_MODULES}" != layer ] || lay_out_layer_system
        install_simulated_handlers
        touch "${LAID_OUT}"
    fi
    start_services
    echo "softbox: core $(core_git rev-parse HEAD), modules ${SOFTBOX_MODULES}, simulated handlers ${SOFTBOX_HANDLERS}" >&2
    case "${command}" in
        box) run_box ;;
        suite) run_suite "$@" ;;
        run) run_command "$@" ;;
    esac
}

main "$@"
