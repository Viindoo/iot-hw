#!/usr/bin/env bash
# Rules of a Viindoo IoT Box release, in one place on the build side: the build, the installer and the checks
# all ask this file. A box applies the same rules to the pointer it fetches (viin_hw_drivers/update.py), so a
# change to a rule here is made there too.
#
#   check_release.sh pointer [FILE]
#       FILE (default: box-release.json beside the repository root of this file) is a valid release pointer.
#       A copy of this script kept outside the repository has no such file beside it: give FILE then.
#   check_release.sh tag TAG [--series-ref REF] [--repository DIR]
#       TAG is box-<series>-<release> and names a commit whose pointer says the same release. A release
#       that is exactly rc.<n>, or ends in -rc.<n>, is a candidate; a release that contains "rc." in any other
#       way is refused; every other one is supported. A supported release starts with a digit and its series is
#       NN.N (two digits, a dot, one digit), and it is refused unless its commit is contained in REF (the series
#       branch), so an unmerged branch never makes one.
#   check_release.sh candidate-step TAGGED_COMMIT [BRANCH_HEAD] [--repository DIR]
#       What the release workflow does with the branch a candidate box follows, decided from two commits and
#       printed as one word: create (BRANCH_HEAD is not given: there is no branch), advance (TAGGED_COMMIT contains
#       BRANCH_HEAD: the branch moves forward to it) or keep (it does not: the branch stays where it is, so a
#       candidate that does not contain the one boxes follow never takes them back).
#       Both are full commit ids and the repository (default: the one this file is in) holds them. The branch is
#       only for a candidate: a supported release never reaches this step.
#   check_release.sh candidate-held TAGGED_COMMIT [--repository DIR]
#       The job token of the release workflow can give the branch of a candidate (and a tag) to a commit unless the
#       commit changes a file of .github/workflows and no branch of the repository holds it: GitHub then refuses
#       the token (403). Prints "<commit> <file>" for each file of .github/workflows that a commit of the candidate
#       changes while no remote branch (origin) holds that commit, and fails when there is one; prints nothing and
#       succeeds otherwise. TAGGED_COMMIT is a full commit id and the repository (default: the one this file is
#       in) holds it and the branches of origin.
#
#   check_release.sh image ROOT
#       The files under ROOT - the root of a mounted image, or of a box laid out as one - keep nothing that a
#       Viindoo box must not keep: no git command in etc/rc.local (core's runs one that moves the core tree to the
#       head of the upstream repository at every start, with certificate checks off, which would undo the release
#       the box follows), no SSH certificate authority (a TrustedUserCAKeys line in etc/ssh/sshd_config or a file
#       of etc/ssh/sshd_config.d, or etc/ssh/ca.pub), and no web server path to the system logs (/odoo-logs under
#       etc/nginx), and no handler file of the software box (a Simulated*.py file in a directory the box service
#       loads handlers from: the iot_handlers directory of a module of core, or of viin_hw_drivers, under home; the
#       copy of those files that the layer keeps for developers, box/dev/softbox/iot_handlers, is loaded by none): a
#       box that serves customers has no simulated device. A software box, which leaves the file
#       var/lib/softbox/laid-out, keeps them by design. The files of the screen program that the layer replaces are
#       the layer's: home/odoo/.config/labwc/iot-bg.png, the picture of the start of the screen (core's is its own
#       logo), and home/odoo/.config/labwc/autostart (core's runs a key combination that stops the compositor of a
#       box that starts with no screen). A file that is not there keeps nothing. Every finding is printed; any
#       finding makes it fail.
#
# On success it prints one "key=value" line per fact (series, release, candidate, odoo_commit, min_image,
# and for a tag also mode, layer_commit, channel) and exits 0. On failure it says why on stderr and exits 1.
set -o errexit
set -o nounset
set -o pipefail

fail() {
    echo "check_release.sh: $*" >&2
    exit 1
}

# Reads the pointer from stdin, checks every rule, prints the facts. The pointer is data, never code.
# The shapes of release, min_image and the candidate mark are the ones a box applies to the same file
# (viin_hw_drivers/update.py), so a pointer this file accepts is one every box accepts. A supported release
# is held to two more rules, which only this file applies.
readonly CHECK_POINTER='
import json
import re
import sys

try:
    pointer = json.load(sys.stdin)
except ValueError as error:
    sys.exit(f"the release pointer is not valid JSON: {error}")
if not isinstance(pointer, dict):
    sys.exit("the release pointer is not a JSON object")
expected = {"release": str, "series": str, "odoo_commit": str, "min_image": str, "candidate": bool}
for key, kind in expected.items():
    if not isinstance(pointer.get(key), kind):
        sys.exit(f"the release pointer has no {kind.__name__} named {key}")
if not re.fullmatch(r"[0-9]+\.[0-9]+", pointer["series"]):
    sys.exit("series is not a series number")
if not re.fullmatch(r"[0-9a-f]{40}", pointer["odoo_commit"]):
    sys.exit("odoo_commit is not a full commit id")
if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,39}", pointer["release"]):
    sys.exit("release is not 1 to 40 letters, digits, dots, hyphens or underscores, starting with a letter or digit")
if not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}", pointer["min_image"]):
    sys.exit("min_image is not an image version of the form N.N")
is_candidate = bool(re.fullmatch(r"(?:.*-)?rc\.[0-9]+", pointer["release"]))
if "rc." in pointer["release"] and not is_candidate:
    sys.exit("a release that contains rc. must be rc.<n> or end in -rc.<n>")
if pointer["candidate"] != is_candidate:
    sys.exit("candidate is true exactly when release is rc.<n> or ends in -rc.<n>")
if not pointer["candidate"]:
    # The deployment refs of the release environment add two rules a box does not apply.
    if not re.fullmatch(r"[0-9][0-9]\.[0-9]", pointer["series"]):
        sys.exit("the series of a supported release is two digits, a dot and one digit")
    if not re.match(r"[0-9]", pointer["release"]):
        sys.exit("a supported release starts with a digit")
for key in ("series", "release", "odoo_commit", "min_image"):
    print(f"{key}={pointer[key]}")
print("candidate=" + ("true" if pointer["candidate"] else "false"))
'

check_pointer() {
    python3 -I -c "${CHECK_POINTER}" || exit 1
}

check_tag() {
    local tag="$1" series_ref="" repository="" series release commit pointer facts mode candidate
    shift
    while [ $# -gt 0 ]; do
        case "$1" in
            --series-ref) series_ref="${2:?--series-ref needs a value}"; shift 2 ;;
            --repository) repository="${2:?--repository needs a value}"; shift 2 ;;
            *) fail "unknown option $1" ;;
        esac
    done
    [[ "${tag}" =~ ^box-([0-9]+\.[0-9]+)-([0-9A-Za-z][0-9A-Za-z._-]*)$ ]] \
        || fail "${tag} is not a tag of the form box-<series>-<release>"
    series="${BASH_REMATCH[1]}"
    release="${BASH_REMATCH[2]}"
    repository="${repository:-$(git rev-parse --show-toplevel)}"
    commit="$(git -C "${repository}" rev-parse --verify --quiet "refs/tags/${tag}^{commit}")" \
        || fail "the repository has no tag ${tag}"
    pointer="$(git -C "${repository}" show "${commit}:box-release.json")" \
        || fail "the commit of ${tag} holds no box-release.json"
    facts="$(printf '%s\n' "${pointer}" | check_pointer)" || exit 1
    [ "$(sed -n 's/^series=//p' <<< "${facts}")" = "${series}" ] || fail "the series of ${tag} is not the one of its pointer"
    [ "$(sed -n 's/^release=//p' <<< "${facts}")" = "${release}" ] || fail "the release of ${tag} is not the one of its pointer"
    candidate="$(sed -n 's/^candidate=//p' <<< "${facts}")"
    if [ "${candidate}" = true ]; then
        mode=candidate
    else
        mode=supported
        [ -n "${series_ref}" ] || fail "a supported release needs --series-ref, the branch that must hold its commit"
        git -C "${repository}" rev-parse --verify --quiet "${series_ref}^{commit}" > /dev/null \
            || fail "the repository has no ${series_ref}"
        git -C "${repository}" merge-base --is-ancestor "${commit}" "${series_ref}" \
            || fail "the commit of ${tag} is not on ${series_ref}: only a merged commit makes a supported image"
    fi
    printf '%s\n' "${facts}"
    echo "mode=${mode}"
    echo "layer_commit=${commit}"
    if [ "${mode}" = candidate ]; then
        echo "channel=refs/heads/box-candidate/${series}"
    fi
}

# What an image must not keep. Each finding names the file and what it holds; the status is 1 when there is one.
check_image() {
    local root="${1:-}" found=0 file
    [ -d "${root}" ] || fail "image needs the directory the image is under"
    refuse() {
        echo "check_release.sh: ${1#"${root%/}"/} ${2}" >&2
        found=1
    }
    if [ -f "${root}/etc/rc.local" ] \
        && grep --extended-regexp --quiet '^[[:space:]]*[^#[:space:]].*(\bgit\b|GIT_SSL_NO_VERIFY)' "${root}/etc/rc.local"; then
        refuse "${root}/etc/rc.local" "runs git: it would move the core tree away from the release the box follows"
    fi
    for file in "${root}/etc/ssh/sshd_config" "${root}/etc/ssh/sshd_config.d/"*.conf; do
        if [ -f "${file}" ] && grep --ignore-case --quiet '^[[:space:]]*TrustedUserCAKeys' "${file}"; then
            refuse "${file}" "trusts an SSH certificate authority"
        fi
    done
    if [ -e "${root}/etc/ssh/ca.pub" ]; then
        refuse "${root}/etc/ssh/ca.pub" "is the key of an SSH certificate authority"
    fi
    if [ -d "${root}/etc/nginx" ]; then
        while read -r file; do
            refuse "${file}" "serves /odoo-logs, the system logs of the box, to the network"
        done < <(grep --recursive --files-with-matches --extended-regexp '^[^#]*/odoo-logs' "${root}/etc/nginx" || true)
    fi
    if [ -d "${root}/home" ] && [ ! -e "${root}/var/lib/softbox/laid-out" ]; then
        while read -r file; do
            refuse "${file}" "is a simulated device of the software box: a box that serves customers has none"
        done < <(find "${root}/home" \( -path '*/addons/*/iot_handlers/*' -o -path '*/viin_hw_drivers/iot_handlers/*' \) \
            -name 'Simulated*.py' | sort || true)
    fi
    # The files of the screen program that core's image puts in the home of the box user, which the layer replaces:
    # the picture of the start of the screen, and what the program runs at its start.
    for file in iot-bg.png autostart; do
        if [ -f "${root}/home/odoo/.config/labwc/${file}" ] \
            && ! cmp --silent "${root}/home/odoo/.config/labwc/${file}" \
                "$(dirname "${BASH_SOURCE[0]}")/../system/home/odoo/.config/labwc/${file}"; then
            refuse "${root}/home/odoo/.config/labwc/${file}" "is not the file of the layer: the screen of the box shows the logo of Odoo Community while it starts, and the compositor stops on a box that starts with no screen"
        fi
    done
    return "${found}"
}

check_candidate_held() {
    local tagged="${1:-}" repository="" commit file found=0
    [ $# -eq 0 ] || shift
    [ -n "${tagged}" ] || fail "candidate-held needs the commit of the tag"
    while [ $# -gt 0 ]; do
        case "$1" in
            --repository) repository="${2:?--repository needs a value}"; shift 2 ;;
            *) fail "unknown option $1" ;;
        esac
    done
    [[ "${tagged}" =~ ^[0-9a-f]{40}$ ]] || fail "the commit of the tag is not a full commit id"
    repository="${repository:-$(git rev-parse --show-toplevel)}"
    git -C "${repository}" rev-parse --verify --quiet "${tagged}^{commit}" > /dev/null \
        || fail "the repository holds no commit ${tagged}"
    while read -r commit; do
        while read -r file; do
            echo "${commit} ${file}"
            found=1
        done < <(git -C "${repository}" diff-tree --no-commit-id --name-only -r --root -m "${commit}" \
            -- .github/workflows | sort --unique)
    done < <(git -C "${repository}" rev-list "${tagged}" --not --remotes=origin)
    if [ "${found}" -ne 0 ]; then
        echo "check_release.sh: the commits above change a file of .github/workflows and no branch of this repository" \
            "holds them: GitHub does not let a workflow job write a branch or a tag at such a commit. Push a branch" \
            "that holds them to this repository (a branch of a fork is not enough), then re-run the failed jobs." >&2
        return 1
    fi
}

check_candidate_step() {
    local tagged="${1:-}" head="" repository="" commit
    [ $# -eq 0 ] || shift
    [ -n "${tagged}" ] || fail "candidate-step needs the commit of the tag"
    if [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; then
        head="$1"
        shift
    fi
    while [ $# -gt 0 ]; do
        case "$1" in
            --repository) repository="${2:?--repository needs a value}"; shift 2 ;;
            *) fail "unknown option $1" ;;
        esac
    done
    [[ "${tagged}" =~ ^[0-9a-f]{40}$ ]] || fail "the commit of the tag is not a full commit id"
    if [ -z "${head}" ]; then
        echo create
        return 0
    fi
    [[ "${head}" =~ ^[0-9a-f]{40}$ ]] || fail "the head of the branch is not a full commit id"
    repository="${repository:-$(git rev-parse --show-toplevel)}"
    for commit in "${tagged}" "${head}"; do
        git -C "${repository}" rev-parse --verify --quiet "${commit}^{commit}" > /dev/null \
            || fail "the repository holds no commit ${commit}"
    done
    if git -C "${repository}" merge-base --is-ancestor "${head}" "${tagged}"; then
        echo advance
    else
        echo keep
    fi
}

main() {
    case "${1:-}" in
        pointer)
            local file="${2:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/box-release.json}"
            [ -f "${file}" ] || fail "no such file: ${file} (a copy of this script outside the repository needs the pointer file as its argument)"
            check_pointer < "${file}"
            ;;
        tag)
            [ $# -ge 2 ] || fail "tag needs a tag name"
            shift
            check_tag "$@"
            ;;
        candidate-step)
            shift
            check_candidate_step "$@"
            ;;
        candidate-held)
            shift
            check_candidate_held "$@"
            ;;
        image)
            [ $# -eq 2 ] || fail "image needs the directory the image is under"
            check_image "$2"
            ;;
        *) fail "usage: check_release.sh pointer [FILE] | tag TAG [--series-ref REF] [--repository DIR] | candidate-step TAGGED_COMMIT [BRANCH_HEAD] [--repository DIR] | candidate-held TAGGED_COMMIT [--repository DIR] | image ROOT" ;;
    esac
}

main "$@"
