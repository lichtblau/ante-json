#!/usr/bin/env bash
# The vendored Util modules (JSON_PLAN §8.2) — verify, or re-copy from upstream.
#
#   sync-vendor.sh --check          re-hash the vendored files against scripts/vendor.sha256;
#                                   exit non-zero on any drift. run.sh runs this first.
#   sync-vendor.sh --sync [SRC]     re-copy them from an upstream Ante tree and rewrite the
#                                   hash manifest. SRC defaults to $ANTE_UPSTREAM, i.e. the
#                                   directory holding src/Util/Bytes.an (the `pc` project).
#
# These files are COPIES, kept byte-for-byte identical to upstream, module paths included.
# Do not edit them here — an upstream bug is an upstream fix (see VENDOR.md).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
manifest="$here/vendor.sha256"

# The vendored files, relative to the repo root — identical relative paths upstream.
files=(
    src/Util/Bytes.an
    src/Util/Unicode/Utf8.an
)

usage() { echo "usage: sync-vendor.sh --check | --sync [UPSTREAM_DIR]" >&2; exit 2; }

case "${1:---check}" in
--check)
    cd "$root"
    if sha256sum --quiet --check "$manifest"; then
        echo "sync-vendor: vendored files unmodified (${#files[@]} files)"
    else
        echo "sync-vendor: VENDORED FILES MODIFIED — see VENDOR.md: do not edit them." >&2
        echo "  An upstream bug is an upstream fix. To adopt a new upstream version:" >&2
        echo "      scripts/sync-vendor.sh --sync /path/to/ante/pc   # then update VENDOR.md" >&2
        exit 1
    fi
    ;;
--sync)
    src="${2:-${ANTE_UPSTREAM:-}}"
    [ -n "$src" ] || { echo "sync-vendor: no upstream (pass a dir or set ANTE_UPSTREAM)" >&2; usage; }
    [ -f "$src/${files[0]}" ] || { echo "sync-vendor: $src/${files[0]} not found" >&2; exit 1; }
    for f in "${files[@]}"; do
        mkdir -p "$root/$(dirname "$f")"
        cp -p "$src/$f" "$root/$f"
        echo "sync-vendor: copied $f"
    done
    ( cd "$root" && sha256sum "${files[@]}" > "$manifest" )
    echo "sync-vendor: rewrote $(basename "$manifest") — update VENDOR.md's commit/date/hashes."
    ;;
*)
    usage
    ;;
esac
