# Node updates

Which Zakura and Zaino each Rock it release runs, and the block where that
Zakura release stops itself (`MAINNET_EOS_HEIGHT` in Zakura's
`crates/zakurad/src/components/sync/end_of_support.rs`). Rock it must ship the
next Zakura before that block. Dates are when the Rock it release went out.

| Rock it | Date | Zakura | Zaino | Zakura stops at block |
|---|---|---|---|---|
| 0.6.1 | (release date) | 1.11.0 | 0.12.0 + 2 Rock it patches (rockit4) | 3,752,904 (about 5 Jan) |
| 0.6.0 | 2026-12-23 | 1.10.2 | 0.12.0 + 2 Rock it patches (rockit4) | 3,728,739 |
| 0.3.30 | 2026-12-19 | 1.10.2 | 0.12.0 + 2 Rock it patches (rockit4) | 3,728,739 (about 29 Dec) |
| 0.3.29 | 2026-12-17 | 1.10.1 | 0.12.0 + 2 Rock it patches (rockit4) | 3,728,739 |
| 0.3.28 | 2026-12-17 | 1.10.1 | 0.12.0 + 2 Rock it patches (rockit3) | 3,728,739 |
| 0.3.27 | 2026-12-17 | 1.10.1 | 0.12.0 + 1 Rock it patch (rockit2) | 3,728,739 |
| 0.3.26 | 2026-12-16 | 1.10.1 | 0.10.2, NU7 branch + 2 Rock it patches | 3,728,739 |
| 0.3.25 | 2026-12-14 | 1.10.0 | 0.10.2, NU7 branch + 2 Rock it patches | 3,728,739 |
| 0.3.24 | 2026-12-08 | 1.9.1 | 0.10.2, NU7 branch + 2 Rock it patches | 3,678,627 |
| 0.3.22 | 2026-11-29 | 1.9.0 | 0.10.2, NU7 branch + 2 Rock it patches | 3,660,343 |

Before each update: check that no newer Zakura is out or expected within
about 48 hours, so one update carries it. Pin the image by its digest, and
note any new consensus rule or setting (for example 1.10.2's shielded-pool
freeze support, which needs no setting and changes nothing until a freeze
height is announced).
