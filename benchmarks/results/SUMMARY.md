# Phase 2 execution evidence — 2026-12-14

Executed in `aws-us-east-1` with Archil SDK 0.27.0, local Python 3.11.11,
and remote Python 3.13.18. All 37 cloud executions completed successfully.
All 15 disks created by these experiments were deleted and subsequent lookups
returned HTTP 404. The two earlier retained demo disks were not touched.

## Isolation: bounded probes passed

| Probe | Control before | Deny egress | Control after |
|---|---|---|---|
| HTTPS by hostname | HTTP 200 | Blocked | HTTP 200 |
| HTTPS to pinned IPv4 | Reachable | TLS connection failed | Reachable |

All three task executions saw exactly 41 approved records and only the three
uploaded files. No salary fields, unrelated records, controller credentials
in the checked environment, or readable forbidden paths were observed.
A separate execution positively verified the marker on the other task disk.
This is not a cross-tenant API authorization or sandbox-escape audit.

## Source-size benchmark

Each row contains three full two-round investigations. Every run matched
the independent SQL baseline, preserved the source, and made the expected
policy decisions. Total time includes provisioning, transfers, execution,
and verification; source seeding and cleanup are excluded.

| Source records | Round 1 / 2 records | Median total (s) | Min–max (s) |
|---:|---:|---:|---:|
| 1,002 | 1 / 2 | 5.560 | 5.529–8.046 |
| 10,002 | 3 / 4 | 6.360 | 5.518–6.514 |
| 100,002 | 21 / 41 | 5.509 | 5.468–6.489 |
| 1,000,002 | 210 / 409 | 5.737 | 5.705–5.813 |

## Fixed worker workload across resource profiles

Each profile processed the same 100,000 synthetic records (7,388,929 input
bytes) three times, with rotating profile order. All arithmetic baselines
matched. CPU count and affinity matched the requested 1, 2, and 4 CPUs;
observed guest memory was about 1,980, 3,928, and 7,954 MiB, respectively.

| Profile | Median worker (s) | Median exec wall (s) | Median upload + exec + download (s) |
|---|---:|---:|---:|
| 1 vCPU / 2 GiB | 0.141 | 0.977 | 4.643 |
| 2 vCPU / 4 GiB | 0.152 | 1.012 | 6.553 |
| 4 vCPU / 8 GiB | 0.147 | 3.192 | 17.071 |

There is no clear worker-time improvement from the larger profiles in these
three samples. The 4-vCPU profile had higher overall latency, but this small
experiment does not identify the cause. Do not infer caching effects or cost
savings. Peak process RSS was approximately 54 MiB, including the wrapper.

## Limits and remaining work

- Three observations per group are exploratory, not a stable p95 benchmark.
- CPU and RAM change together. The current worker is single-process.
- Image cache state is unknown; no cold/warm attribution is made.
- Network results cover the two tested HTTPS routes, not all egress.
- Workspace checks cover selected filesystem paths, not API authorization.
- Actual billed units and cost have not been retrieved.
- Earlier smoke-test and cloud-demo disks remain outside this cleanup scope.
- Original CLI lifecycle remains unchanged; cleanup belongs to these test tools.

## Reproduction and raw evidence

- [Commands and measurement definitions](../README.md)
- [Isolation results](isolation.json)
- [Source-size samples](source-sizes.json)
- [Resource-profile samples](resources.json)
- [Original full cloud demo, redacted](cloud-demo.json)
