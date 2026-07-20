//! Streaming SHA-256 of raw file bytes.
//!
//! Mirrors `_sha256_file` in `src/bitemporal/audit.py`: hash the raw bytes in
//! 64 KiB chunks, returning `None` on any IO error (or a missing path).

use std::fs::File;
use std::io::Read;
use std::path::Path;

use sha2::{Digest, Sha256};

/// SHA-256 (lower hex) of a file's raw bytes, or `None` on IO error.
pub fn sha256_file<P: AsRef<Path>>(path: P) -> Option<String> {
    let mut file = File::open(path).ok()?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf).ok()?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Some(hex::encode(hasher.finalize()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use tempfile::NamedTempFile;

    #[test]
    fn hashes_known_bytes() {
        let mut f = NamedTempFile::new().unwrap();
        f.write_all(b"abc").unwrap();
        assert_eq!(
            sha256_file(f.path()).unwrap(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn missing_file_is_none() {
        assert_eq!(sha256_file("/no/such/file/xyz"), None);
    }
}
