# The UTF-8 corpus

Two things live here, both consumed by the J1 validator lane (JSON_PLAN §9.2).

## `UTF-8-test.txt` — vendored

Markus Kuhn's "UTF-8 decoder capability and stress test", 2015-08-28, **CC BY 4.0**, from
<https://www.cl.cam.ac.uk/~mgk25/ucs/examples/UTF-8-test.txt>
(sha256 `b51cfe9a8d2689c90b10a13a3624092d546e0837c6ff835b6e5d713c5749c8c6`).

It is a single file mixing correct, malformed and otherwise interesting sequences, with its own
section numbering (§2 boundary conditions, §3 malformed sequences, §4 overlongs, §5 illegal code
positions). It is **not valid UTF-8 as a whole** — that is the point, and `json-oracle utf8` on it
answers `ERR 4461`. `gen_utf8_corpus.py` splits its 78 numbered cases (plus §1's 'kosme' line)
into one file each, so a failure names the section that broke.

### The §5.3 trap

Section 5 is titled *"Illegal code positions"*, and it is tempting to map the whole section to
"reject". That is **wrong**, and the mistake would be a real bug:

| | | |
|---|---|---|
| §5.1 | single UTF-16 surrogates (`ED A0 80`) | **reject** — ill-formed UTF-8 |
| §5.2 | paired surrogates (CESU-8) | **reject** — ill-formed UTF-8 |
| §5.3 | **noncharacters** (U+FFFE, U+FFFF, U+FDD0–U+FDEF) | **accept** — well-formed |

Noncharacters are *reserved for internal use*, not ill-formed. They are Unicode scalar values,
Table 3-7 admits them, `std::str::from_utf8` accepts them, and serde_json accepts them inside a
JSON string. A validator that rejects them rejects valid JSON — a worse bug than the one it was
avoiding. The generator asserts this split explicitly, so nobody can quietly "fix" it later.

## `gen/` + `expectations.txt` — generated, checked in

`gen_utf8_corpus.py` deterministically writes one small binary file per case — 62 Unicode
Table 3-7 boundary cases (both sides of every boundary) and 79 from Kuhn — plus the
`expectations.txt` sidecar that says what each one must do:

```
<file>	OK
<file>	ERR	<byte offset of the first ill-formed sequence>
```

The offset convention is Rust's `Utf8Error::valid_up_to()`, so the oracle is the reference for
the whole file — and every generated expectation has been checked to agree with
`std::str::from_utf8` exactly, verdict *and* offset.

The Table 3-7 cases are wrapped in a 3-byte valid prefix (`A` + U+00E9), so an ill-formed case has
expected offset **3**, not 0. That is deliberate: a validator that reports "invalid at 0" for
every bad input looks perfectly green against a corpus of bare sequences.

Regenerate (only if you are adding cases) with:

```
python3 tests/corpus/utf8/gen_utf8_corpus.py
```

## Do not "fix" these files

Both the vendored file and the generated ones are **binary**: invalid UTF-8, NUL bytes, and
byte sequences chosen to sit one byte either side of a boundary. `.gitattributes` marks
`tests/corpus/**` as `-text` so git cannot normalize line endings in them. An editor that
re-encodes a file here turns a reject-case into an accept-case and silently guts the lane.
