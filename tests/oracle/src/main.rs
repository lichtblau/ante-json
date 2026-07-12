//! The differential oracle (JSON_PLAN §9.3) — `serde_json` in strict default mode, exposed as
//! four one-line answers.
//!
//! This is the highest-value test lane in the project, and it works because of a deliberate
//! policy choice: wherever RFC 8259 leaves behavior implementation-defined, `ante-json` makes the
//! **same** call serde_json does (JSON_PLAN §1, §3). So over the corpus and every fuzz input the
//! two verdicts should agree *exactly*, and any disagreement is a bug in one of them — never
//! something to whitelist without a written rationale in `README.md`.
//!
//! Every subcommand prints exactly one line on stdout and exits 0, so callers (`run.sh`, the
//! Ante runner) can diff answers instead of interpreting exit codes.
//!
//!   parse      <file>          OK | ERR
//!   compare    <orig> <ours>   SAME | DIFF        (parse both, deep-compare the Values)
//!   utf8       <file>          OK | ERR <offset>  (std::str::from_utf8's verdict)
//!   utf8batch  <file>          one verdict line per case in a length-prefixed batch file
//!   parsebatch <file>          the same, but the JSON verdict: `<index> OK` / `<index> ERR`
//!   f64bits    <lexeme>        <tag> <bits>       (i64 | u64 | f64 | err, bits as u64 decimal)
//!
//! The two `*batch` subcommands are the ones that answer more than a single line, and they exist
//! for the same reason: J1's 10^6-random-string sweep and J7's fuzz lane each generate their cases
//! in Ante and hand them over in one file, so a sweep costs one process spawn instead of N.

use std::io::{BufWriter, Write};
use std::process::ExitCode;

use serde_json::Value;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    let cmd = args.get(1).map(String::as_str);

    match (cmd, args.len()) {
        (Some("parse"), 3) => println!("{}", parse(&args[2])),
        (Some("compare"), 4) => println!("{}", compare(&args[2], &args[3])),
        (Some("utf8"), 3) => println!("{}", utf8(&args[2])),
        (Some("utf8batch"), 3) => return batch(&args[2], utf8_verdict),
        (Some("parsebatch"), 3) => return batch(&args[2], parse_verdict),
        (Some("f64bits"), 3) => println!("{}", f64bits(&args[2])),
        _ => {
            eprintln!(
                "usage: json-oracle parse <file> | compare <orig> <ours> | utf8 <file> \
                 | utf8batch <file> | parsebatch <file> | f64bits <lexeme>"
            );
            return ExitCode::from(2);
        }
    }
    ExitCode::SUCCESS
}

/// Parse the file as bytes — *not* as a `String`. `from_slice` does its own UTF-8 validation, so
/// an invalid-UTF-8 corpus file is an ordinary `ERR` here rather than a panic on the way in.
fn read(path: &str) -> Option<Vec<u8>> {
    std::fs::read(path).ok()
}

fn parse_value(path: &str) -> Option<Value> {
    serde_json::from_slice(&read(path)?).ok()
}

/// Does serde_json accept this file? An unreadable file is `ERR` too — the corpus is checked in,
/// so a missing file is a broken lane, and the runner's own verdict will disagree loudly.
fn parse(path: &str) -> &'static str {
    match parse_value(path) {
        Some(_) => "OK",
        None => "ERR",
    }
}

/// Round-trip check: we parsed `orig` and our serializer wrote `ours`. Are they the same JSON
/// value?
///
/// The comparison goes through a *re-parse*, never a byte diff, and that is the point: float
/// formatting style (Rust's `Display` never uses exponent notation, so 5e-324 prints as a
/// 300-character decimal) and object-key order must not be able to cause a false failure. Only
/// semantic difference counts.
fn compare(orig: &str, ours: &str) -> &'static str {
    match (parse_value(orig), parse_value(ours)) {
        (Some(a), Some(b)) if a == b => "SAME",
        _ => "DIFF",
    }
}

/// `std::str::from_utf8`'s verdict, with the offset of the first bad byte — the reference our
/// strict validator (J1) is diffed against over the Kuhn corpus and ~10^6 random strings. The
/// *offset* is compared too, not just the verdict: a validator that rejects the right inputs at
/// the wrong place is still wrong.
fn utf8(path: &str) -> String {
    let Some(bytes) = read(path) else {
        return "ERR 0".to_string();
    };
    match std::str::from_utf8(&bytes) {
        Ok(_) => "OK".to_string(),
        Err(e) => format!("ERR {}", e.valid_up_to()),
    }
}

/// `std::str::from_utf8`'s verdict for one case of a batch — verdict *and* offset (J1).
fn utf8_verdict(case: &[u8]) -> String {
    match std::str::from_utf8(case) {
        Ok(_) => "OK".to_string(),
        Err(e) => format!("ERR {}", e.valid_up_to()),
    }
}

/// serde_json's accept/reject for one case of a batch (J7's fuzz lane).
///
/// Verdict only, no offset: the fuzz lane compares *whether* the bytes are JSON. Error kind and
/// offset are a thing our parser is opinionated about and serde has no comparable answer for — the
/// checked-in error-offset vectors are what pin those, and J6's mutation testing is the reason that
/// division of labour is written down (see AGENTS.md, "what each lane can and cannot catch").
fn parse_verdict(case: &[u8]) -> String {
    match serde_json::from_slice::<Value>(case) {
        Ok(_) => "OK".to_string(),
        Err(_) => "ERR".to_string(),
    }
}

/// Answer a whole batch of cases in one process.
///
/// The batch file is the simplest thing that can carry arbitrary bytes: for each case, a 4-byte
/// little-endian length followed by exactly that many bytes. The Ante runner generates it from a
/// seeded PRNG and writes its own verdict for each case; we print ours in the same format and
/// `run.sh` diffs the two files. One line per case, in order:
///
///     <index> <verdict>
///
/// The index is there so a disagreement names the case: with a million of them, "line 837421
/// differs" is only useful if it maps back to a specific byte string, which the index + the batch
/// file give you (`ante-json fuzz-case` extracts exactly that).
fn batch(path: &str, verdict: fn(&[u8]) -> String) -> ExitCode {
    let Some(data) = read(path) else {
        eprintln!("json-oracle: cannot read batch file {path}");
        return ExitCode::from(2);
    };

    let stdout = std::io::stdout();
    let mut out = BufWriter::new(stdout.lock());

    let mut pos = 0usize;
    let mut index = 0u64;
    while pos < data.len() {
        if pos + 4 > data.len() {
            eprintln!("json-oracle: truncated length prefix at byte {pos}");
            return ExitCode::from(2);
        }
        let len = u32::from_le_bytes(data[pos..pos + 4].try_into().unwrap()) as usize;
        pos += 4;
        if pos + len > data.len() {
            eprintln!("json-oracle: case {index} claims {len} bytes, past end of file");
            return ExitCode::from(2);
        }
        let case = &data[pos..pos + len];
        pos += len;

        writeln!(out, "{index} {}", verdict(case)).expect("write verdict");
        index += 1;
    }
    out.flush().expect("flush");
    ExitCode::SUCCESS
}

/// How serde_json tags a bare number lexeme, and the exact bits it stores — used once, in J4, to
/// generate the expected column of `tests/corpus/numbers.txt`.
///
/// Bits are always printed as a u64 decimal so the corpus file has one uniform column: an i64 is
/// its two's-complement bit pattern, a u64 is its value, an f64 is `to_bits()`. That makes the
/// comparison bit-exact — `-0.0` and `0.0` differ, and a float that is one ULP off does not slip
/// through as "close enough".
///
/// `err` covers everything serde_json refuses, which by D4 includes the finite-lexeme overflows
/// (`1e309` → out of range), not just malformed ones.
fn f64bits(lexeme: &str) -> String {
    let Ok(Value::Number(n)) = serde_json::from_str::<Value>(lexeme) else {
        return "err 0".to_string();
    };
    if let Some(i) = n.as_i64() {
        format!("i64 {}", i as u64)
    } else if let Some(u) = n.as_u64() {
        format!("u64 {}", u)
    } else if let Some(f) = n.as_f64() {
        format!("f64 {}", f.to_bits())
    } else {
        "err 0".to_string()
    }
}
