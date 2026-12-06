#!/bin/sh
# Loaded by agents.sh for the catalog release that supports Pi's managed updater.
select_pi_release() {
    package=$release_dir/package
    PI_MANAGED_INSTALL_ROOT=$package/.pi-managed
    [ ! -L "$root/$name" ] && [ ! -L "$release_dir" ] && [ ! -L "$package" ] &&
        [ ! -L "$PI_MANAGED_INSTALL_ROOT" ] || fail 'Unexpected link in the Pi installation'
    if [ ! -d "$PI_MANAGED_INSTALL_ROOT" ]; then
        (
            flock -x 9
            if [ -d "$PI_MANAGED_INSTALL_ROOT" ]; then exit 0; fi
            [ -x "$package/pi" ] && [ ! -L "$package" ] && [ ! -L "$PI_MANAGED_INSTALL_ROOT" ] || exit 1
            stage=$(mktemp -d "$release_dir/.unpack.XXXXXXXX")
            trap 'rm -rf --one-file-system -- "$stage"' EXIT
            mkdir "$stage/releases"
            # Publish the complete layout at once. The original archive stays runnable during migration.
            if ! cp -al -- "$package" "$stage/releases/${version#v}"; then
                rm -rf --one-file-system -- "$stage/releases/${version#v}"
                cp -a -- "$package" "$stage/releases/${version#v}"
            fi
            printf '%s\n' "${version#v}" > "$stage/current-version"
            printf '%s\n' '{"kind":"pi-managed-install","schemaVersion":1,"layout":"releases-v1"}' > "$stage/managed-install.json"
            mv -T -- "$stage" "$PI_MANAGED_INSTALL_ROOT"
        ) 9>>"$release_dir/.install.lock"
    fi
    active_pi_release
    export PI_MANAGED_INSTALL_ROOT
    unset PI_PACKAGE_DIR ELECTRON_RUN_AS_NODE
}

active_pi_release() {
    [ ! -L "$PI_MANAGED_INSTALL_ROOT" ] && [ ! -L "$PI_MANAGED_INSTALL_ROOT/current-version" ] &&
        [ -f "$PI_MANAGED_INSTALL_ROOT/current-version" ] && [ "$(stat -c %s -- "$PI_MANAGED_INSTALL_ROOT/current-version")" -le 128 ] || fail 'Invalid active Pi release pointer'
    pi_version=$(cat "$PI_MANAGED_INSTALL_ROOT/current-version") || fail 'Missing active Pi release'
    case "$pi_version" in ''|*[!0-9A-Za-z.+-]*) fail 'Invalid active Pi release' ;; esac
    printf '%s\n' "$pi_version" | LC_ALL=C grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$' || fail 'Invalid active Pi release'
    pi_release=$PI_MANAGED_INSTALL_ROOT/releases/$pi_version
    entry=$pi_release/node_modules/.bin/pi
    if [ ! -x "$entry" ]; then entry=$pi_release/pi; fi
    [ -f "$entry" ] && [ -x "$entry" ] || fail 'The active Pi release is missing'
    case "$(realpath -e -- "$entry")" in
        "$(realpath -e -- "$PI_MANAGED_INSTALL_ROOT")/releases/$pi_version/"*) ;;
        *) fail 'Unexpected executable outside the active Pi release' ;;
    esac
}
