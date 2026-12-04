#!/usr/bin/env bash
# Installs the system files of a Viindoo IoT Box: README.md beside this file says what each is for.
#
# Run as root when the box software is installed and after each of its updates. It copies what
# differs and nothing else, so running it again changes nothing. It also takes away what core's
# image trusts that a Viindoo box does not: the SSH certificate authority, and what the base system says to
# SSH logins about a user to set up. On a running system it
# restarts the Wi-Fi watch when its program or unit changed, and starts it otherwise, and has the
# SSH server read its configuration again when that changed; it starts the compositor of the screen when systemd
# gave it up, and starts and stops no other service:
# the box service restarts the web server each time it starts, and an update restarts the box
# service.
set -o errexit
set -o nounset
set -o pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly here
# /etc and /var of a box live in memory and the card is writable; the second path leads to the card under them. A card
# found mounted read-only (an image that came from an older release) is opened for the block and closed again.
readonly CARD="/ /root_bypass_ramdisks"
readonly CARD_ETC=/root_bypass_ramdisks/etc
readonly GUARD=usr/local/sbin/viin-box-guard
readonly FIRST_START=viin-box-first-start.service
readonly WIFI=viin-box-wifi.service
readonly WIFI_WATCH=viin-box-wifi-watch.service
readonly WIFI_PROGRAM=usr/local/sbin/viin-box-wifi
readonly COMPOSITOR=labwc.service
# The user the box service and the screen program run as, and the settings of that program: core's display driver
# rewrites rc.xml there, which creates a temporary file in the directory.
readonly BOX_USER=odoo
readonly SCREEN_SETTINGS=/home/odoo/.config/labwc

# Each file under this directory, as its path on the box, with its permissions.
readonly FILES="
etc/avahi/services/viindoo-iot.service 644
etc/chromium/policies/managed/viindoo-local-network.json 644
etc/nginx/conf.d/iot.conf 644
etc/nginx/viindoo/box.conf 644
etc/nginx/viindoo/name.conf.template 644
etc/rc.local 755
etc/systemd/system/odoo.service.d/viindoo.conf 644
etc/systemd/system/${FIRST_START} 644
etc/systemd/system/${WIFI} 644
etc/systemd/system/${WIFI_WATCH} 644
etc/systemd/system/labwc.service.d/viindoo.conf 644
home/odoo/.config/labwc/autostart 644
home/odoo/.config/labwc/iot-bg.png 644
usr/local/sbin/viin-box-first-start 755
${WIFI_PROGRAM} 755
${GUARD} 755
usr/share/viindoo-iot/box-down.html 644
"

closed=""
changed=0
installed=0
watch_changed=0
ssh_changed=0
owned=0

say() {
    echo "apply.sh: $*"
}

fail() {
    echo "apply.sh: $*" >&2
    exit 1
}

read_only() {
    awk -v at="$1" '$2 == at { state = ("," $4 ",") ~ /,ro,/ } END { exit !state }' /proc/mounts 2> /dev/null
}

# The card is left as it was found: whoever runs this file inside its own write window keeps it open.
open_card() {
    local point
    for point in ${CARD}; do
        if read_only "${point}"; then
            mount -o remount,rw "${point}"
            closed="${closed} ${point}"
        fi
    done
}

close_card() {
    local point
    for point in ${closed}; do
        mount -o remount,ro "${point}" || true
    done
    # Closing the card closes the directory of the print server with it, which must stay writable.
    if [ -n "${closed}" ] && mountpoint -q "${CARD_ETC}/cups"; then
        mount -o remount,rw "${CARD_ETC}/cups" || true
    fi
}

# /etc as the running system reads it and, on a box, /etc of the card.
etc_places() {
    echo /etc
    if [ -d "${CARD_ETC}" ] && [ ! "${CARD_ETC}" -ef /etc ]; then
        echo "${CARD_ETC}"
    fi
}

# The places a path of the box is written to.
places() {
    local etc
    case "$1" in
        etc/*)
            while read -r etc; do
                echo "${etc}/${1#etc/}"
            done < <(etc_places)
            ;;
        *)
            echo "/$1"
            ;;
    esac
}

# A file takes its place whole or not at all. The name it is written under first starts with a
# dot: the web server reads every other file of a directory it includes.
put() {
    local source="$1" target="$2" mode="$3" staged
    if cmp --silent "${source}" "${target}" 2> /dev/null && [ "$(stat --format %a "${target}")" = "${mode}" ]; then
        return 0
    fi
    staged="$(dirname "${target}")/.$(basename "${target}").viin-apply"
    install -D --owner root --group root --mode "${mode}" "${source}" "${staged}"
    mv --force "${staged}" "${target}"
    say "installed ${target}"
    installed=1
}

link() {
    local target="$1" name="$2"
    if [ "$(readlink "${name}" 2> /dev/null || true)" != "${target}" ]; then
        mkdir -p "$(dirname "${name}")"
        ln --symbolic --force --no-dereference "${target}" "${name}"
        say "linked ${name}"
        changed=1
    fi
}

# Core's image makes an SSH certificate authority of its own and has the SSH server trust it: whoever holds its key
# could open a shell on every box of that image. A Viindoo box trusts none, so the line that names it, whichever
# file of the SSH server holds it, and the public key of the authority go. A box without either is left as it is.
without_ssh_certificate_authority() {
    local etc="$1" file
    for file in "${etc}/ssh/sshd_config" "${etc}/ssh/sshd_config.d/"*.conf; do
        [ -f "${file}" ] || continue
        if grep --quiet --ignore-case '^[[:space:]]*TrustedUserCAKeys' "${file}"; then
            sed --in-place '/^[[:space:]]*TrustedUserCAKeys/Id' "${file}"
            say "${file} trusts no SSH certificate authority"
            ssh_changed=1
        fi
    done
    if [ -e "${etc}/ssh/ca.pub" ]; then
        rm -f -- "${etc}/ssh/ca.pub"
        say "removed ${etc}/ssh/ca.pub"
        ssh_changed=1
    fi
}

# The image of core copies the settings of the screen program as root and the installation of a layer extracts them
# as root, so they belong to root, and the screen program, which runs as the box user, cannot create the temporary
# file with which it rewrites rc.xml (the touch screen then stays mapped to the first HDMI output). They go to the box
# user, whoever owned them.
own_screen_settings() {
    if ! id -u "${BOX_USER}" > /dev/null 2>&1 || [ ! -d "${SCREEN_SETTINGS}" ]; then
        return 0
    fi
    if [ -n "$(find "${SCREEN_SETTINGS}" \( ! -user "${BOX_USER}" -o ! -group "${BOX_USER}" \) -print -quit)" ]; then
        chown -R "${BOX_USER}:${BOX_USER}" "${SCREEN_SETTINGS}"
        say "${SCREEN_SETTINGS} belongs to ${BOX_USER}"
        owned=1
    fi
}

# The base system greets an SSH login with "Please note that SSH may not work until a valid user has been set up",
# for a system on which no user was set up at its first start. A box has its users from its image, so the greeting
# is wrong on it, and every login shows it: the line of the SSH server that names the file of that text goes, whichever
# file of the SSH server holds it. A banner of anyone else's is left as it is.
without_user_setup_banner() {
    local etc="$1" file banner staged
    for file in "${etc}/ssh/sshd_config" "${etc}/ssh/sshd_config.d/"*.conf; do
        [ -f "${file}" ] || continue
        while read -r banner; do
            grep --quiet --no-messages 'valid user has been set up' "${banner}" || continue
            # The file takes its place whole or not at all, with its owner and mode; its name does not end in .conf.
            staged="${file}.viin-apply"
            if ! awk -v target="${banner}" 'tolower($1) == "banner" && NF == 2 && $2 == target { next } { print }' \
                "${file}" > "${staged}"; then
                rm -f -- "${staged}"
                fail "${file} could not be rewritten"
            fi
            chmod --reference="${file}" "${staged}"
            chown --reference="${file}" "${staged}"
            mv --force "${staged}" "${file}"
            say "${file} greets with no banner about a user to set up"
            ssh_changed=1
        done < <(awk 'tolower($1) == "banner" && NF == 2 { print $2 }' "${file}")
    done
}

[ "$(id -u)" -eq 0 ] || fail "run this file as root"

# The guard is what undoes a release that does not start: one that cannot run replaces nothing.
python3 -I "${here}/${GUARD}" --check > /dev/null || fail "the roll-back guard of this release cannot run; nothing was installed"

trap close_card EXIT
open_card

while read -r path mode; do
    [ -n "${path}" ] || continue
    [ -f "${here}/${path}" ] || fail "${path} is missing from this release"
    installed=0
    while read -r place; do
        put "${here}/${path}" "${place}" "${mode}"
    done < <(places "${path}")
    if [ "${installed}" -eq 1 ]; then
        changed=1
        case "${path}" in
            "${WIFI_PROGRAM}" | "etc/systemd/system/${WIFI_WATCH}") watch_changed=1 ;;
        esac
    fi
done <<< "${FILES}"
own_screen_settings

while read -r etc; do
    # Where the box writes the web server block of a name it was issued.
    mkdir -p "${etc}/nginx/viindoo/names"
    link "../${FIRST_START}" "${etc}/systemd/system/basic.target.wants/${FIRST_START}"
    link "../${WIFI}" "${etc}/systemd/system/multi-user.target.wants/${WIFI}"
    link "../${WIFI_WATCH}" "${etc}/systemd/system/multi-user.target.wants/${WIFI_WATCH}"
    without_ssh_certificate_authority "${etc}"
    without_user_setup_banner "${etc}"
done < <(etc_places)

if command -v nginx > /dev/null; then
    nginx -t -q || fail "the web server refuses its configuration"
fi
if [ -d /run/systemd/system ]; then
    if [ "${changed}" -eq 1 ]; then
        systemctl daemon-reload || true
    fi
    # The watch runs the program it started with: after an update, or a roll-back, it must run the one installed.
    # It ends the look it is in before it stops; --no-block, since the box service may be what runs this file.
    if [ "${watch_changed}" -eq 1 ]; then
        systemctl --no-block restart "${WIFI_WATCH}" || say "the Wi-Fi watch could not be restarted"
    else
        systemctl --no-block start "${WIFI_WATCH}" || say "the Wi-Fi watch could not be started"
    fi
    # A box that started with no screen under an earlier release was given up by systemd after five starts: the
    # compositor is started now that the files that keep it from stopping are in place. One that runs is not touched.
    if systemctl is-failed --quiet "${COMPOSITOR}"; then
        systemctl reset-failed "${COMPOSITOR}" || true
        systemctl --no-block start "${COMPOSITOR}" || say "the compositor could not be started"
    fi
    if [ "${ssh_changed}" -eq 1 ]; then
        systemctl --no-block try-reload-or-restart ssh.service || say "the SSH server could not read its configuration again"
    fi
fi
[ "${changed}" -eq 1 ] || [ "${ssh_changed}" -eq 1 ] || [ "${owned}" -eq 1 ] || say "nothing to change"
