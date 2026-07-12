# Vendored files

Two Ante modules under `src/Util/` are **copies of upstream Ante library modules**, vendored
so this repo builds on its own (JSON_PLAN §8.2). Everything else in this tree is ours.

## The rule

**Do not edit these files. An upstream bug is an upstream fix.**

Their module paths (`Local.Util.Bytes`, `Local.Util.Unicode.Utf8`) are byte-for-byte identical
to their upstream ones, and that identity is the whole point: every
`import Local.Util.Bytes.ByteSlice` in `src/Json/` is source-identical in both trees, so this
library can later be lifted into the application tree without a single edit (JSON_PLAN
Appendix A), deleting these two copies on the way in.

If one of them turns out to need a change, that is an **upstream** change: raise it there, adopt
the new version with `scripts/sync-vendor.sh --sync`, and record the new commit and hashes
below. Do not fork silently.

`scripts/sync-vendor.sh --check` re-hashes both files against `scripts/vendor.sha256` and fails
on any drift. `run.sh` runs it as its first step, so a local edit cannot go unnoticed.

## What is vendored

Upstream: the `pc` project of the Ante repository (`github.com/jfecher/ante` tree, `pc/`).
Taken at commit **32b1fded1b5e1c6e4c31025f692bea99eac76710** (2026-07-11), which is the last
commit to touch either file.

| Vendored path | Upstream path | sha256 |
|---|---|---|
| `src/Util/Bytes.an` | `pc/src/Util/Bytes.an` | `90ece7ee1cde88cca9cd2440d20e2b14b57baf872109ed9a3bf125a1a534368b` |
| `src/Util/Unicode/Utf8.an` | `pc/src/Util/Unicode/Utf8.an` | `b34193c044bef9360e3d2d9dd8bfec21f13f3e941d1d00d89238a70815885d10` |

### `src/Util/Bytes.an` → `Local.Util.Bytes`

A borrowed byte view: `ByteSlice` (`Ptr U8` + `Usz` len), with `bs_get` (byte → `I32` 0..255),
`bs_sub`, `bs_prefix`, `bs_len`, `bs_from_string`. No imports. **This is the JSON parser's input
type** — zero-copy and byte-indexed.

### `src/Util/Unicode/Utf8.an` → `Local.Util.Unicode.Utf8`

The **replacing** UTF-8 decoder (invalid sequences → U+FFFD, ICU `U8_NEXT_OR_FFFD` style).
Imports only `Local.Util.Bytes`.

It is **not usable for JSON validation**, and we never validate with it: it cannot distinguish a
genuine encoded U+FFFD from an error. JSON needs a strict validator, which is
`src/Util/Unicode/Utf8Strict.an` — **new, ours**, written to be upstreamable on the same terms
(JSON_PLAN §4). This decoder is here for two other jobs: the independent cross-check of our own
encoder (J1), and the optional `ascii_only` serializer mode (J5), where the DOM's
valid-UTF-8 invariant makes it safe.

## Corpora

`tests/corpus/` also holds vendored *data*, under its own licenses — see
`tests/corpus/JSONTestSuite/LICENSE` (MIT, N. Seriot) and `tests/corpus/utf8/README.md`
(Markus Kuhn's UTF-8 stress test). Those files are deliberately full of invalid UTF-8, NUL
bytes and odd line endings — **never let an editor or a formatter "fix" them**. They are not
covered by `vendor.sha256`; the corpus is checked in as-is and read as bytes.
