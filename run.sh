#!/usr/bin/env bash
# ante-json — the single entry point. Everything goes through here.
#
#   ./run.sh              build + run every lane
#   ./run.sh asan         the same, under AddressSanitizer, with leak detection ON
#   ./run.sh fuzz 10000   the mutation-fuzz lane (J6; stubbed until then)
#
# The order of the steps below is not arbitrary — each one is a gate that has to hold before the
# next one means anything:
#
#   1. the vendored Util files are unmodified          (else the library is not liftable)
#   2. no library code imports the test modules        (same reason — the firewall)
#   3. the Rust micro-shim builds                      (the library's only FFI surface)
#   4. the serde_json oracle builds                    (the differential lane's reference)
#   5. the corpus manifest is fresh                    (what the runner walks)
#   6. the staticlib is on the ante link line
#   7. per-lane cc flags (asan) go to the cc shim
#   8. the Ante project builds
#   9. THE BINARY ACTUALLY EXISTS — `ante build` exits 0 even when its cc step fails
#      (JSON_PLAN §10), so a green exit code here proves nothing at all
#  10. run it
#  11. clean up the build artifacts, propagate the runner's status
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/scripts/lib.sh"

mode="${1:-plain}"
fuzz_n="${2:-10000}"
case "$mode" in
plain | asan | fuzz) ;;
*)
    echo "usage: run.sh [plain|asan|fuzz N]" >&2
    exit 2
    ;;
esac

fail() {
    echo "run.sh: $*" >&2
    exit 1
}

# 1 — the vendored files are byte-for-byte upstream (VENDOR.md: an upstream bug is an upstream fix)
"$here/scripts/sync-vendor.sh" --check

# 2 — the library/test firewall. Nothing in the compiler enforces this; this grep does. It is what
#     keeps src/Json + src/Util liftable into an application tree as-is (JSON_PLAN §8.1).
if grep -rn 'AnteJson\.Tests' "$here/src/Json" "$here/src/Util"; then
    fail "FIREWALL BREACH — library code imports AnteJson.Tests (see the lines above).
  src/Json/** and src/Util/** must never depend on test-only modules; that is what lets the
  library be lifted out of this repo unchanged. Move the helper, or invert the dependency."
fi
echo "==> firewall: clean (no AnteJson.Tests imports in src/Json, src/Util)"

# 2b — ... and the firewall grep only proves nobody *wrote the import*. The lift rehearsal proves
#      the library actually builds and runs with no src/Tests/ in the tree at all, which is the
#      claim JSON_PLAN Appendix A makes and the one that is expensive to discover is false. Runs
#      after the shim is built (below) — see step 8b.

# 3 — the micro-shim staticlib: the library's only FFI surface. No deps, so --offline always works.
cargo_lib "$here/src/Json/rust" --offline
shim_lib="$here/src/Json/rust/target/debug/libante_json.a"
[ -f "$shim_lib" ] || fail "no $shim_lib after cargo build"

# 4 — the differential oracle (serde_json, vendored: `cargo vendor` was run once, and committed)
cargo_lib "$here/tests/oracle" --offline
oracle="$here/tests/oracle/target/debug/json-oracle"
[ -x "$oracle" ] || fail "no $oracle after cargo build"

# 5 — the corpus manifest the Ante runner walks
find "$here/tests/corpus" -type f | sort > "$here/tests/corpus.manifest"
echo "==> corpus: $(wc -l < "$here/tests/corpus.manifest") files"

# Oracle smoke test (J0 Task 10.3): the oracle agrees with the corpus's own naming convention on
# one known-good and one known-bad file. If this is wrong, every verdict the oracle gives from J1
# on is suspect, and it is cheaper to find out here.
suite="$here/tests/corpus/JSONTestSuite/test_parsing"
[ "$("$oracle" parse "$suite/y_array_empty.json")" = OK ] || fail "oracle: y_array_empty.json is not OK"
[ "$("$oracle" parse "$suite/n_array_comma_and_number.json")" = ERR ] || fail "oracle: n_array_comma_and_number.json is not ERR"
echo "==> oracle: smoke ok (y_ parses, n_ rejects)"

# 6 — the env var the Ante codegen reads to extend the link line
export ANTE_LINK_ARGS="$shim_lib -lpthread -ldl -lm"

# 7 — per-lane cc flags, injected into both the compile of the generated C and the link by the shim
if [ "$mode" = asan ]; then
    export JSON_CC_FLAGS="$JSON_ASAN_CC_FLAGS"
fi

# 8 — build the Ante project (through the cc shim, always)
ante_build "$here"

# 9 — ... and CHECK THE BINARY EXISTS. `ante build` exits 0 even when its cc step fails, so this
#     is the only thing standing between a broken build and a "passing" run of a stale binary.
bin="$here/AnteJson"
[ -x "$bin" ] || fail "ante build produced no binary at $bin (it exits 0 even when cc fails — JSON_PLAN §10).
  Re-run and read the cc output above."

# 8b — the lift rehearsal (J6 Task 3). Plain mode only: it builds a second Ante project from
#      scratch, and doing that under ASan too would double the build cost to prove the same thing.
if [ "$mode" != asan ]; then
    mkdir -p "$here/tests/tmp"
    "$here/scripts/lift-check.sh" > "$here/tests/tmp/lift-check.log" 2>&1 || {
        cat "$here/tests/tmp/lift-check.log" >&2
        fail "the lift rehearsal failed — the library no longer builds without src/Tests/ (Appendix A)"
    }
    tail -1 "$here/tests/tmp/lift-check.log"
fi

# 10 — run the lane. Leak detection is ON: this library has an explicit jd_free and no excuse to
#      leak (there is no drop glue in this compiler, so the discipline is entirely on us).
status=0
cd "$here"

# `run` — invoke the runner, under ASan when that is the lane.
run() {
    if [ "$mode" = asan ]; then
        ASAN_OPTIONS=detect_leaks=1 "$bin" "$@"
    else
        "$bin" "$@"
    fi
}

# `fuzz_preserve WHY MESSAGE [CASE-FILE]` — keep a failing fuzz case and everything needed to work
# on it. Defaults to the case that was under the parser when it died (the runner writes it before
# every parse, which is what makes a crash or a hang as diagnosable as a disagreement).
#
# tests/fuzz-failures/ is NOT a build artifact — step 11 leaves it alone, on purpose.
fuzz_preserve() {
    local why="$1" msg="$2" case_file="${3:-$tmp/fuzz-current.json}"
    local dir="$here/tests/fuzz-failures" stem
    mkdir -p "$dir"
    stem="$dir/case-$seed-$why"

    if [ -f "$case_file" ]; then
        cp "$case_file" "$stem.json"
    else
        echo "run.sh: no case file at $case_file — nothing to preserve" >&2
        return 0
    fi
    cat > "$stem.txt" <<EOF
seed:    $seed
count:   $fuzz_count
why:     $msg
mode:    $mode
replay:  ./AnteJson parse-one $stem.json      (build first: ./run.sh)
regen:   ./run.sh fuzz $fuzz_count             (JSON_SEED=$seed — same seed, same cases)
EOF
    echo "==> fuzz: FAILURE ($why) — $msg" >&2
    echo "    case preserved at $stem.json (and $stem.txt)" >&2
}

run || status=$?

# 10b — the UTF-8 differential lane (J1, JSON_PLAN §9.2). Everything above tests our validator
#       against *our* idea of Table 3-7. This tests it against somebody else's: Rust's
#       `std::str::from_utf8`, through the oracle — verdict AND byte offset, which is the part a
#       validator gets subtly wrong. Both sweeps compare by diffing two files of verdict lines, so
#       a disagreement names the exact case.
if [ "$status" -eq 0 ]; then
    tmp="$here/tests/tmp"
    mkdir -p "$tmp"

    # (a) every file in the corpus — 387 of them, and JSONTestSuite is full of files that are
    #     invalid UTF-8 on purpose, so this is a real sweep and not a formality.
    run utf8-corpus "$here/tests/corpus.manifest" "$tmp/utf8-corpus.ours" || status=$?
    if [ "$status" -eq 0 ]; then
        : > "$tmp/utf8-corpus.theirs"
        while IFS= read -r f; do
            printf '%s %s\n' "$f" "$("$oracle" utf8 "$f")" >> "$tmp/utf8-corpus.theirs"
        done < "$here/tests/corpus.manifest"

        if diff -u "$tmp/utf8-corpus.theirs" "$tmp/utf8-corpus.ours" > "$tmp/utf8-corpus.diff"; then
            echo "==> utf8 differential (corpus): $(wc -l < "$tmp/utf8-corpus.ours") files agree with Rust std"
        else
            echo "==> utf8 differential (corpus): DISAGREEMENT with std::str::from_utf8" >&2
            echo "    (- = Rust, + = ours; verdict and offset must both match)" >&2
            head -20 "$tmp/utf8-corpus.diff" >&2
            status=1
        fi
    fi

    # (a2) the PARSE differential (J4, JSON_PLAN §9.2). The same shape as the UTF-8 sweep, and the
    #      same reason: every lane above tests the parser against *our* reading of RFC 8259, and
    #      this one tests it against somebody else's. Accept/reject over the entire corpus — the
    #      318 JSONTestSuite cases (y_, n_ and the 35 i_ files the spec leaves to us) plus the 148
    #      UTF-8 files, which are not JSON and must be rejected by both.
    #
    #      Zero disagreements is the bar. There is no whitelist and there is no room for one: a
    #      disagreement is a bug in us or a bug in serde, and either way it gets read, not skipped.
    #      Our side carries the error kind and offset as extra fields; the oracle has no opinion
    #      about those, so the diff compares the first two fields only.
    if [ "$status" -eq 0 ]; then
        run parse-corpus "$here/tests/corpus.manifest" "$tmp/parse-corpus.ours.full" || status=$?
    fi
    if [ "$status" -eq 0 ]; then
        awk '{print $1, $2}' "$tmp/parse-corpus.ours.full" > "$tmp/parse-corpus.ours"
        : > "$tmp/parse-corpus.theirs"
        while IFS= read -r f; do
            printf '%s %s\n' "$f" "$("$oracle" parse "$f")" >> "$tmp/parse-corpus.theirs"
        done < "$here/tests/corpus.manifest"

        if diff -u "$tmp/parse-corpus.theirs" "$tmp/parse-corpus.ours" > "$tmp/parse-corpus.diff"; then
            echo "==> parse differential: $(wc -l < "$tmp/parse-corpus.ours") files agree with serde_json"
        else
            echo "==> parse differential: DISAGREEMENT with serde_json" >&2
            echo "    (- = serde, + = ours). Our kind/offset for the file is in parse-corpus.ours.full" >&2
            head -20 "$tmp/parse-corpus.diff" >&2
            status=1
        fi
    fi

    # (a3) the SERIALIZER's semantic lane (J5 Task 6). The property lane in the runner already
    #      proves parse(ser d) == d — but our parser and our serializer could share a
    #      misunderstanding and agree with each other perfectly while emitting something no other
    #      parser reads the same way. So: every y_ file is parsed and re-serialized three ways
    #      (compact, pretty, ascii_only), and serde_json is asked whether each output still *means*
    #      what the original meant. `compare` re-parses both sides and deep-compares the Values, so
    #      float formatting style and key order are irrelevant — only semantics are compared.
    if [ "$status" -eq 0 ]; then
        rm -rf "$tmp/ser"
        mkdir -p "$tmp/ser"
        run ser-corpus "$here/tests/corpus.manifest" "$tmp/ser" || status=$?
    fi
    if [ "$status" -eq 0 ]; then
        ser_n=0
        ser_diff=0
        while IFS= read -r f; do
            base="$(basename "$f")"
            case "$base" in
            y_*.json) ;;
            *) continue ;;
            esac
            for suffix in "" .pretty .ascii; do
                ours="$tmp/ser/$base$suffix"
                if [ ! -f "$ours" ]; then
                    echo "==> serializer: no output for $base$suffix" >&2
                    ser_diff=$((ser_diff + 1))
                    continue
                fi
                ser_n=$((ser_n + 1))
                if [ "$("$oracle" compare "$f" "$ours")" != SAME ]; then
                    echo "==> serializer: DIFF — our output for $base$suffix does not mean what the original does" >&2
                    ser_diff=$((ser_diff + 1))
                fi
            done
        done < "$here/tests/corpus.manifest"

        if [ "$ser_diff" -eq 0 ]; then
            echo "==> serializer: $ser_n re-serializations (95 y_ files x compact/pretty/ascii) all SAME to serde_json"
        else
            echo "==> serializer: $ser_diff of $ser_n disagree with serde_json (see above)" >&2
            status=1
        fi
    fi

    # (b) random byte strings. Seeded, and the seed is printed: any failure replays exactly.
    #     The cases go to the oracle in ONE length-prefixed batch file, so a million of them cost
    #     one process spawn rather than a million.
    seed="${JSON_SEED:-20260711}"
    n="${JSON_UTF8_N:-1000000}"
    if [ "$status" -eq 0 ]; then
        echo "==> utf8 differential (random): $n strings, seed $seed  (override: JSON_SEED, JSON_UTF8_N)"
        run utf8-random "$seed" "$n" "$tmp/utf8-random.bin" "$tmp/utf8-random.ours" || status=$?
    fi
    if [ "$status" -eq 0 ]; then
        "$oracle" utf8batch "$tmp/utf8-random.bin" > "$tmp/utf8-random.theirs"
        if diff -u "$tmp/utf8-random.theirs" "$tmp/utf8-random.ours" > "$tmp/utf8-random.diff"; then
            echo "==> utf8 differential (random): all $n agree with Rust std (verdict and offset)"
        else
            echo "==> utf8 differential (random): DISAGREEMENT with std::str::from_utf8" >&2
            echo "    seed $seed; the case index is the first field. Replay:" >&2
            echo "      ./run.sh   (JSON_SEED=$seed JSON_UTF8_N=$n)" >&2
            head -20 "$tmp/utf8-random.diff" >&2
            status=1
        fi
    fi

    # (c) the FUZZ lane (J6, in Ante since J7). Everything above feeds the parser things a human
    #     chose. This feeds it things nobody chose: mutated corpus files, byte flips, spliced seeds,
    #     token swaps, and targeted injections of the fragments that break JSON parsers (truncated
    #     escapes, lone surrogates, overlong UTF-8, digit storms, a thousand open brackets).
    #
    #     Same shape as every lane above, because the mutation stream is a pure function of the seed
    #     and nothing feeds back: the runner generates N cases, parses each one, and writes the batch
    #     plus its own verdicts; the oracle answers the whole batch in one process; we diff.
    #
    #     THREE things fail this lane, and the exit code is what tells them apart:
    #       * a verdict disagreement — the diff below;
    #       * a crash — the runner parses in-process, so it answers or it dies. It exits 0, or 2 when
    #         the lane itself could not run (missing manifest, unwritable file). ANY OTHER nonzero
    #         exit is the parser dying: a segfault, an abort, an ASan finding or a leak;
    #       * a hang — `timeout` below. The depth limit is supposed to make one impossible; this is
    #         where that gets tested rather than asserted.
    #     In the last two cases the bytes that were under the parser are already on disk
    #     (fuzz-current.json, written before every parse), and they get preserved.
    #
    #     Plain and asan run a smoke count as part of the gate; `./run.sh fuzz N` runs N.
    if [ "$status" -eq 0 ]; then
        case "$mode" in
        fuzz) fuzz_count="${JSON_FUZZ_N:-$fuzz_n}" ;;
        *)    fuzz_count="${JSON_FUZZ_N:-1000}" ;;
        esac
        fuzz_timeout="${JSON_FUZZ_TIMEOUT:-300}"

        rc=0
        if [ "$mode" = asan ]; then
            ASAN_OPTIONS=detect_leaks=1 timeout "$fuzz_timeout" \
                "$bin" fuzz "$seed" "$fuzz_count" "$here/tests/corpus.manifest" "$tmp" || rc=$?
        else
            timeout "$fuzz_timeout" \
                "$bin" fuzz "$seed" "$fuzz_count" "$here/tests/corpus.manifest" "$tmp" || rc=$?
        fi

        if [ "$rc" -eq 124 ]; then
            fuzz_preserve "hang" "the parser did not finish in ${fuzz_timeout}s (the depth limit is supposed to make a hang impossible)"
            status=1
        elif [ "$rc" -eq 2 ]; then
            echo "==> fuzz: the lane could not run (see above)" >&2
            status=1
        elif [ "$rc" -ne 0 ]; then
            # Not 2, so not "the lane could not run": the parser died. A leak (ASan) is the one
            # member of this class that is attributed to the *run* rather than to one case, so the
            # preserved case is the last one parsed and need not be the culprit — halve JSON_FUZZ_N
            # to bisect. A signal or an abort really is the preserved case.
            fuzz_preserve "exit-$rc" "the runner exited $rc — a crash, an abort, an ASan finding or a leak, never a verdict"
            status=1
        fi
    fi

    # ... and the verdict diff. No whitelist, and no room for one: if serde_json and this library
    # disagree about whether some bytes are JSON, one of them is wrong. Find out which.
    if [ "$status" -eq 0 ]; then
        "$oracle" parsebatch "$tmp/fuzz-cases.bin" > "$tmp/fuzz.theirs"
        if diff -u "$tmp/fuzz.theirs" "$tmp/fuzz.ours" > "$tmp/fuzz.diff"; then
            echo "==> fuzz: $fuzz_count cases, zero disagreements, zero crashes, zero hangs"
        else
            echo "==> fuzz: DISAGREEMENT with serde_json (- = serde, + = ours)" >&2
            head -10 "$tmp/fuzz.diff" >&2
            # The first differing case index, straight out of the diff — the case files are indexed.
            idx="$(awk '/^\+[0-9]/ { print substr($1, 2); exit }' "$tmp/fuzz.diff")"
            if [ -n "$idx" ] && "$bin" fuzz-case "$tmp/fuzz-cases.bin" "$idx" "$tmp/fuzz-bad.json"; then
                fuzz_preserve "disagree-$idx" "case $idx: we said $(awk -v i="$idx" '$1 == i { print $2 }' "$tmp/fuzz.ours"), serde_json said $(awk -v i="$idx" '$1 == i { print $2 }' "$tmp/fuzz.theirs")" "$tmp/fuzz-bad.json"
            fi
            status=1
        fi
    fi
fi

# 11 — clean up; the binary and the generated C are build artifacts, not deliverables. A preserved
#      fuzz failure is NOT an artifact: tests/fuzz-failures/ survives on purpose.
rm -f "$here/AnteJson" "$here/a.out.c"
exit "$status"
