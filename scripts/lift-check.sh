#!/usr/bin/env bash
# The lift rehearsal (J6 Task 3) — proof, not assertion, that the library leaves this repo whole.
#
#     ./scripts/lift-check.sh          # run.sh runs this on every build
#
# JSON_PLAN Appendix A says `src/Json/` and `src/Util/` drop into a larger Ante application tree
# unchanged. That claim is cheap to make and easy to break: one `import AnteJson.Tests.Runner` in a
# library file, one test-only helper leaking into `Ser.an`, and the library only builds *here*,
# next to its own test suite. Nothing in the compiler stops it — the firewall grep in run.sh is
# one guard, and this is the other, stronger one.
#
# So: build a throwaway Ante project in a scratch directory containing **only** the library plus a
# twenty-line consumer, with `src/Tests/` nowhere in sight, and run it. If the library needs
# anything from the test tree, the compiler says so here instead of six months from now in
# somebody else's repo.
#
# Two mechanical details that are easy to get wrong:
#   * the consumer needs the Rust micro-shim on its link line — the library's only FFI surface;
#   * a symlinked *directory* is NOT traversed by the compiler's file discovery, while symlinked
#     *files* inside a real directory are. So the tree is real directories of symlinked files.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
. "$here/scripts/lib.sh"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# The library, and nothing else. Real directories; symlinked files.
mkdir -p "$work/src/Json" "$work/src/Util/Unicode"
for f in "$here"/src/Json/*.an; do ln -s "$f" "$work/src/Json/$(basename "$f")"; done
for f in "$here"/src/Util/*.an; do ln -s "$f" "$work/src/Util/$(basename "$f")"; done
for f in "$here"/src/Util/Unicode/*.an; do ln -s "$f" "$work/src/Util/Unicode/$(basename "$f")"; done
# The lifted library files import their own crate as `AnteJson.*` (an Ante crate must be referenced
# by an Uppercase name — there is no longer a universal `Local`), so the consumer project that
# hosts them has to be named `AnteJson` too, or those internal imports would not resolve.
echo 'name = "AnteJson"' > "$work/ante.toml"

# The consumer: one parse -> inspect -> build -> serialize -> free round trip. Nothing exotic — the
# point is that this is all a consumer needs to know, and that none of it reaches for a test module.
cat > "$work/src/main.an" <<'ANTE'
// A consumer of ante-json, in a project that has never heard of its test suite.
import Std.Vec.Vec, empty, push, len, drop_vec
import Std.C.exit
import AnteJson.Json.Value.JsonDoc, JsonErr, drop_jsondoc, jd_free, jd_new, err_kind, err_offset,
    jt_obj, jt_i64, jd_tag, jd_obj_get, jd_as_i64, jd_str,
    jd_mk_obj, jd_mk_i64, jd_mk_str, jd_obj_push, jd_eq
import AnteJson.Json.Parse.parse_opts_default, jd_parse
import AnteJson.Json.Ser.jd_ser, jd_ser_pretty
import AnteJson.Util.Bytes.ByteSlice, bs_from_string

fail (msg: String): Unit =
    print "lift-check: "
    println msg
    exit 1

main () =
    // 1. parse
    text = "{\"id\":9007199254740993,\"name\":\"ante\"}"
    match jd_parse (bs_from_string (ref text)) (parse_opts_default ())
    | Error e ->
        k = err_kind (ref e)
        fail "the document did not parse (kind ${k})"
    | Ok (doc, root) ->
        // 2. inspect — 2^53+1 survives as an exact integer, which is the whole point of the DOM
        if jd_tag (ref doc) root != jt_obj () then fail "root is not an object"
        match jd_obj_get (ref doc) root (ref "id")
        | None -> fail "no `id` key"
        | Some id ->
            if jd_as_i64 (ref doc) id != 9007199254740993 then fail "2^53+1 did not survive"

        // 3. serialize, and re-parse: the round-trip property, from outside the library
        match jd_ser (ref doc) root
        | Error _ -> fail "the document did not serialize"
        | Ok out ->
            var text2 = out
            match jd_parse (bs_from_string (ref text2)) (parse_opts_default ())
            | Error _ -> fail "our own output did not re-parse"
            | Ok (doc2, root2) ->
                if not (jd_eq (ref doc) root (ref doc2) root2) then fail "the round trip lost data"
                jd_free doc2
            print "lift-check: "
            println text2
            Drop.drop (mut text2)

        jd_free doc

    // 4. build a document by hand, serialize it, free it
    var d = jd_new ()
    obj = jd_mk_obj (mut d)
    n = jd_mk_i64 (mut d) 42
    match jd_obj_push (mut d) obj (ref "answer") n
    | Error _ -> fail "could not push a key"
    | Ok _ -> ()
    match jd_ser_pretty (ref d) obj 2
    | Error _ -> fail "the hand-built document did not serialize"
    | Ok pretty ->
        var p = pretty
        print "lift-check: "
        println p
        Drop.drop (mut p)
    jd_free d

    println "lift-check: ok — the library builds and runs with no src/Tests/ in the tree"
ANTE

# The shim: the library's only FFI surface, and the consumer links it exactly as this repo does.
shim="$here/src/Json/rust/target/debug/libante_json.a"
[ -f "$shim" ] || { echo "lift-check: no shim at $shim (run ./run.sh once)" >&2; exit 1; }
export ANTE_LINK_ARGS="$shim -lpthread -ldl -lm"

ante_build "$work"
# `ante build` exits 0 even when its cc step fails (AGENTS.md) — so check the binary, not the code.
[ -x "$work/AnteJson" ] || {
    echo "lift-check: FAILED — the library did not build outside this repo (no binary produced)." >&2
    echo "  Most likely a library file now imports something from src/Tests/, or a helper the" >&2
    echo "  library needs still lives there. That breaks JSON_PLAN Appendix A." >&2
    exit 1
}

"$work/AnteJson"
echo "==> lift rehearsal: the library builds and runs in a bare project (no src/Tests/)"
