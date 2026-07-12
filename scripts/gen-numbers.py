#!/usr/bin/env python3
"""Regenerate tests/corpus/numbers.txt — the number-conversion vectors (J4 Task 3).

    ./run.sh                       # once, to build the oracle
    python3 scripts/gen-numbers.py # writes tests/corpus/numbers.txt

The lexemes are ours (LEXEMES, below). The *expectations* come from two places:

  * the **tag** (i64 / u64 / f64) is decision D2, restated here as code — integer-shaped and in
    range gets an integer tag, a `.`/`e`/`E` or an overflowing integer gets f64, `-0` gets f64;
  * the **bits** come from a correctly-rounded decimal->binary conversion, which is what
    `float()` is: CPython parses through its own David-Gay-style dtoa, an implementation entirely
    independent of the Rust `dec2flt` our shim calls. So an f64 row really is a differential.

Why not generate the whole file from serde_json, which is the behavioral contract everywhere else
in this repo (JSON_PLAN §1)? Because on two of these vectors **serde_json is wrong**, and the plan
(§6.2) names one of them as a required case with the correctly-rounded answer spelled out. See
SERDE_DIVERGES. We still run the oracle over every row and *assert* that the disagreements are
exactly those two — a new one is a finding, and it should stop the build, not be quietly absorbed.
"""

import pathlib
import struct
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORACLE = ROOT / "tests/oracle/target/debug/json-oracle"
OUT = ROOT / "tests/corpus/numbers.txt"

# 400 digits, and 400 *significant* digits: the big-decimal fallback in a decimal->binary
# converter, and proof that nothing in the lexer is quadratic. The integer overflows f64
# (~1e399); the other two stay in range.
LONG_INT = "1234567890" * 40
LONG_FRAC = "0." + "1234567890" * 40
LONG_SIG = "1." + "2345678901" * 40 + "e-100"

LEXEMES = [
    # --- the i64 spine -----------------------------------------------------------------------
    "0", "1", "-1", "42", "-42", "100", "-100", "1000000", "-1000000",
    "9007199254740992", "9007199254740993", "-9007199254740993",  # 2^53, 2^53+1: f64 cannot tell
    "1234567890123456789", "-1234567890123456789",                # these two apart. i64 can.
    "9223372036854775806", "9223372036854775807",                 # i64 max
    "-9223372036854775807", "-9223372036854775808",               # i64 min: the negative-accumulate case
    # --- the u64 shelf -----------------------------------------------------------------------
    "9223372036854775808", "9223372036854775809",                 # one past i64 max -> u64
    "12345678901234567890",
    "18446744073709551614", "18446744073709551615",               # u64 max
    # --- past u64: integers become floats -----------------------------------------------------
    "18446744073709551616", "99999999999999999999", "100000000000000000000",
    "-9223372036854775809", "-18446744073709551615", "-99999999999999999999",
    LONG_INT,                                                     # 400 digits -> past f64 max
    # --- zero, and its disguises ---------------------------------------------------------------
    "-0", "0.0", "-0.0", "0e0", "-0e-1", "0e-500", "0E0", "-0.0e0",
    "0e999999999999999999",                                       # a zero with a wild exponent is zero
    # --- a dot or an exponent makes it a float, even when the value is integral -----------------
    "1e2", "1E+2", "1e-2", "1E2", "1e0", "1e1", "1e-1", "100.0", "-100.0", "1.0", "2.0",
    # --- the decimals people actually write ----------------------------------------------------
    "0.1", "0.2", "0.3", "-0.1", "1.5", "2.5", "3.141592653589793", "2.718281828459045",
    "123456789.123456789e-10", "1.2e+3", "1.2E-3", "6.02214076e23", "6.626e-34",
    # --- f64 max, and the ulp on either side ---------------------------------------------------
    "1.7976931348623157e308", "-1.7976931348623157e308",
    "1.7976931348623158e308",                                     # exact value > DBL_MAX, but below
    "-1.7976931348623158e308",                                    # the midpoint: rounds *down*, finite
    "1.7976931348623159e308", "-1.7976931348623159e308",          # past the midpoint: inf -> RANGE
    "1e308", "1e309", "-1e309",
    "0.017976931348623157e310",                                   # DBL_MAX, spelled the hard way
    "1e99999999999999999999",                                     # exponent past every integer type
    # --- the subnormal floor, and the halfway pair that decides the rounding mode ---------------
    "5e-324", "4.9e-324", "4.9406564584124654e-324",              # min subnormal, three ways
    "2.4703282292062327e-324",                                    # below 2^-1075 -> rounds to 0
    "2.4703282292062328e-324",                                    # above it      -> rounds to 5e-324
    "9.881312916824931e-324", "1e-323", "1e-320",
    # --- the two numbers that used to hang production runtimes ----------------------------------
    "2.2250738585072011e-308",                                    # PHP: strtod infinite loop
    "2.2250738585072012e-308",                                    # Java: Double.parseDouble hang
    "2.2250738585072013e-308", "2.2250738585072014e-308",         # min normal
    "2.225073858507201e-308",                                     # max subnormal
    "1.1125369292536007e-308",
    # --- underflow is correct rounding, not an error --------------------------------------------
    "1e-308", "1e-400", "-1e-400", "1e-10000", "-1e-10000", "1e-45", "1.4e-45",
    # --- rounding torture (the strtod literature) -----------------------------------------------
    "0.4999999999999999", "0.5000000000000001", "1.0000000000000002", "1.000000000000000005",
    "1.0000000000000005", "8.98846567431158e307", "8.988465674311580536566000e307",
    "7.8459735791271921e65", "3.5844466002796428e298",
    "1e16", "1e17", "1e18", "1e22", "1e23",                       # 1e23 is the classic near-tie
    "2.2e-308", "1.0e-2", "123456789012345678901234567890",
    LONG_FRAC, LONG_SIG,
]

# Lexemes where serde_json is allowed to disagree with a correctly-rounded conversion. It is empty,
# and it stays empty — but the machinery is worth keeping, because getting it to be empty was the
# whole story of this file.
#
# Written against serde_json's *default* features, six of these vectors disagreed. Default serde
# parses floats best-effort: it accumulates the mantissa in an f64 and scales by a power of ten,
# which is fast and lands within one ulp. So it came back one ulp *high* on `6.626e-34`, `1e-45`,
# `2.2250738585072011e-308` (the PHP hang number) and `8.988465674311580536566000e307`, one ulp
# *low* on `2.4703282292062328e-324`, and it called `1.7976931348623158e308` out of range when the
# correct rounding is exactly DBL_MAX. Exact rational arithmetic (Fraction, no floats) says serde's
# default is wrong in all six; CPython's dtoa and Rust's dec2flt both say so too.
#
# We cannot follow serde there — D3 chose Rust's `from_str` precisely so this library is correctly
# rounded, and §6.2 names the halfway pair as a required vector with the right answer spelled out.
# The fix was to the *oracle*, not to the expectations: `tests/oracle/Cargo.toml` now enables
# serde's `float_roundtrip` feature, which swaps in its correctly-rounded `lexical` module. With
# that, serde agrees on every row, and a new entry appearing here is a finding — investigate it,
# do not silence it.
SERDE_DIVERGES = {}

I64_MIN, I64_MAX, U64_MAX = -(2**63), 2**63 - 1, 2**64 - 1


def expect(lexeme):
    """(tag, bits) for a grammar-valid JSON number lexeme. tag is i64|u64|f64|RANGE (D2, D4)."""
    if any(c in lexeme for c in ".eE"):
        return f64_expect(lexeme)

    v = int(lexeme)
    if v == 0 and lexeme.startswith("-"):
        return f64_expect(lexeme)               # -0: no integer tag has a signed zero
    if I64_MIN <= v <= I64_MAX:
        return ("i64", v & U64_MAX)             # the payload word is two's complement
    if 0 < v <= U64_MAX:
        return ("u64", v)
    return f64_expect(lexeme)                   # past u64: it is a float now


def f64_expect(lexeme):
    v = float(lexeme)                           # correctly rounded, and not by Rust
    if v in (float("inf"), float("-inf")):
        return ("RANGE", 0)                     # a finite lexeme that overflows f64 (D4)
    return ("f64", struct.unpack("<Q", struct.pack("<d", v))[0])


def oracle(lexeme):
    if not ORACLE.is_file():
        sys.exit(f"no oracle at {ORACLE} — run ./run.sh once to build it")
    tag, bits = subprocess.run(
        [ORACLE, "f64bits", lexeme], capture_output=True, text=True, check=True
    ).stdout.split()
    return ("RANGE", 0) if tag == "err" else (tag, int(bits))


def main():
    rows, divergences = [], {}
    for lx in LEXEMES:
        mine, theirs = expect(lx), oracle(lx)
        if mine != theirs:
            divergences[lx] = (mine, theirs)
        rows.append((lx, *mine))

    # A disagreement with serde is a *finding*, and the only two we know about are serde bugs. A
    # third one means either serde changed or a lexeme above is not what I think it is — either
    # way, look at it. Do not extend this list to make the script pass.
    unexpected = set(divergences) - set(SERDE_DIVERGES)
    missing = set(SERDE_DIVERGES) - set(divergences)
    if unexpected or missing:
        for lx in sorted(unexpected):
            (mt, mb), (ot, ob) = divergences[lx]
            print(f"NEW divergence: {lx}\n  correct: {mt} {mb}\n  serde:   {ot} {ob}", file=sys.stderr)
        for lx in sorted(missing):
            print(f"serde no longer diverges on {lx} — drop it from SERDE_DIVERGES", file=sys.stderr)
        sys.exit("gen-numbers: serde_json's disagreements are not the ones on record")
    print(f"==> oracle agrees with correct rounding on all {len(LEXEMES)} lexemes")

    with OUT.open("w") as f:
        print("# Number conversion vectors (JSON_PLAN §6.2, J4 Task 3) — GENERATED, do not hand-edit.", file=f)
        print("#", file=f)
        print("#   python3 scripts/gen-numbers.py", file=f)
        print("#", file=f)
        print("# <lexeme>TAB<tag>TAB<payload-bits-as-decimal-u64>, tag = i64 | u64 | f64 | RANGE.", file=f)
        print("# The bits are the DOM payload word verbatim: two's complement for i64, the value for u64,", file=f)
        print("# f64::to_bits() for f64 — so every row is exact and a one-ulp rounding change is a failing", file=f)
        print("# diff. A RANGE row carries no bits: it must be rejected with ek_number_range (D4).", file=f)
        print("#", file=f)
        print("# Tags are decision D2; bits are a correctly-rounded conversion (CPython's dtoa, an", file=f)
        print("# implementation independent of the Rust dec2flt our shim calls). Every row is cross-checked", file=f)
        print("# against serde_json — with its `float_roundtrip` feature on, without which serde is up to one", file=f)
        print("# ulp off on six of these and the generator says so (see SERDE_DIVERGES).", file=f)
        for lx, tag, bits in rows:
            print(f"{lx}\t{tag}\t{bits}", file=f)

    print(f"==> wrote {OUT.relative_to(ROOT)} ({len(rows)} vectors, "
          f"{sum(1 for r in rows if r[1] == 'RANGE')} RANGE)")


if __name__ == "__main__":
    main()
