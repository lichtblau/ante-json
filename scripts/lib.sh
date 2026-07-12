# scripts/lib.sh — shared plumbing for run.sh and the test lanes. Source, don't run:
#     . "$(dirname "$0")/scripts/lib.sh"
#
# Every ante build in this repo goes through ante_build so the checked-in cc shim
# (scripts/ccshim/cc) is always on PATH — see that file for why.

JSON_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# The compiler: $ANTE if set, else `ante` on PATH. Never a hardcoded home directory —
# ante_build reports the recipe if neither resolves.
ANTE="${ANTE:-$(command -v ante || true)}"

# The standard ASan cc flags. Lanes `export JSON_CC_FLAGS="$JSON_ASAN_CC_FLAGS"` before
# ante_build; the shim applies them to both the compile of the generated C and the link.
# Unlike the upstream tree, leak detection stays ON at run time: this library has an
# explicit jd_free and no excuse to leak.
JSON_ASAN_CC_FLAGS="-fsanitize=address -g"

# ante_build DIR [ANTE_FLAGS...] — run `ante [flags] build` in DIR through the cc shim.
# Per-lane cc flags (asan etc.) go in exported JSON_CC_FLAGS, read by the shim itself.
ante_build() {
    local dir="$1"; shift
    [ -n "$ANTE" ] && [ -x "$ANTE" ] || {
        echo "lib.sh: no ante compiler (set ANTE=/path/to/ante, or put one on PATH)." >&2
        echo "  Build one from an Ante checkout with the C backend:" >&2
        echo "      cargo build --no-default-features   # default features want LLVM 21.1" >&2
        echo "  -> target/debug/ante" >&2
        return 66
    }
    # JSON_REAL_CC must be resolved against the UNmodified PATH — expansions happen
    # before the PATH assignment takes effect in this simple command.
    ( cd "$dir" && JSON_REAL_CC="$(command -v cc)" \
        PATH="$JSON_ROOT/scripts/ccshim:$PATH" "$ANTE" "$@" build )
}

# cargo_lib DIR [CARGO_FLAGS...] — build one Rust crate, quietly.
cargo_lib() {
    local dir; dir="$(cd "$1" && pwd)"; shift
    echo "==> cargo: ${dir#"$JSON_ROOT"/}" >&2
    ( cd "$dir" && cargo build --quiet "$@" )
}
