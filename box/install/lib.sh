# shellcheck shell=bash
# shellcheck disable=SC2034  # the constants are read by the scripts that source this file
# Shared by the installer scripts of this directory; sourced, never run.

readonly PUBLIC_LAYER_REPOSITORY=https://github.com/Viindoo/iot-hw.git
readonly PUBLIC_CORE_REPOSITORY=https://github.com/Viindoo/odoo.git
# The user the box service runs as: it owns the trees of the box and its configuration.
readonly BOX_USER=odoo
# The account of the base system that a person logs in with, over SSH or at a shell. Its home is the home of the
# box (BOX_HOME of the scripts that source this file), where the trees of the box live.
readonly SHELL_USER=pi
# The paths of core a box keeps checked out, as the image script of core clones them.
readonly CORE_SPARSE_PATHS="addons/web
addons/iot_base
addons/iot_box_image/configuration
addons/iot_drivers
odoo/
odoo-bin"

say() {
    echo "${SCRIPT_NAME:-install}: $*"
}

fail() {
    echo "${SCRIPT_NAME:-install}: $*" >&2
    exit 1
}

require_root() {
    [ "$(id -u)" -eq 0 ] || fail "run this file as root"
}

# Runs a command as a user, with the home of the box: the trees of the box belong to the user that works in them,
# and git refuses to work in a tree that belongs to another one.
as_user() {
    local user="$1"
    shift
    runuser -u "${user}" -- env "HOME=${BOX_HOME}" "$@"
}

as_box_user() {
    as_user "${BOX_USER}" "$@"
}

# Makes sure the home of the box can be written by the box user, whatever owned it before. The home is the one
# of the account a person logs in with, which the image script of core creates for another user than the box
# service: the box user could then create neither the trees of the box below it nor, later, the file in which the
# box software stages its state before it replaces the old one. The directory goes to the box user and stays
# open to the group of the account of the person; what is inside is left as it is.
own_box_home() {
    mkdir -p "${BOX_HOME}"
    chown "${BOX_USER}:$(id --group --name "${SHELL_USER}")" "${BOX_HOME}"
    chmod 775 "${BOX_HOME}"
}

# Hands the trees the box keeps below its home to the box user, when they exist already. Git refuses to work as
# a user in a repository that belongs to another one ("dubious ownership"), and the image script of core leaves
# its core tree in that state: it clones the tree as root and, after it handed the tree to the box user inside the
# image, copies more files over it as root, which gives the directories on the way back to root. The safety
# check of git stays as it is; the trees go to the user that works in them. A tree that is not there is left to
# be made by the box user.
own_box_trees() {
    local tree
    for tree in "$@"; do
        if [ -e "${tree}" ]; then
            chown -R "${BOX_USER}:${BOX_USER}" "${tree}"
        fi
    done
}

# Puts the core tree at one commit, the way the image script of core builds it (sparse, shallow), working as the
# user named by the fifth argument (default: the box user). An existing tree is kept and moved; a missing one is
# made. Its remote is the public repository of Viindoo, whatever the image script of core left there.
pin_core() {
    local tree="$1" source="$2" commit="$3" series="$4" owner="${5:-${BOX_USER}}"
    if [ ! -d "${tree}/.git" ]; then
        as_user "${owner}" git init --quiet --initial-branch "${series}" "${tree}"
        as_user "${owner}" git -C "${tree}" config core.sparsecheckout true
        printf '%s\n' "${CORE_SPARSE_PATHS}" | as_user "${owner}" tee "${tree}/.git/info/sparse-checkout" > /dev/null
    fi
    if as_user "${owner}" git -C "${tree}" remote get-url origin > /dev/null 2>&1; then
        as_user "${owner}" git -C "${tree}" remote set-url origin "${PUBLIC_CORE_REPOSITORY}"
    else
        as_user "${owner}" git -C "${tree}" remote add origin "${PUBLIC_CORE_REPOSITORY}"
    fi
    as_user "${owner}" git -C "${tree}" fetch --quiet --depth 1 "${source}" "${commit}"
    as_user "${owner}" git -C "${tree}" reset --hard --quiet "${commit}"
}
