# Scanner throughput

How fast `memory-fabric scanner` reads a store, and how much memory it takes, at
10k, 100k and 1M records. **One host; a local measurement, not a capacity
guarantee.**

- Command: `python -m benchmarks.scanner_throughput --providers sqlite jsonl postgres --postgres-url <local server> --resume`
- Commit: `91bcd5d5f3a5089dd4f13ee015cdb59ab23a3528` (clean worktree), seed 4242, 3 repeats per row, all rules, no checkpointing
- Host: 4 logical CPUs, Python 3.13.18, SQLite 3.53.1; PostgreSQL 16 on the same host. The scan is single-threaded.
- Raw results: [cp03-scanner-throughput.json](../research/results/cp03-scanner-throughput.json)

| provider | records | median wall time | records/s | peak RSS | status |
|---|---:|---:|---:|---:|---|
| sqlite | 10,000 | 1.70 s | 5,881 | 86 MB | complete |
| sqlite | 100,000 | 16.78 s | 5,959 | 350 MB | complete |
| sqlite | 1,000,000 | 154.88 s | 6,456 | 1926 MB | complete |
| jsonl | 10,000 | 1.83 s | 5,471 | 85 MB | complete |
| jsonl | 100,000 | 17.55 s | 5,699 | 338 MB | complete |
| jsonl | 1,000,000 | 303.92 s | 3,290 | 1832 MB | complete |
| postgres | 10,000 | 2.09 s | 4,785 | 85 MB | complete |
| postgres | 100,000 | 25.44 s | 3,931 | 339 MB | complete |
| postgres | 1,000,000 | 502.92 s | 1,988 | 1848 MB | complete |

## Reading it

- SQLite throughput is flat from 10k to 1M records. JSONL is flat to 100k and
  drops to about 0.6x that rate at 1M. PostgreSQL slows at every step (about
  0.8x from 10k to 100k, then 0.5x to 1M). The cause was not isolated in this
  run; for 1M-record JSONL or PostgreSQL scans, plan on roughly twice the
  linear estimate from 100k.
- **Memory is not bounded.** Peak RSS grows with the record count, because
  the cross-record rules (duplicates, conflicts, lineage) keep a compact index
  of every record (ids, digests and keys; no content). Budget about the
  1M-record figure per million records, or scan in tenant-sized pieces.
- Every row scanned to `complete`. A scan that stops early reports `partial`
  with its reason, and its report says so.
- Some other light work (unit tests, document generation) ran on the same
  host during the run, on other cores and at lowest priority. The scan is
  single-threaded, and each figure is the median of three repeats.
