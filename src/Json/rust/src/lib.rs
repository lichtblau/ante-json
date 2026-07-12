//! The micro-shim: `ante-json`'s **only** FFI surface (JSON_PLAN §6.3).
//!
//! Four `extern "C"` functions, pure std, no dependencies — so this builds `--offline` from the
//! first minute and stays a leaf. Two of them exist because the two genuinely hard number
//! problems are already solved to industry grade in Rust's standard library:
//!
//!   * **decimal → binary**, correctly rounded (`f64::from_str`: Eisel-Lemire with a
//!     big-decimal fallback), and
//!   * **binary → decimal**, shortest round-trip (`format!("{}")`).
//!
//! Each is a multi-week project to get right in pure Ante; neither is where this library's
//! correctness budget should go. The other two exist because the test corpus is *binary*:
//! Ante has no `\x` string escapes, so a file full of invalid UTF-8 and NUL bytes can never be
//! a string literal — it has to be read from disk as bytes.
//!
//! **Symbol naming is a hard rule** (JSON_PLAN §10): every symbol here is `jsn_`-prefixed and
//! appears in no system header. `ante build` exits 0 even when its `cc` step fails, so a
//! collision with a libc/libm builtin does not fail the build — it silently produces no binary.

use std::alloc::{alloc, dealloc, Layout};
use std::ffi::c_int;
use std::ptr;
use std::str::FromStr;

/// Buffers crossing the FFI boundary are plain bytes, allocated with alignment 1. A zero-length
/// allocation is UB, so both sides of the pair round the size up to 1 — `jsn_buf_free` must
/// undo exactly what `jsn_read_file` did.
fn buf_layout(len: usize) -> Layout {
    Layout::from_size_align(len.max(1), 1).expect("byte buffer layout")
}

/// `f64::from_str` on the exact lexeme bytes: correctly rounded, every time.
///
/// `*ok = 1` and the value on success; `*ok = 0` and `0.0` on failure. Failure should be
/// unreachable in the library — the Ante lexer has already enforced JSON's number grammar, which
/// is a strict subset of what `from_str` accepts (it would also take `inf`, `+5`, `.5`, `1_0`).
/// The flag is here so a lexer bug surfaces as a clean error instead of a silent `0.0`.
///
/// Note ±inf *is* reachable, from a finite lexeme that overflows (`1e309`): that is a successful
/// parse (`ok = 1`) returning `inf`, and the caller turns it into `ErrNumberRange` (D4).
///
/// # Safety
/// `ptr` must point to `len` readable bytes; `ok` must be a valid `*mut c_int`.
#[no_mangle]
pub unsafe extern "C" fn jsn_f64_from_str(ptr: *const u8, len: usize, ok: *mut c_int) -> f64 {
    let fail = |ok: *mut c_int| {
        if !ok.is_null() {
            *ok = 0;
        }
        0.0
    };

    if ptr.is_null() {
        return fail(ok);
    }
    let bytes = std::slice::from_raw_parts(ptr, len);
    let Ok(s) = std::str::from_utf8(bytes) else {
        return fail(ok);
    };
    match f64::from_str(s) {
        Ok(v) => {
            if !ok.is_null() {
                *ok = 1;
            }
            v
        }
        Err(_) => fail(ok),
    }
}

/// Shortest round-trip formatting of a finite `f64`, **always** returning the needed length.
///
/// This is the **two-call pattern**, and J5's serializer is built on it: call once with a null
/// or short buffer to learn the length, allocate, call again. The bytes are copied into `out`
/// only when `!out.is_null() && cap >= len`; the return value is the length either way, never a
/// truncated count and never an error code.
///
/// The result always contains `.` or `e`, appending `.0` if `format!("{}")` produced neither —
/// that is the type-faithful round-trip rule (D11): a serializer that prints `1.0: F64` as `1`
/// silently turns a float into an integer on the next parse.
///
/// Caller guarantees `v` is finite (the DOM invariant, plus the serializer's own check). If a
/// non-finite value gets here anyway, it formats as `inf`/`-inf`/`NaN` and is deliberately *not*
/// given a `.0` — none of those re-parse as JSON, so the bug stays visible instead of becoming
/// plausible-looking output.
///
/// # Safety
/// If `out` is non-null it must point to `cap` writable bytes.
#[no_mangle]
pub unsafe extern "C" fn jsn_f64_to_str(v: f64, out: *mut u8, cap: usize) -> usize {
    let mut s = format!("{}", v);
    if v.is_finite() && !s.contains(['.', 'e', 'E']) {
        s.push_str(".0");
    }
    let len = s.len();
    if !out.is_null() && cap >= len {
        ptr::copy_nonoverlapping(s.as_ptr(), out, len);
    }
    len
}

/// Read a whole file into a fresh byte buffer; write its length through `out_len`; return the
/// buffer, or null on any error.
///
/// The corpus is the reason this exists: JSONTestSuite's files contain invalid UTF-8, lone
/// surrogates and NUL bytes, and Ante has no `\x` escapes — so corpus data can never be a string
/// literal. Everything the test runner reads comes through here as raw bytes, which is also
/// exactly how the parser wants it (`ByteSlice`).
///
/// The path is passed as bytes, not a C string: it is not decoded, so a non-UTF-8 path works.
/// Free the result with `jsn_buf_free(buf, len)` — same `len` that came back through `out_len`.
///
/// # Safety
/// `path` must point to `path_len` readable bytes; `out_len` must be a valid `*mut usize`.
#[no_mangle]
pub unsafe extern "C" fn jsn_read_file(
    path: *const u8,
    path_len: usize,
    out_len: *mut usize,
) -> *mut u8 {
    use std::os::unix::ffi::OsStrExt;

    if !out_len.is_null() {
        *out_len = 0;
    }
    if path.is_null() {
        return ptr::null_mut();
    }

    let path_bytes = std::slice::from_raw_parts(path, path_len);
    let os_path = std::ffi::OsStr::from_bytes(path_bytes);
    let Ok(data) = std::fs::read(os_path) else {
        return ptr::null_mut();
    };

    let len = data.len();
    let buf = alloc(buf_layout(len));
    if buf.is_null() {
        return ptr::null_mut();
    }
    ptr::copy_nonoverlapping(data.as_ptr(), buf, len);
    if !out_len.is_null() {
        *out_len = len;
    }
    buf
}

/// Free a buffer from `jsn_read_file`. `len` must be the length that call reported.
///
/// # Safety
/// `buf` must be a live `jsn_read_file` result, freed exactly once, with its own `len`.
#[no_mangle]
pub unsafe extern "C" fn jsn_buf_free(buf: *mut u8, len: usize) {
    if !buf.is_null() {
        dealloc(buf, buf_layout(len));
    }
}

/// Write `len` bytes to `path`, truncating it. Returns 1 on success, 0 on any error.
///
/// The mirror image of `jsn_read_file`, and it exists for the same reason: bytes. J1's
/// differential lane generates ~10^6 random byte strings in Ante (seeded, so failures replay) and
/// has to hand *those exact bytes* — invalid UTF-8, NULs and all — to the Rust oracle for a second
/// opinion. A pipe of text cannot carry them and an Ante string literal cannot hold them, so they
/// go through a file, in one batch, which is also what keeps the lane to two process spawns
/// instead of two million.
///
/// # Safety
/// `path` must point to `path_len` readable bytes; `data` to `len` readable bytes.
#[no_mangle]
pub unsafe extern "C" fn jsn_write_file(
    path: *const u8,
    path_len: usize,
    data: *const u8,
    len: usize,
) -> c_int {
    use std::os::unix::ffi::OsStrExt;

    if path.is_null() || (data.is_null() && len != 0) {
        return 0;
    }
    let path_bytes = std::slice::from_raw_parts(path, path_len);
    let os_path = std::ffi::OsStr::from_bytes(path_bytes);
    let bytes = if len == 0 {
        &[][..]
    } else {
        std::slice::from_raw_parts(data, len)
    };
    match std::fs::write(os_path, bytes) {
        Ok(()) => 1,
        Err(_) => 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn to_str(v: f64) -> String {
        // Drive the real two-call pattern: ask for the length with no buffer, then fill it.
        let len = unsafe { jsn_f64_to_str(v, ptr::null_mut(), 0) };
        let mut buf = vec![0u8; len];
        let again = unsafe { jsn_f64_to_str(v, buf.as_mut_ptr(), buf.len()) };
        assert_eq!(len, again, "length must not depend on the buffer");
        String::from_utf8(buf).unwrap()
    }

    fn from_str(s: &str) -> (i32, f64) {
        let mut ok: c_int = -1;
        let v = unsafe { jsn_f64_from_str(s.as_ptr(), s.len(), &mut ok) };
        (ok, v)
    }

    #[test]
    fn two_call_pattern_reports_length_without_writing() {
        // A buffer one byte short must be left untouched, and still report the true length.
        let mut buf = [b'#'; 2];
        let len = unsafe { jsn_f64_to_str(1.5, buf.as_mut_ptr(), buf.len()) };
        assert_eq!(len, 3);
        assert_eq!(&buf, b"##");
    }

    #[test]
    fn floats_always_reparse_as_floats() {
        assert_eq!(to_str(1.0), "1.0");
        assert_eq!(to_str(1.5), "1.5");
        assert_eq!(to_str(-0.0), "-0.0");
        assert_eq!(to_str(1e100), "10000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000.0");
    }

    #[test]
    fn round_trips_are_exact() {
        for v in [1.5, -0.0, 0.1, 5e-324, f64::MAX, f64::MIN_POSITIVE, 2.2250738585072011e-308] {
            let (ok, back) = from_str(&to_str(v));
            assert_eq!(ok, 1);
            assert_eq!(back.to_bits(), v.to_bits(), "{v} did not round-trip");
        }
    }

    #[test]
    fn overflow_is_a_successful_parse_of_infinity() {
        // D4: the *caller* turns this into ErrNumberRange; the shim reports a clean parse.
        let (ok, v) = from_str("1e309");
        assert_eq!(ok, 1);
        assert!(v.is_infinite());
    }

    #[test]
    fn garbage_lexemes_report_failure() {
        for s in ["", "abc", "1.2.3"] {
            assert_eq!(from_str(s).0, 0, "{s:?} should not parse");
        }
    }

    #[test]
    fn read_file_round_trips_bytes_including_nul() {
        let path = std::env::temp_dir().join("jsn_read_file_test.bin");
        std::fs::write(&path, [0u8, 0xff, b'a', 0x80]).unwrap();
        let p = path.as_os_str().as_encoded_bytes();

        let mut len = 0usize;
        let buf = unsafe { jsn_read_file(p.as_ptr(), p.len(), &mut len) };
        assert!(!buf.is_null());
        assert_eq!(len, 4);
        assert_eq!(unsafe { std::slice::from_raw_parts(buf, len) }, [0, 0xff, b'a', 0x80]);
        unsafe { jsn_buf_free(buf, len) };
        std::fs::remove_file(&path).unwrap();
    }

    #[test]
    fn missing_file_is_null_not_a_panic() {
        let p = b"/nonexistent/ante-json/nope";
        let mut len = 99usize;
        let buf = unsafe { jsn_read_file(p.as_ptr(), p.len(), &mut len) };
        assert!(buf.is_null());
        assert_eq!(len, 0);
    }
}
