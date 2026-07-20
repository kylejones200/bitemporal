# Rust vs Python Benchmark

- Machine: macOS-14.6-arm64-arm-64bit-Mach-O
- CPU: arm
- Python: 3.14.5
- Panel: 40,000 facts (5,000 periods x 8 vintages)
- End-to-end wall clock includes CSV parsing, panel indexing, audit, and attestation.

| size | rows | engine | wall (s) | rows/s | peak RSS | panel build (ms) | audit (ms) |
|------|------|--------|----------|--------|----------|------------------|------------|
| small | 16 | python | 1.505 | 11 | 119.0 MB | nan | nan |
| small | 16 | rust | 0.276 | 58 | 8.0 MB | 18.1 | 0.0 |
| medium | 100,000 | python | 0.660 | 151,455 | 119.9 MB | nan | nan |
| medium | 100,000 | rust | 0.108 | 924,295 | 24.8 MB | 16.2 | 30.1 |

## Speedup & memory (end-to-end)

| size | speedup (python/rust) | rust RSS / python RSS |
|------|----------------------|-----------------------|
| small | 5.5x | 0.07 |
| medium | 6.1x | 0.21 |

