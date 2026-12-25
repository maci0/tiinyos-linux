#!/bin/sh
# Local Linux releases unsupported by TiinyOS's built-in installer.
set -eu
umask 077

catalog='tiiny-meeting|1.1.4|meeting|https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/desktop-releases/0899c8785d6ccfe597732df58db8de336a213fb0f45c1b93d5a127af1842a879/TiinyMeeting-1.1.4-mac-arm64.zip|0899c8785d6ccfe597732df58db8de336a213fb0f45c1b93d5a127af1842a879
tiiny-studio|0.7.4|appimage|https://github.com/thezolon/tiiny-studio/releases/download/v0.7.4/Tiiny-Studio_0.7.4_amd64.AppImage|cd70d68d5928dae199b219d1ff7cde2949bbbed3e1ad4de4aeb139de5344b426
opencode|v1.18.35|tar|https://github.com/anomalyco/opencode/releases/download/v1.18.35/opencode-linux-x64.tar.gz|c8f888b451f5494a18f858fffb0e0b68f4e4baa9c241761c5f206884f0fa640d
pi|v1.1.0|tar|https://github.com/earendil-works/pi/releases/download/v1.1.0/pi-linux-x64.tar.gz|3faa94666cd3849d37af320ff749407d0271b07a9b94f420c87e30866e10e289
goose|v1.54.0|deb|https://github.com/aaif-goose/goose/releases/download/v1.54.0/goose_1.54.0_amd64.deb|3ae99baeb83b5544571e4a443952a81a11b27de97964ad5c4dce10334cf83f0a
cline|v0.0.48|deb|https://github.com/cline/cline/releases/download/desktop-v0.0.48/Cline_0.0.48_amd64.deb|72cb599004b4cbba2643b0a0344ddde3fe8d8569b1f59de6f3d559561b42a520
oh-my-pi|19.8.10|binary|https://github.com/can1357/oh-my-pi/releases/download/v19.8.10/omp-linux-x64|844408ef5a4cc0c269b20430fd7531d855abd38bc530f31181895330233fbdec
gauntlet|1.67.0|binary|https://github.com/maci0/gauntlet/releases/download/v1.67.0/gauntlet_1.67.0_linux_amd64|c2494251bf8dec2c9b26027c0a9a5cff341e05661fec85a5699f2fa16300839a
microagent|0.70.0|binary|https://github.com/maci0/microagent/releases/download/v0.70.0/microagent-v0.70.0-x86_64-linux-musl|147cbe7af09745109331f05ffd8bde36782ffe1a73fa33fb01def19d33126e55
tradingagents|1.0.3|binary|https://github.com/TauricResearch/TradingAgents/releases/download/v1.0.3/tradingagents-linux-x64|51f4dce0aeebd43141ee471a74e9c09455935de0243920fdf068583076937ae5
decepticon|2.2.2|binary|https://github.com/BitterSecurity/Decepticon/releases/download/v2.2.2/decepticon-linux-amd64|0916498688d10eafd751d1a11a4c153fe01c056c3945d607c06c8e6c6dfd7f93
zcode|4.2.1|appimage|https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/linux-x64/ZCode-4.2.1-linux-x64.AppImage|31ae2fe659bd2db4f37b675465b3593f854077613284d9f022c098c146d692cd
craft-anything|0.7.0|appimage|https://github.com/storytold/craft-anything/releases/download/v0.7.0/craft-anything-0.7.0-linux-x86_64.AppImage|6271cb5260f93c0d1c8e8a78bbf6252347cf73f59e22734c8e1905e482655864
learnharness|0.9.3|appimage|https://github.com/amosblomqvist/learnharness/releases/download/v0.9.3/LearnHarness-0.9.3-x86_64.AppImage|889c1101ac7a768b6f7902134e6571f448c82038266fb847fea971b6615f27a2
genoffice|0.15.259|appimage|https://github.com/genspark-ai/genoffice/releases/download/v0.15.259/GenOffice-0.15.259.AppImage|3d73c4b778f25c7542128538195ceea93ad8dd95233abaa464f747e32a3214be
coopanion|0.2.30|appimage|https://github.com/Pal-AI-Lab/Coopanion/releases/download/v0.2.30/Coopanion-0.2.30-linux-x64.AppImage|cc86aaa0d1afbf00d2ca543a11adc8d0720b8c2437cc7c21e254d8f19bea2f19
hermes|1.0.8|source|https://raw.githubusercontent.com/NousResearch/hermes-agent/a6a705983d77be85fa50121eb5f7768f4f6c321d/scripts/install.sh|4ce214a9ab9b862c1c950f2fa7fc5cb7d8da4e62fae82e3f775e82ce8ed0265c
memmy|1.3.0|source|https://github.com/MemTensor/memmy-agent/releases/download/v1.3.0/install.sh|2ae91d18ca8ab89695ec0fc903339161ea3e1953b70ad0a4951868ea10098c9d'

usage() {
    printf '%s\n' 'Usage: tiinyos agents list' '       tiinyos agents device install|uninstall microagent|gauntlet' '       tiinyos agents install|update NAME' '       tiinyos agents rollback microagent|gauntlet' '       tiinyos agents run NAME [ARGS...]' '       tiinyos agents uninstall NAME'
}
fail() {
    printf 'tiinyos agents: %s\n' "$*" >&2
    exit 1
}
# Tell a person at a terminal what happened. Scripts keep the output they know.
say() {
    if [ -t 1 ]; then printf '%s\n' "$*"; fi
}
resolve_entry() {
    root="${XDG_DATA_HOME:-$HOME/.local/share}/tiinyos/linux-agents"
    release_dir="$root/$name/$version"
    entry="$release_dir/$name"
    case "$kind" in
        meeting) entry="$release_dir/runtime/electron" ;;
        tar) entry="$release_dir/package/$name" ;;
        deb)
            case "$name" in
                goose) entry="$release_dir/app/usr/lib/goose/Goose" ;;
                cline) entry="$release_dir/app/usr/bin/cline-app" ;;
            esac ;;
        appimage) entry="$entry.AppImage" ;;
        source) entry="$HOME/.local/bin/$name" ;;
    esac
}
# Only previously checked standalone binaries are eligible for rollback.
saved_binary() {
    [ -d "$1" ] && [ ! -L "$1" ] &&
        [ -f "$1/$name" ] && [ ! -L "$1/$name" ] && [ -x "$1/$name" ] || return 1
    # The last Linux releases before install receipts.
    case "$name:${1##*/}" in
        microagent:0.41.0) expected=36d6e5da764af85d67e39fb8b352abf77eff6330a0b204fb046ffdd10c244c2e ;;
        gauntlet:1.58.0) expected=5acf22d10702b119137904c0fecfb7d8f422dab04be87b93777ac69c36f82fff ;;
        *) [ -f "$1/.verified" ] && [ ! -L "$1/.verified" ] &&
            IFS= read -r expected < "$1/.verified" && [ "${#expected}" = 64 ] || return 1 ;;
    esac
    matches_checksum "$1/$name" "$expected"
}
record_binary() {
    case "$name" in gauntlet|microagent) ;; *) return 0 ;; esac
    receipt=$(mktemp "$release_dir/.receipt.XXXXXXXX")
    printf '%s\n' "$checksum" > "$receipt"
    mv -fT "$receipt" "$release_dir/.verified"
    rm -f -- "$release_dir/.rollback"
    touch "$root/.inventory-changed"
}
previous_release_installed() {
    case "$name" in
        gauntlet|microagent|oh-my-pi)
            [ ! -L "$root/$name" ] || return 1
            for prior in $(printf '%s\n' "$root/$name"/[0-9]* | sed 's|.*/||' | grep -E '^[0-9]+[.][0-9]+[.][0-9]+$' | sort -Vr); do
                case "$prior" in *[!0-9.]*|"$version") continue ;; esac
                printf '%s\n' "$prior" "$version" | sort -Vc 2>/dev/null || continue
                if [ "$name" = oh-my-pi ]; then
                    [ ! -L "$root/$name/$prior" ] && [ ! -L "$root/$name/$prior/$name" ] &&
                        [ -f "$root/$name/$prior/$name" ] && [ -x "$root/$name/$prior/$name" ] || continue
                else
                    saved_binary "$root/$name/$prior" || continue
                fi
                previous_dir="$root/$name/$prior"
                previous_entry="$previous_dir/$name"
                previous_payload=$previous_entry
                return 0
            done
            return 1 ;;
        pi)
            previous_dir="$root/pi/v0.84.4"
            previous_payload="$previous_dir/package"
            previous_entry="$previous_payload/pi" ;;
        *) return 1 ;;
    esac
    [ ! -L "$root/$name" ] && [ ! -L "$previous_dir" ] && [ ! -L "$previous_payload" ] &&
        [ ! -L "$previous_entry" ] && [ -f "$previous_entry" ] && [ -x "$previous_entry" ]
}
agent_node() (
    runtime=${TIINY_PROVIDER_NODE:-${TIINY_ELECTRON:-}}
    if [ -z "$runtime" ]; then
        runtime=$(command -v node) || runtime=$("$(dirname -- "$0")/fetch" electron "${TIINY_APP_DIR:-$HOME/.local/share/tiinyos/app}")
    fi
    export ELECTRON_RUN_AS_NODE=1
    exec "$runtime" "$@"
)
memmy_store_action() {
    if [ "$name" = memmy ] && [ -f "$release_dir/memmy-install.json" ]; then
        agent_node "$(dirname -- "$0")/memmy.js" store-action "$release_dir" "$version"
    fi
}
entry_installed() {
    [ -f "$entry" ] && [ -x "$entry" ] || return 1
    if [ "$kind" = meeting ]; then
        [ -f "$release_dir/runtime/resources/app.asar" ] && [ -f "$release_dir/runtime/resources/app.asar.unpacked/node_modules/better-sqlite3/build/Release/better_sqlite3.node" ] || return 1
    fi
    if [ "$name" = cline ]; then
        [ -f "$release_dir/app/usr/bin/cline-cli" ] && [ -x "$release_dir/app/usr/bin/cline-cli" ] || return 1
    fi
    # The Memmy installer leaves its launcher behind when service setup rolls back.
    if [ "$name" = memmy ] && grep -Fqx 'export MEMMY_LINUX_SYSTEMD_GATEWAY=1' "$entry"; then
        memmy_root=${MEMMY_INSTALL_ROOT:-$HOME/.local/share/memmy-agent}
        declaration=$(bash -c 'printf "MEMMY_INSTALL_ROOT=%q" "$1"' memmy "$memmy_root")
        if grep -Fqx -- "$declaration" "$entry"; then
            [ -f "$memmy_root/current/App/memmy-agent/dist/main.js" ]
        fi
    fi
}
installed_identity() (
    if [ "$name" = pi ] && [ "$entry" = "$release_dir/package/pi" ] && [ -d "$release_dir/package/.pi-managed" ]; then
        PI_MANAGED_INSTALL_ROOT=$release_dir/package/.pi-managed
        . "$(dirname -- "$0")/integrations/pi/managed.sh"
        active_pi_release
        version=$pi_version
    fi
    identity=$(stat -Lc '%d.%i.%s.%Y' -- "$entry") || return 1
    printf '%s.%s' "${version#v}" "$identity"
)
hermes_launcher_identity() {
    readlink -e -- "$entry" && sha256sum -- "$entry"
}
matches_checksum() {
    digest=$(sha256sum < "$1") && [ "${digest%% *}" = "${2:-$checksum}" ]
}
can_uninstall() {
    [ "$kind" != source ] && return 0
    [ "$name" = hermes ] && [ -f "$release_dir/launcher.receipt" ] &&
        hermes_launcher_identity | cmp -s - "$release_dir/launcher.receipt"
}
meeting_app_bytes=159869168
meeting_electron_bytes=124861804
meeting_sqlite_bytes=1147018
meeting_total_bytes=$((meeting_app_bytes + meeting_electron_bytes + meeting_sqlite_bytes))
if [ "${1:-}" = device ]; then
    [ "$#" = 3 ] || { usage >&2; exit 2; }
    case "$2" in install|uninstall) ;; *) usage >&2; exit 2 ;; esac
    case "$3" in microagent|gauntlet) ;; *) usage >&2; exit 2 ;; esac
    # shellcheck disable=SC2016 # The box expands this.
    remote='test "$(uname -m)" = aarch64 && sh -s --'
    if [ "$2" = uninstall ] && [ -t 1 ]; then
        ssh -p 60022 tiiny@127.0.0.1 "$remote" "$2" "$3" < "$0"
        say "Removed $3 from the box. To bring it back, run: tiinyos agents device install $3"
        exit 0
    fi
    exec ssh -p 60022 tiiny@127.0.0.1 "$remote" "$2" "$3" < "$0"
fi
arch=$(uname -m)
case "$arch" in
    aarch64)
        catalog='microagent|0.70.0|binary|https://github.com/maci0/microagent/releases/download/v0.70.0/microagent-v0.70.0-aarch64-linux-musl|7d050121d640a738b72b7e5c63765a2f185948c9f6adee7c1e8fc36d8d835344
gauntlet|1.67.0|binary|https://github.com/maci0/gauntlet/releases/download/v1.67.0/gauntlet_1.67.0_linux_arm64|7a8b36acf9531e801c8309914551e8f0732ec509a35013e415c3ccddd9b2e805' ;;
    x86_64) ;;
    *) fail "Unsupported architecture: $arch" ;;
esac
case "${1:-list}" in
    paused)
        printf '%s\n' "$catalog" | while IFS="|" read -r name version kind url checksum; do
            resolve_entry
            receipt="$release_dir/.paused-$checksum"
            [ -f "$release_dir/.install.lock" ] && [ ! -L "$release_dir/.install.lock" ] &&
                [ ! -L "$root/$name" ] && [ ! -L "$release_dir" ] && [ -f "$receipt" ] || continue
            (
                flock -sn 9 || exit 0
                [ ! -L "$receipt" ] && [ -f "$receipt" ] && [ "$(stat -c '%s' -- "$receipt")" -le 41 ] || exit 0
                { IFS= read -r id && { IFS= read -r percent || percent=; }; } < "$receipt" || exit 0
                printf '%s\t%s\t%s\t%s\n' "$name" "$id" "$(stat -c '%Y' -- "$receipt")" "$percent"
            ) 9<"$release_dir/.install.lock"
        done
        exit 0 ;;
    inventory)
        printf '%s\n' "$catalog" | while IFS="|" read -r name version kind url checksum; do
            resolve_entry
            memmy_action=
            case "$name" in
                gauntlet|microagent)
                    if [ -f "$release_dir/.rollback" ]; then
                        IFS= read -r version < "$release_dir/.rollback" || continue
                        case "$version" in ""|.*|*[!0-9.]*) continue ;; esac
                        entry="$root/$name/$version/$name"
                    fi ;;
            esac
            if [ "$name" = memmy ]; then memmy_action=$(memmy_store_action) || memmy_action=; fi
            action=
            identity=
            case "$memmy_action" in
                finish-uninstall|uninstall-blocked)
                    [ "${2:-}" = --actions ] || [ "${2:-}" = --details ] || continue
                    action=$memmy_action ;;
                *)
                    if entry_installed; then
                        if [ -n "${2:-}" ] && { [ "$memmy_action" = uninstall ] || can_uninstall; }; then action=uninstall; fi
                    elif previous_release_installed; then
                        action=update
                        version=${previous_dir##*/}
                        entry=$previous_entry
                    else
                        continue
                    fi
                    if [ -f "$release_dir/.rollback" ]; then action=update; fi
                    if [ "${2:-}" = --details ]; then identity=$(installed_identity 2>/dev/null) || identity=; fi ;;
            esac
            case "${2:-}" in
                --details) printf '%s\t%s\t%s\n' "$name" "$action" "$identity" ;;
                --actions) printf '%s%s\n' "$name" "${action:+	$action}" ;;
                *) printf '%s\n' "$name" ;;
            esac
        done
        exit 0 ;;
    list)
        printf '%s\n' "$catalog" | while IFS="|" read -r name version kind url checksum; do
            if [ "${2:-}" = --store ] && [ "$kind" = meeting ]; then
                printf '%s\t%s\t%s\t%s\n' "$name" "$version" "$meeting_app_bytes" "$meeting_total_bytes"
            else
                printf '%s\t%s\n' "$name" "$version"
            fi
        done
        exit 0 ;;
    -h|--help) usage; exit 0 ;;
    installed|install|update|rollback|run|uninstall|discard-paused) action=$1; shift ;;
    *) usage >&2; exit 2 ;;
esac
name=${1:-}
[ -n "$name" ] || fail 'Specify an agent name from tiinyos agents list'
shift
record=$(printf '%s\n' "$catalog" | awk -F '|' -v name="$name" '$1 == name')
[ -n "$record" ] || fail "Unknown Linux agent: $name"
IFS='|' read -r name version kind url checksum <<EOF_RECORD
$record
EOF_RECORD

resolve_entry
requested=$action
if [ "$action" = update ]; then action=install; fi
case "$action:$name" in
    run:gauntlet|run:microagent)
        if [ -f "$release_dir/.rollback" ]; then
            IFS= read -r previous < "$release_dir/.rollback" || fail 'Invalid rollback record'
            case "$previous" in ""|.*|*[!0-9.]*) fail 'Invalid rollback version' ;; esac
            saved_binary "$root/$name/$previous" || fail 'Previous binary changed. Run agents update.'
            entry="$root/$name/$previous/$name"
        fi ;;
esac
case "$action" in
    installed|run)
        if ! entry_installed && previous_release_installed; then entry="$previous_entry"; fi ;;
esac
check_removal() {
    [ "$name" = memmy ] || return 0
    case "$(memmy_store_action)" in
        finish-uninstall|uninstall-blocked) fail 'Finish uninstalling Memmy before opening or reinstalling it.' ;;
    esac
}
if [ "$action" = installed ]; then
    check_removal
    entry_installed
    exit $?
fi
desktop_package() {
    TIINY_INSTALL_DIR="$release_dir" sh "$(dirname -- "$0")/integrations/common/desktop-deb.sh" "$1" "$name"
}
profile_driver() {
    if [ "$1" != prepare ] && [ -z "${TIINY_PROVIDER_NODE:-}" ] && ! command -v node >/dev/null; then
        TIINY_PROVIDER_NODE=${TIINY_ELECTRON:-$("$(dirname -- "$0")/fetch" electron "${TIINY_APP_DIR:-$HOME/.local/share/tiinyos/app}")}
        export TIINY_PROVIDER_NODE
    fi
    python3 "$(dirname -- "$0")/integrations/appimage/provider.py" "$1" "$name" "$release_dir" "${2:-$entry}"
}
hermes_provider() {
    agent_node "$(dirname -- "$0")/integrations/hermes/provider.cjs" "$1" "$release_dir"
}
needs_profile_driver() {
    case "$name" in
        learnharness|genoffice|craft-anything) [ ! -d "$release_dir/provider-linux" ] ;;
        *) return 1 ;;
    esac
}
appimage_can_mount() {
    [ -c /dev/fuse ] && [ -r /dev/fuse ] && [ -w /dev/fuse ] || return 1
    if [ -n "${FUSERMOUNT_PROG:-}" ]; then [ -x "$FUSERMOUNT_PROG" ]; return; fi
    # The Type 2 runtime looks for a root-owned setuid helper in its own namespace.
    for helper in fusermount3 fusermount; do
        mount_helper=$(command -v "$helper") || continue
        if [ -u "$mount_helper" ] && [ "$(stat -Lc %u -- "$mount_helper")" = 0 ]; then return 0; fi
    done
    return 1
}
if [ "$action" = run ]; then
    check_removal
    if [ "$kind" = deb ]; then
        desktop_package repair-menu || printf '%s\n' "Could not repair the $name installation or menu shortcut" >&2
    fi
    entry_installed || fail "Install $name first with tiinyos agents install $name"
    if [ "$kind" = meeting ] && [ ! -f "$release_dir/runtime/resources/app.export-notes" ]; then
        (
            flock -x 9
            entry_installed || exit 1
            resources="$release_dir/runtime/resources"
            [ -f "$resources/app.export-notes" ] ||
                python3 "$(dirname -- "$0")/integrations/tiiny-meeting/adapt.py" "$resources/app.asar" --upgrade-installed
        ) 9>>"$release_dir/.install.lock" || fail "Could not update the installed TiinyMeeting app"
    fi
    if [ "$kind" = meeting ] && [ "${XDG_SESSION_TYPE:-}" = x11 ]; then
        set -- --disable-features=WebRtcPipeWireCapturer "$@"
    elif [ "$kind" = meeting ] && [ "${XDG_SESSION_TYPE:-}" = wayland ]; then
        set -- --disable-features=WaylandWpColorManagerV1 "$@"
    fi
    if [ "$name" = pi ] && [ "$entry" = "$release_dir/package/pi" ]; then
        . "$(dirname -- "$0")/integrations/pi/managed.sh"
        select_pi_release
    fi
    if [ "$name" = pi ]; then
        case "${1:-}" in
            install|remove|uninstall|update|list|config|auth|mcp) unset TIINY_PI_MODEL_ENDPOINT TIINY_CLI_MODEL_KEY ;;
        esac
    fi
    if [ -n "${TIINY_PI_MODEL_ENDPOINT:-}" ]; then
        case "$name" in
            pi) set -- --extension "$(dirname -- "$0")/integrations/pi/model.mjs" --provider hardware-box --model default "$@" ;;
            oh-my-pi)
                integration="$(dirname -- "$0")/integrations/pi"
                set -- --config "$integration/oh-my-pi.yml" --extension "$integration/oh-my-pi.mjs" --model hardware-box/default "$@" ;;
        esac
    fi
    if { [ "$kind" = appimage ] || [ "$name" = hermes ]; } && [ -n "${TIINY_CLI_MODEL_ENDPOINT:-}" ]; then
        mkdir -p "$release_dir"
        exec 9>>"$release_dir/.install.lock"
        flock -x 9
        entry_installed || fail "$name was removed while waiting to open"
        if [ "$name" = hermes ]; then hermes_provider configure; else profile_driver configure; fi
        flock -u 9
        exec 9>&-
        unset TIINY_CLI_MODEL_KEY TIINY_CLI_MODEL_ENDPOINT TIINY_PROVIDER_NODE
    fi
    if [ "$name" = decepticon ] && [ -n "${TIINY_CLI_MODEL_ENDPOINT:-}" ]; then
        agent_node "$(dirname -- "$0")/integrations/decepticon/provider.cjs" configure ||
            fail 'Could not configure the Decepticon model connection'
        unset TIINY_CLI_MODEL_KEY TIINY_CLI_MODEL_ENDPOINT TIINY_PROVIDER_NODE
    fi
    if [ "$kind" = appimage ] && ! appimage_can_mount; then
        export APPIMAGE_EXTRACT_AND_RUN=1
    fi
    if [ "$name" = gauntlet ] && [ -n "${TIINY_CLI_MODEL_KEY:-}" ]; then
        opencode_dir=$(printf '%s\n' "$catalog" | awk -F '|' '$1 == "opencode" {print $2}')
        export PATH="$root/opencode/$opencode_dir/package:$PATH"
        command -v opencode >/dev/null || fail 'Install OpenCode from the Agent Store before opening Gauntlet.'
        if [ "$#" -eq 0 ]; then
            if [ -t 0 ]; then printf 'Repository path (absolute or relative to your home): ' >&2; fi
            IFS= read -r project || fail 'Supply a repository with tiinyos agents run gauntlet pick --dir PATH'
            [ -n "$project" ] || exit 0
            set -- pick --dir "$project"
        fi
    fi
    if [ "$name" = microagent ] && [ -n "${MICROAGENT_API_KEY:-}" ] && [ "$#" -eq 0 ]; then
        set -- --repl
    fi
    # Release the Store's Open button once setup finishes, before the app takes over.
    if [ "${TIINY_STORE_OPEN:-}" = 1 ]; then
        unset TIINY_STORE_OPEN
        printf '.' >&3
        exec 3>&-
    fi
    exec "$entry" "$@"
fi

[ "$#" -eq 0 ] || fail "$action takes exactly one agent name"
if [ "$action" = uninstall ]; then
    if [ "$kind" = source ] && entry_installed && [ ! -d "$release_dir" ]; then
        fail "$name is managed by its publisher's installer"
    fi
    [ -d "$release_dir" ] || previous_release_installed || { say "$name is not installed."; exit 0; }
fi
if [ "$action" = discard-paused ] || [ -n "${TIINY_RESUME_ID:-}" ]; then
    [ -d "$release_dir" ] || fail 'This paused download has changed'
fi
[ ! -L "$root/$name" ] && [ ! -L "$release_dir" ] || fail 'Unexpected link in the agent installation path'
mkdir -p "$release_dir"
exec 9>>"$release_dir/.install.lock"
worker=
reader=
control_closed=0
pause_requested=0
temp=
stage=
cache_owned=0
retain_download=0
checkpoint=0
archive_part="$release_dir/.resume-$checksum"
pause_receipt="$release_dir/.paused-$checksum"
if [ "$kind" = meeting ]; then
    sums="$(dirname -- "$0")/integrations/tiiny-meeting/SHA256SUMS"
    electron_checksum=$(awk '$2 == "electron.zip" {print $1}' "$sums")
    sqlite_checksum=$(awk '$2 == "sqlite.tgz" {print $1}' "$sums")
    [ "${#electron_checksum}" = 64 ] && [ "${#sqlite_checksum}" = 64 ] || fail 'Missing TiinyMeeting release checksums'
    electron_part="$release_dir/.resume-$electron_checksum"
    sqlite_part="$release_dir/.resume-$sqlite_checksum"
fi
case "$kind" in
    meeting) tree=runtime ;;
    tar) tree=package ;;
esac
publish_tree() {
    target="$release_dir/$tree"
    if [ -e "$target" ] || [ -L "$target" ]; then
        [ -d "$target" ] && [ ! -L "$target" ] || fail "Unexpected installation path: $target"
        mv -T -- "$target" "$stage/.incomplete-$tree"
    fi
    mv -T -- "$stage/$tree" "$target"
}
discard_stage() {
    previous="$1/.incomplete-$tree"
    target="$release_dir/$tree"
    # A failed rename or interrupted repair can leave the original tree here.
    if [ -d "$previous" ] && [ ! -L "$previous" ] && [ ! -e "$target" ] && [ ! -L "$target" ]; then
        mv -T -- "$previous" "$target" || return 1
    fi
    rm -rf --one-file-system -- "$1"
}
cleanup() {
    exit_status=$?
    trap '' HUP INT TERM PIPE USR1 USR2
    for pid in "$worker" "$reader"; do
        if [ -n "$pid" ]; then
            kill -TERM "$pid" 2>/dev/null || :
            wait "$pid" 2>/dev/null || :
        fi
    done
    if [ "$checkpoint" = 1 ]; then
        case "$exit_status:$control_closed" in
            75:0|130:0|143:0) retain_download=1 ;;
        esac
        if [ "$retain_download:$control_closed" != 1:0 ]; then
            rm -f -- "$pause_receipt"
            checkpoint=0
        fi
    fi
    if [ "$cache_owned" = 1 ] && { [ "$retain_download" = 0 ] || [ "$control_closed" = 1 ]; }; then
        rm -f -- "$archive_part"
        if [ "$kind" = meeting ]; then rm -f -- "$electron_part" "$sqlite_part"; fi
    fi
    if [ -n "$temp" ]; then rm -f -- "$temp"; fi
    if [ -n "$stage" ]; then discard_stage "$stage"; fi
    if [ "$checkpoint" = 1 ]; then flock -u 9; touch "$root/.inventory-changed"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM PIPE
wait_worker() {
    worker=$1
    [ "$control_closed" = 0 ] || exit 130
    [ "$pause_requested" = 0 ] || save_pause
    result=0
    wait "$worker" || result=$?
    [ "$control_closed" = 0 ] || exit 130
    [ "$pause_requested" = 0 ] || save_pause
    worker=
    return "$result"
}
controlled=0
if [ "$action" = install ] && [ "${TIINY_STORE_CONTROL:-}" = 1 ]; then
    controlled=1
    # Watch the Electron pipe from lock acquisition through its verification handoff.
    trap 'control_closed=1; if [ -n "$worker" ]; then kill -TERM "$worker" 2>/dev/null || :; fi' USR1
    task_id=${TIINY_STORE_TASK_ID:-}
    if [ -n "$task_id" ]; then
        [ "${#task_id}" = 36 ] || fail 'Invalid download ID'
        case "$task_id" in *[!0-9a-f-]*) fail 'Invalid download ID' ;; esac
    fi
    write_checkpoint() {
        receipt_tmp=$(mktemp "$release_dir/.download.XXXXXXXX")
        printf '%s\n%s\n' "$task_id" "$1" > "$receipt_tmp"
        mv -fT -- "$receipt_tmp" "$pause_receipt"
        checkpoint=1
    }
    save_pause() {
        [ "$checkpoint" = 1 ] || exit 130
        IFS= read -r percent || percent=
        case "$percent" in [0-9]|[0-9][0-9]|100) write_checkpoint "$percent" ;; esac
        exit 75
    }
    trap 'pause_requested=1; if [ -n "$worker" ]; then kill -TERM "$worker" 2>/dev/null || :; fi' USR2
    exec 3<&0
    (
        signal=USR1
        if IFS= read -r control; then
            case "$control" in verify) exit 0 ;; pause) signal=USR2 ;; esac
        elif [ -z "$control" ] && [ -n "$task_id" ]; then
            signal=USR2
        fi
        # Signal the installer only while it remains this reader's parent.
        IFS= read -r stat < /proc/self/stat || exit 130
        fields=${stat##*) }
        fields=${fields#* }
        if [ "${fields%% *}" = "$$" ]; then kill -"$signal" "$$" 2>/dev/null || :; fi
        exit 130
    ) <&3 3<&- 9>&- &
    reader=$!
    exec 3<&-
    if ! flock -n 9; then
        printf 'tiiny-install-wait\n' >&2
        while :; do
            [ "$control_closed" = 0 ] && [ "$pause_requested" = 0 ] || exit 130
            # Recheck the control pipe even if cancellation arrived as flock was starting.
            flock -w 0.25 -E 75 9 && break
            lock_status=$?
            [ "$lock_status" = 75 ] || exit "$lock_status"
        done
    fi
elif [ "$action" = discard-paused ]; then
    flock -n 9 || fail 'This download is being changed by another installer'
else
    flock -x 9
fi
if [ "$action" = rollback ]; then
    case "$name" in gauntlet|microagent) ;; *) fail 'Rollback requires a standalone coding agent' ;; esac
    entry_installed && matches_checksum "$entry" || fail 'Install the current release first'
    previous_release_installed || fail 'No verified older release installed'
    prior=${previous_dir##*/}
    receipt=$(mktemp "$release_dir/.receipt.XXXXXXXX")
    printf '%s\n' "$prior" > "$receipt"
    mv -fT "$receipt" "$release_dir/.rollback"
    touch "$root/.inventory-changed"
    say "$name $prior is selected. To return to $version, run: tiinyos agents update $name"
    exit 0
fi
check_part() {
    [ ! -L "$1" ] || fail 'Unexpected file in the saved download'
    [ -e "$1" ] || return 0
    [ -f "$1" ] && [ "$(stat -c '%u:%h:%a' -- "$1")" = "$(id -u):1:600" ] ||
        fail 'Unexpected file in the saved download'
}
check_part "$archive_part"
if [ "$kind" = meeting ]; then check_part "$electron_part"; check_part "$sqlite_part"; fi
check_part "$pause_receipt"
saved_percent=
if [ -n "${TIINY_RESUME_ID:-}" ] || [ "$action" = discard-paused ]; then
    [ -n "${TIINY_RESUME_ID:-}" ] && [ -f "$pause_receipt" ] && [ "$(stat -c '%s' -- "$pause_receipt")" -le 41 ] &&
        { IFS= read -r saved_id && { IFS= read -r saved_percent || saved_percent=; }; } < "$pause_receipt" &&
        [ "$saved_id" = "$TIINY_RESUME_ID" ] || fail 'This paused download has changed'
    case "$saved_percent" in [0-9]|[0-9][0-9]|100) ;; *) saved_percent= ;; esac
fi
[ "$control_closed" = 0 ] && [ "$pause_requested" = 0 ] || exit 130
if [ -f "$pause_receipt" ] && [ "$controlled" = 1 ] && [ -n "$task_id" ]; then
    write_checkpoint "$saved_percent"
elif [ -f "$pause_receipt" ]; then
    rm -- "$pause_receipt"
    touch "$root/.inventory-changed"
fi
cache_owned=1
# SIGKILL skips the exit trap. Only this release's lock holder owns its partials.
for partial in "$release_dir"/.download.???????? "$release_dir"/.unpack.????????; do
    [ -e "$partial" ] && [ ! -L "$partial" ] || continue
    case "${partial##*.}" in *[!A-Za-z0-9]*) continue ;; esac
    owner=$(id -u)
    case "${partial##*/}" in
        .download.*)
            [ -f "$partial" ] || continue
            case "$(stat -c '%u:%h:%a' -- "$partial")" in
                "$owner:1:600"|"$owner:1:700") rm -f -- "$partial" ;;
            esac ;;
        .unpack.*)
            [ "$kind" = meeting ] || [ "$kind" = tar ] || continue
            [ -d "$partial" ] || continue
            case "$(stat -c '%u:%a' -- "$partial")" in
                "$owner:700"|"$owner:2700") discard_stage "$partial" ;;
            esac ;;
    esac
done
[ "$action" != discard-paused ] || exit 0
if [ "$action" = uninstall ]; then
    status=0
    report="$name is not installed."
    if entry_installed || previous_release_installed; then
        report="Removed $name. To bring it back, run: tiinyos agents install $name"
    fi
    case "$name" in
        gauntlet|microagent)
            for prior in "$root/$name"/[0-9]*; do
                if saved_binary "$prior"; then rm -f -- "$prior/$name" "$prior/.verified" "$prior/.rollback"; fi
            done
            rm -f -- "$release_dir/.rollback" "$release_dir/.verified" ;;
    esac
    while [ "$name" != gauntlet ] && [ "$name" != microagent ] && previous_release_installed; do
        [ ! -L "$previous_dir/.install.lock" ] || fail 'Unexpected link in the previous installation'
        (
            flock -x 8
            if previous_release_installed; then rm -rf --one-file-system -- "$previous_payload"; fi
        ) 8>>"$previous_dir/.install.lock"
    done
    if [ "$kind" = appimage ] && [ -d "$release_dir/provider-linux" ]; then
        profile_driver uninstall
    fi
    if [ "$kind" = deb ]; then
        desktop_package uninstall
    elif [ "$kind" = meeting ]; then
        rm -rf -- "$release_dir/runtime"
    elif [ "$kind" = tar ]; then
        rm -rf -- "$release_dir/package"
    elif [ "$name" = memmy ] && [ -f "$release_dir/memmy-install.json" ]; then
        agent_node "$(dirname -- "$0")/memmy.js" uninstall "$release_dir" "$version" || status=$?
    elif entry_installed && [ "$kind" = source ]; then
        can_uninstall || fail "$name is managed by its publisher's installer"
        if [ "$name" = hermes ] && [ -f "$release_dir/hermes-provider-home.json" ]; then hermes_provider uninstall; fi
        "$entry" uninstall --yes
        if entry_installed; then fail "The publisher's uninstaller left $entry installed"; fi
        rm -f -- "$release_dir/launcher.receipt"
    elif [ "$kind" != source ]; then
        rm -f -- "$entry"
    fi
    touch "$root/.inventory-changed"
    [ "$status" != 0 ] || say "$report"
    exit "$status"
fi
check_removal
progress=0
if [ "${TIINY_STORE_PROGRESS:-}" = 1 ] || [ "$controlled" = 1 ]; then progress=1; fi
finish_transfer() {
    if [ "$progress" = 1 ]; then printf '\ntiiny-download-verify\n' >&2; fi
    # The Store retires Cancel before authorizing any installation side effects.
    if [ "$controlled" = 1 ]; then
        read_status=0
        wait "$reader" || read_status=$?
        [ "$pause_requested" = 0 ] || save_pause
        [ "$read_status" = 0 ] || exit 130
        reader=
        if [ "$checkpoint" = 1 ]; then rm -- "$pause_receipt"; checkpoint=0; fi
        unset TIINY_STORE_CONTROL
    fi
}
if [ "$kind" = deb ]; then desktop_package repair-menu; fi
if { [ "$kind" = deb ] || [ "$kind" = tar ] || [ "$kind" = meeting ]; } && entry_installed; then
    say "$name $version is already installed. Run: tiinyos agents run $name"
    exit 0
fi
if [ "$kind" != source ] && [ "$kind" != deb ] && [ -x "$entry" ] && matches_checksum "$entry"; then
    record_binary
    if needs_profile_driver; then
        finish_transfer
        if [ "$progress" = 1 ]; then printf 'tiiny-download-install\n' >&2; fi
        profile_driver prepare "$entry"
    fi
    if [ "$arch" = aarch64 ]; then printf 'Run on Tiiny: %s\n' "$entry"; fi
    printf '%s %s is already installed.' "$name" "$version"
    if [ -t 1 ]; then printf ' Run: tiinyos agents run %s' "$name"; fi
    printf '\n'
    exit 0
fi

temp=$(mktemp "$release_dir/.download.XXXXXXXX")
if [ "$controlled" = 1 ] && [ -n "$task_id" ] && [ "$checkpoint" = 0 ]; then
    write_checkpoint ""
fi
set --
if [ "$progress" = 1 ]; then
    printf 'tiiny-download-start\n' >&2
    set -- --progress-bar
fi
# The Store reads curl's bar. Anyone else gets the launcher's progress line, or one plain
# line per transfer away from a terminal.
fetch_part() {
    set -- "$@" --fail --location --connect-timeout 20 --speed-time 90 --speed-limit 1 \
        --proto '=https' --proto-redir '=https' --write-out '%{response_code}' --output "$part" "$source_url"
    if [ "$controlled" = 1 ]; then
        curl "$@" > "$temp" &
        wait_worker "$!"
    elif [ "$progress" = 1 ]; then
        curl "$@" > "$temp"
    elif [ -t 2 ] && [ "${TERM:-dumb}" != dumb ] && [ -x "$(dirname -- "$0")/fetch" ]; then
        "$(dirname -- "$0")/fetch" curl "$label" "$part" "$@" > "$temp"
    else
        verb=Downloading
        if [ -s "$part" ]; then verb=Resuming; fi
        printf '%s %s from %s\n' "$verb" "$label" "$source_url" >&2
        curl --silent --show-error "$@" > "$temp"
    fi
}
download() {
    part=$1
    expected=${part##*/.resume-}
    source_url=$2
    shift 2
    code=0
    if [ -s "$part" ]; then
        if matches_checksum "$part" "$expected"; then return 0; fi
        if [ "$progress" = 1 ]; then printf 'tiiny-download-resume\n' >&2; fi
        fetch_part "$@" --continue-at - || code=$?
        case "$code:$(cat "$temp")" in
            0:*) if matches_checksum "$part" "$expected"; then return 0; fi ;;
            33:*|36:*|22:416) ;; # The publisher cannot serve this range.
            *) transfer_error "$code"; return "$code" ;;
        esac
        if [ "$progress" = 1 ]; then printf '\ntiiny-download-restart\n' >&2; fi
    elif [ -n "$saved_percent" ] && [ "$progress" = 1 ]; then
        printf 'tiiny-download-fresh-part\n' >&2
    fi
    if [ "$checkpoint" = 1 ] && [ -n "$saved_percent" ]; then
        saved_percent=
        write_checkpoint ""
    fi
    : > "$part"
    fetch_part "$@" || { code=$?; transfer_error "$code"; return "$code"; }
}
transfer_error() {
    case "$1:$(cat "$temp")" in
        5:*|6:*|7:*|16:*|18:*|28:*|52:*|55:*|56:*|92:*|95:*|96:*|22:408|22:429|22:5??)
            if [ -s "$archive_part" ]; then retain_download=1; fi ;;
    esac
}
transfer_range() {
    if [ "$progress" = 1 ]; then printf 'tiiny-download-range %s %s %s\n' "$1" "$2" "$meeting_total_bytes" >&2; fi
}
if [ "$kind" = meeting ]; then
    stage=$(mktemp -d "$release_dir/.unpack.XXXXXXXX")
    # Total transfer includes the Electron runtime and its Linux SQLite binding.
    transfer_range 0 "$meeting_app_bytes"
fi
label="$name $version"
download "$archive_part" "$url" "$@"
if [ "$kind" = meeting ]; then
    transfer_range "$meeting_app_bytes" "$meeting_electron_bytes"
    label='Electron 43.1.1'
    download "$electron_part" 'https://github.com/electron/electron/releases/download/v43.1.1/electron-v43.1.1-linux-x64.zip' "$@"
    transfer_range "$((meeting_app_bytes + meeting_electron_bytes))" "$meeting_sqlite_bytes"
    label='SQLite 12.12.0'
    download "$sqlite_part" 'https://github.com/WiseLibs/better-sqlite3/releases/download/v12.12.0/better-sqlite3-v12.12.0-electron-v148-linux-x64.tar.gz' "$@"
fi
finish_transfer
mv -fT -- "$archive_part" "$temp"
matches_checksum "$temp" || fail "Checksum mismatch for $name $version"
if [ "$kind" = meeting ]; then
    mv -T -- "$electron_part" "$stage/electron.zip"
    mv -T -- "$sqlite_part" "$stage/sqlite.tgz"
fi
if [ "$progress" = 1 ]; then printf 'tiiny-download-install\n' >&2; fi
case "$name" in
    tiiny-meeting)
        sh "$(dirname -- "$0")/integrations/tiiny-meeting/install.sh" "$stage" "$temp"
        publish_tree ;;
    opencode|pi)
        stage=$(mktemp -d "$release_dir/.unpack.XXXXXXXX")
        mkdir "$stage/package"
        if [ "$name" = pi ]; then
            tar -xzf "$temp" -C "$stage/package" --strip-components=1
        else
            tar -xzf "$temp" -C "$stage/package" opencode
        fi
        test -f "$stage/package/$name" && test -x "$stage/package/$name" || fail "Missing executable in $name archive"
        publish_tree ;;
    goose|cline)
        TIINY_APP_ARCHIVE="$temp" TIINY_7ZZ="${TIINY_7ZZ:-$(dirname -- "$0")/7zz}" desktop_package install ;;
    hermes)
        HERMES_REPO_URL=https://github.com/NousResearch/hermes-agent.git \
            bash "$temp" --commit a6a705983d77be85fa50121eb5f7768f4f6c321d --non-interactive --include-desktop ;;
    memmy)
        agent_node "$(dirname -- "$0")/memmy.js" install "$release_dir" "$version" "$temp" ;;
    *)
        chmod 700 "$temp"
        if needs_profile_driver; then profile_driver prepare "$temp"; fi
        mv -fT "$temp" "$entry" ;;
esac
entry_installed || fail "Installer did not provide $entry"
record_binary
if [ "$name" = hermes ]; then
    hermes_launcher_identity > "$temp"
    mv -fT -- "$temp" "$release_dir/launcher.receipt"
fi
# Wake an open Store after publishing the executable.
touch "$root/.inventory-changed"
if [ "$arch" = aarch64 ]; then
    printf 'Installed %s %s. Run on Tiiny: %s\n' "$name" "$version" "$entry"
    exit 0
fi
outcome=Installed
if [ "$requested" = update ] && [ -t 1 ]; then outcome=Updated; fi
printf '%s %s %s. Run: tiinyos agents run %s\n' "$outcome" "$name" "$version" "$name"
