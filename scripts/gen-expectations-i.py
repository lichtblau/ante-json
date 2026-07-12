#!/usr/bin/env python3
"""Regenerate the rows of tests/expectations_i.txt from the runner's own verdicts (J6 Task 5).

    ./run.sh                                  # writes tests/tmp/parse-corpus.ours.full
    python3 scripts/gen-expectations-i.py     # rewrites the rows, keeps the header
    git diff tests/expectations_i.txt         # <- THIS is the point

**This script is a diff aid, not an oracle.** It reads what *we* currently do and writes it down,
so running it can never fail and its output can never disagree with us. That is exactly why the
file is checked in and why the header explains, rule by rule, where each verdict comes from: the
row is a decision, and the decision is defended in the header, not here.

Use it like this: change something that touches the i_ files, run this, and *read the diff*. If a
row moved, either the change was intended — in which case the header's rule for it should still
hold, and if it does not, the rule is what needs fixing — or the change was a regression and the
diff just told you so before it reached anybody else.

Two independent things keep this honest, and neither of them is this script:
  * run.sh's parse differential checks every one of these 35 verdicts against serde_json, on every
    run, over the whole corpus;
  * the runner's i_ lane asserts the checked-in file, kind and offset included, so a row cannot
    quietly stop being true.
"""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERDICTS = ROOT / "tests/tmp/parse-corpus.ours.full"
OUT = ROOT / "tests/expectations_i.txt"

KINDS = {
    1: "ek_utf8", 2: "ek_bom", 3: "ek_unexpected_byte", 4: "ek_unexpected_eof",
    5: "ek_bad_escape", 6: "ek_lone_surrogate", 7: "ek_control_char", 8: "ek_bad_number",
    9: "ek_number_range", 10: "ek_depth", 11: "ek_trailing", 12: "ek_dup_key",
    13: "ek_not_serializable",
}


def main():
    if not VERDICTS.is_file():
        sys.exit(f"no {VERDICTS.relative_to(ROOT)} — run ./run.sh first (it writes that file)")

    rows = []
    for line in VERDICTS.read_text().splitlines():
        fields = line.split()
        if not fields:
            continue
        name = fields[0].rsplit("/", 1)[-1]
        if not (name.startswith("i_") and name.endswith(".json")):
            continue
        if fields[1] == "OK":
            rows.append((name, "ACCEPT", "-", "-"))
        else:
            rows.append((name, "REJECT", KINDS[int(fields[2])], fields[3]))
    rows.sort()

    if len(rows) != 35:
        print(f"gen-expectations-i: {len(rows)} i_ files, expected 35 — the suite changed?",
              file=sys.stderr)

    # The header is the reviewed part. Keep it verbatim; only the rows are generated.
    old = OUT.read_text().splitlines(keepends=True)
    header = [ln for ln in old if ln.startswith("#")]
    OUT.write_text("".join(header) + "".join("\t".join(r) + "\n" for r in rows))
    print(f"==> wrote {OUT.relative_to(ROOT)} ({len(rows)} rows) — now read the diff")


if __name__ == "__main__":
    main()
