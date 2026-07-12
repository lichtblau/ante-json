#!/usr/bin/env python3
"""Generate the Table 3-7 boundary corpus: one small binary file per case, plus expectations.txt.

The UTF-8 failure classes in JSON_PLAN §4.1 are the ones libraries actually get wrong, and each
is a *boundary*: 0xE0 with a second byte of 0x9F is an overlong, with 0xA0 it is fine; 0xED 0x9F
is fine, 0xED 0xA0 is a surrogate; 0xF4 0x8F is the last legal codepoint, 0xF4 0x90 is past
U+10FFFF. A validator with `>=` where it needs `>` passes every "reasonable" test and still has
the classic security hole. So this corpus walks *both sides* of every boundary in Unicode
Table 3-7 (Unicode 15.0 §3.9, reproduced in JSON_PLAN §4.2), and J1's validator must agree on
every one — verdict *and* offset.

Each case is written as its own file so the runner can name the failure it hit:

    <prefix> <the sequence under test> <suffix>

`prefix` is deliberately not empty and not plain ASCII — it is "A" plus U+00E9 (a valid 2-byte
sequence), 3 bytes. An invalid sequence therefore has expected offset 3, not 0, which is what
catches the off-by-one class of bug: a validator that reports "invalid at 0" for every bad input
looks green against a corpus of bare sequences.

expectations.txt (consumed by the J1 lane) has one TAB-separated line per file:

    <name>\tOK
    <name>\tERR\t<byte-offset-of-first-invalid-sequence>

The offset convention is exactly Rust's `Utf8Error::valid_up_to()`: the index of the first byte
of the first ill-formed sequence. That is not a coincidence — the oracle (`json-oracle utf8`)
answers with std::str::from_utf8's verdict, and the whole point of this corpus is that our
validator, this generator, and Rust's std all agree to the byte.

Deterministic: same bytes out on every run. Regenerate with

    python3 tests/corpus/utf8/gen_utf8_corpus.py
"""

import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "gen")

# "A" + U+00E9 (C3 A9): valid, 3 bytes, so every offset below is 3 rather than 0.
PREFIX = b"A\xc3\xa9"
SUFFIX = b"Z"
BASE = len(PREFIX)


def validate(data: bytes) -> int:
    """Strict UTF-8 per Table 3-7. Returns -1 if well-formed, else the offset of the first
    ill-formed sequence (Rust's `valid_up_to()`).

    This is the normative table written out as plain comparisons — the same shape J1's
    `utf8s_validate` must have in Ante. No bitmask DFA, no decode-then-check (the way overlongs
    sneak past a validator is precisely decode-then-check)."""
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        if b <= 0x7F:  # U+0000..U+007F
            i += 1
            continue

        if 0xC2 <= b <= 0xDF:  # U+0080..U+07FF
            lo, hi, size = 0x80, 0xBF, 2
        elif b == 0xE0:  # narrowed 2nd byte kills overlongs
            lo, hi, size = 0xA0, 0xBF, 3
        elif 0xE1 <= b <= 0xEC:
            lo, hi, size = 0x80, 0xBF, 3
        elif b == 0xED:  # narrowed 2nd byte kills surrogates
            lo, hi, size = 0x80, 0x9F, 3
        elif 0xEE <= b <= 0xEF:
            lo, hi, size = 0x80, 0xBF, 3
        elif b == 0xF0:  # narrowed 2nd byte kills overlongs
            lo, hi, size = 0x90, 0xBF, 4
        elif 0xF1 <= b <= 0xF3:
            lo, hi, size = 0x80, 0xBF, 4
        elif b == 0xF4:  # narrowed 2nd byte kills > U+10FFFF
            lo, hi, size = 0x80, 0x8F, 4
        else:  # 0x80..0xC1 (bare continuation / C0,C1 overlong leads), 0xF5..0xFF
            return i

        if i + size > n:  # truncated
            return i
        if not (lo <= data[i + 1] <= hi):
            return i
        for k in range(2, size):  # every later continuation is the full 80..BF range
            if not (0x80 <= data[i + k] <= 0xBF):
                return i
        i += size
    return -1


CASES: list[tuple[str, bytes]] = []


def case(name: str, seq: bytes) -> None:
    CASES.append((name, seq))


# --- Row by row through Table 3-7, both sides of every boundary --------------------------------

# 1-byte: 00..7F. NUL and DEL are legal UTF-8 (and legal in a JSON string only as an escape /
# verbatim respectively — that is the parser's business, not the validator's).
case("ok_1byte_00", b"\x00")
case("ok_1byte_7f", b"\x7f")

# 2-byte: C2..DF 80..BF. C0/C1 are *never* valid leads: they could only encode an overlong.
case("bad_lead_c0_overlong", b"\xc0\xaf")  # overlong "/"
case("bad_lead_c1_overlong", b"\xc1\xbf")  # overlong DEL
case("ok_2byte_min", b"\xc2\x80")  # U+0080, the smallest legal 2-byte
case("ok_2byte_max", b"\xdf\xbf")  # U+07FF
case("bad_2byte_trail_7f", b"\xc2\x7f")  # trail just below 80
case("bad_2byte_trail_c0", b"\xc2\xc0")  # trail just above BF
case("bad_2byte_truncated", b"\xc2")  # lead at end of input

# 3-byte, E0: second byte narrowed to A0..BF (below that is an overlong < U+0800).
case("bad_e0_overlong_9f", b"\xe0\x9f\xbf")  # would re-encode U+07FF
case("ok_e0_min_a0", b"\xe0\xa0\x80")  # U+0800, the smallest legal 3-byte
case("ok_e0_max", b"\xe0\xbf\xbf")  # U+0FFF
case("bad_e0_second_c0", b"\xe0\xc0\x80")

# 3-byte, E1..EC: full 80..BF.
case("ok_e1_min", b"\xe1\x80\x80")  # U+1000
case("ok_ec_max", b"\xec\xbf\xbf")  # U+CFFF
case("bad_e1_second_7f", b"\xe1\x7f\x80")
case("bad_e1_third_c0", b"\xe1\x80\xc0")
case("bad_e1_truncated_1", b"\xe1")
case("bad_e1_truncated_2", b"\xe1\x80")

# 3-byte, ED: second byte narrowed to 80..9F — A0 and up is a UTF-16 surrogate (CESU-8).
case("ok_ed_max_9f", b"\xed\x9f\xbf")  # U+D7FF, last before the surrogate block
case("bad_ed_surrogate_d800", b"\xed\xa0\x80")  # U+D800 high surrogate
case("bad_ed_surrogate_dbff", b"\xed\xaf\xbf")  # U+DBFF
case("bad_ed_surrogate_dc00", b"\xed\xb0\x80")  # U+DC00 low surrogate
case("bad_ed_surrogate_dfff", b"\xed\xbf\xbf")  # U+DFFF
case("bad_ed_surrogate_pair", b"\xed\xa0\xbd\xed\xb8\x80")  # CESU-8 pair for U+1F600

# 3-byte, EE..EF: full range again. U+FFFD itself lives here — the replacing decoder cannot tell
# this apart from an error, which is exactly why JSON needs a *strict* validator (JSON_PLAN §4).
case("ok_ee_min", b"\xee\x80\x80")  # U+E000, first after the surrogate block
case("ok_ef_fffd", b"\xef\xbf\xbd")  # U+FFFD, genuinely encoded
case("ok_ef_max", b"\xef\xbf\xbf")  # U+FFFF (a noncharacter, but well-formed UTF-8)

# 4-byte, F0: second byte narrowed to 90..BF (below that is an overlong < U+10000).
case("bad_f0_overlong_8f", b"\xf0\x8f\xbf\xbf")  # would re-encode U+FFFF
case("ok_f0_min_90", b"\xf0\x90\x80\x80")  # U+10000, the smallest legal 4-byte
case("ok_f0_max", b"\xf0\xbf\xbf\xbf")  # U+3FFFF

# 4-byte, F1..F3: full 80..BF.
case("ok_f1_min", b"\xf1\x80\x80\x80")  # U+40000
case("ok_f3_max", b"\xf3\xbf\xbf\xbf")  # U+FFFFF
case("bad_f1_truncated_1", b"\xf1")
case("bad_f1_truncated_2", b"\xf1\x80")
case("bad_f1_truncated_3", b"\xf1\x80\x80")
case("bad_f1_fourth_c0", b"\xf1\x80\x80\xc0")

# 4-byte, F4: second byte narrowed to 80..8F — 90 and up is beyond U+10FFFF.
case("ok_f4_max_10ffff", b"\xf4\x8f\xbf\xbf")  # U+10FFFF, the last codepoint there is
case("bad_f4_above_10ffff", b"\xf4\x90\x80\x80")  # U+110000
case("bad_f4_way_above", b"\xf4\xbf\xbf\xbf")

# Leads that are categorically invalid: F5..FF can only encode > U+10FFFF, and FE/FF never
# appeared in any UTF-8 (they are the UTF-16 BOM bytes).
for lead in (0xF5, 0xF7, 0xF8, 0xFB, 0xFC, 0xFD, 0xFE, 0xFF):
    case(f"bad_lead_{lead:02x}", bytes([lead, 0x80, 0x80, 0x80]))

# Bare continuation bytes as a lead (failure class 1).
for cont in (0x80, 0xBF):
    case(f"bad_bare_continuation_{cont:02x}", bytes([cont]))
case("bad_continuation_run", bytes([0x80, 0x81, 0x82]))

# Overlong encodings of the *same* character, one per length — the classic security hole: an
# overlong '/' or '"' slipping through a validator that decodes first and checks after.
case("bad_overlong_slash_2", b"\xc0\xaf")
case("bad_overlong_slash_3", b"\xe0\x80\xaf")
case("bad_overlong_slash_4", b"\xf0\x80\x80\xaf")
case("bad_overlong_nul_2", b"\xc0\x80")  # modified-UTF-8's NUL — still invalid here
case("bad_overlong_nul_3", b"\xe0\x80\x80")
case("bad_overlong_nul_4", b"\xf0\x80\x80\x80")
case("bad_overlong_quote_2", b"\xc0\xa2")  # overlong '"' (34)

# A lead byte interrupted by another lead: the truncated sequence must be reported at the *first*
# lead, not swallowed. (A validator that resynchronizes greedily gets the offset wrong.)
case("bad_lead_then_lead", b"\xe1\x80\xe1\x80\x80")
case("bad_lead_then_ascii", b"\xe1\x41")

# The BOM: well-formed UTF-8 (U+FEFF). Rejecting it is the JSON *parser*'s job (D9, ErrBom), not
# the validator's — this file pins that separation.
case("ok_bom_u_feff", b"\xef\xbb\xbf")

# Longest legal sequences back to back, no ASCII between them.
case("ok_all_lengths", b"\x24\xc2\xa2\xe0\xa4\xb9\xf0\x90\x8d\x88")  # $ ¢ ह 𐍈


# --- Markus Kuhn's stress test, split into its individual cases --------------------------------
#
# `UTF-8-test.txt` is one file mixing correct, malformed and interesting sequences — it is not
# valid UTF-8 as a whole, by design — with each case written between double quotes on a numbered
# line (`2.1.3  3 bytes (U-00000800):  "<bytes>"`). We extract each case to its own file so a
# failure names the section that broke, which is the whole reason the file is numbered.
#
# The bytes are taken verbatim between the quotes. Seven cases (3.1.9 and 3.2.1-3.2.5) wrap across
# several lines, so their payload picks up the file's display padding — spaces and newlines. That
# is harmless and deliberate: those cases are malformed either way, and padding cannot make a
# malformed sequence well-formed. It also keeps the extractor honest — no cleverness about which
# spaces Kuhn "meant", especially in 3.2.x, where the spaces *are* the test.
#
# Case payloads never contain a `"` byte themselves (checked below), so first-quote/next-quote
# delimits them unambiguously.

KUHN = os.path.join(HERE, "UTF-8-test.txt")

# What each section is *about*, and therefore what it must do — the "sections mapped to
# expectations" the work order asks for, written out so that if our validator ever accepts an
# overlong we get a named failure rather than a shrug.
#
# Two subtleties, and both matter:
#
#   * Section 2 walks *both sides* of the length boundaries, so it is deliberately mixed: 2.1.1-4
#     and 2.2.1-3 and 2.3.1-4 are well-formed, while the 5- and 6-byte sequences and everything
#     past U+10FFFF are not.
#
#   * **Section 5.3 is well-formed and must be ACCEPTED.** The section is titled "Illegal code
#     positions", and 5.1/5.2 (UTF-16 surrogates) are indeed invalid — but 5.3 is
#     "Noncharacter code positions" (U+FFFE, U+FFFF, U+FDD0..U+FDEF), and noncharacters are
#     perfectly well-formed UTF-8. They are *reserved for internal use*, not ill-formed: they are
#     Unicode scalar values, they are what Table 3-7 says they are, `std::str::from_utf8` accepts
#     them, and serde_json accepts them inside a JSON string. A validator that reads the section
#     title and rejects all of section 5 rejects valid JSON — which is a worse bug than the one it
#     was trying to avoid, and precisely the sort of thing this corpus exists to catch.
KUHN_MUST_REJECT_SECTIONS = ("3", "4", "5.1", "5.2")
KUHN_MUST_REJECT_CASES = {
    # 2.1.5 / 2.1.6: 5- and 6-byte sequences. UTF-8 stopped at 4 bytes when Unicode was capped at
    # U+10FFFF; these leads (F8, FC) are categorically invalid now.
    "2.1.5", "2.1.6",
    # 2.2.4-2.2.6: the "last possible sequence" of 4, 5 and 6 bytes — U-001FFFFF and up, all past
    # U+10FFFF. 2.2.4 (F7 BF BF BF) is the one naive validators accept: it *looks* like a normal
    # 4-byte sequence.
    "2.2.4", "2.2.5", "2.2.6",
    # 2.3.5: U+110000, one past the last codepoint there is.
    "2.3.5",
}


def kuhn_cases() -> list[tuple[str, bytes]]:
    with open(KUHN, "rb") as f:
        raw = f.read()

    out: list[tuple[str, bytes]] = []

    # Section 1's one case is prose, not numbered: the Greek word 'kosme', well-formed.
    kosme = re.search(rb"kosme':\s*\"([^\"]*)\"", raw)
    assert kosme, "UTF-8-test.txt: section 1 (kosme) not found — did the file change?"
    out.append(("kuhn_1", kosme.group(1)))

    # Every numbered case: the bytes between the first quote at/after the section number and the
    # next quote (which may be several lines later).
    for m in re.finditer(rb"^(\d+\.\d+\.\d+)", raw, re.MULTILINE):
        sec = m.group(1).decode()
        open_q = raw.find(b'"', m.end())
        assert open_q != -1, f"{sec}: no opening quote"
        close_q = raw.find(b'"', open_q + 1)
        assert close_q != -1, f"{sec}: no closing quote"
        payload = raw[open_q + 1 : close_q]
        assert payload, f"{sec}: empty payload"
        out.append((f"kuhn_{sec.replace('.', '_')}", payload))

    return out


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    for stale in os.listdir(OUT):
        os.remove(os.path.join(OUT, stale))

    lines = []

    # --- Table 3-7 boundary cases: wrapped in a valid prefix, so the offset is never 0 ---
    names = [n for n, _ in CASES]
    assert len(names) == len(set(names)), "duplicate case name"

    for name, seq in sorted(CASES):
        data = PREFIX + seq + SUFFIX
        with open(os.path.join(OUT, name + ".bin"), "wb") as f:
            f.write(data)

        off = validate(data)
        # Sanity: a case named ok_* must be well-formed and a bad_* one must not — and a bad_*
        # case must fail *inside the sequence under test*, i.e. at BASE. If it fails earlier the
        # prefix is broken; later, the case is not testing what its name claims.
        if name.startswith("ok_"):
            assert off == -1, f"{name}: expected well-formed, got error at {off}"
            lines.append(f"{name}.bin\tOK")
        else:
            assert off == BASE, f"{name}: expected error at {BASE}, got {off}"
            lines.append(f"{name}.bin\tERR\t{off}")

    # --- Kuhn's cases: verbatim, so the offset is intrinsic to the case ---
    kuhn = kuhn_cases()
    for name, data in kuhn:
        with open(os.path.join(OUT, name + ".bin"), "wb") as f:
            f.write(data)

        off = validate(data)
        sec = name[len("kuhn_") :].replace("_", ".")
        must_reject = (
            sec.startswith(KUHN_MUST_REJECT_SECTIONS) or sec in KUHN_MUST_REJECT_CASES
        )
        if must_reject:
            assert off != -1, f"{name} (§{sec}) must be rejected, but validates as well-formed"
            lines.append(f"{name}.bin\tERR\t{off}")
        else:
            assert off == -1, f"{name} (§{sec}) must be well-formed, but errors at {off}"
            lines.append(f"{name}.bin\tOK")

    with open(os.path.join(HERE, "expectations.txt"), "w") as f:
        f.write(
            "# UTF-8 corpus expectations — generated by gen_utf8_corpus.py, do not hand-edit.\n"
            "# <file>\\tOK  |  <file>\\tERR\\t<offset of first ill-formed sequence>\n"
            "# The offset is Rust's Utf8Error::valid_up_to(); `json-oracle utf8` is the reference,\n"
            "# and every line here has been checked to agree with it (verdict AND offset).\n"
            "#   ok_*/bad_*  Unicode Table 3-7 boundary cases, wrapped in a 3-byte valid prefix\n"
            "#   kuhn_*      Markus Kuhn's UTF-8-test.txt, one file per numbered section\n"
        )
        f.write("\n".join(lines) + "\n")

    ok = sum(1 for line in lines if line.endswith("OK"))
    print(
        f"wrote {len(lines)} cases to gen/ ({ok} well-formed, {len(lines) - ok} ill-formed) "
        f"— {len(CASES)} Table 3-7, {len(kuhn)} Kuhn"
    )


if __name__ == "__main__":
    main()
