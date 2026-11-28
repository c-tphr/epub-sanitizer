# Omarchy verification

The stock guest booted from the official signed Omarchy 4.5.0 x86-64 installer. It ran kernel `7.2.15-1-omarchy`, Docker Engine 29.9.2 and cgroup v2. QEMU used software CPU emulation with four vCPUs and 8 GiB RAM. The guest booted from a writable overlay of the powered-off baseline. A separate 8 GiB ext4 filesystem held the private jobs.

| Check inside the stock guest | Observed result |
| --- | --- |
| Core suite | 63 tests and four subtests passed |
| Supervisor suite | 11 tests passed, including an actual full destination filesystem |
| Generated publication trees | 100,000 passed EPUBCheck, the output grammar checks and the IR round trip |
| Container resource controllers | 6 GiB memory, zero swap, two CPUs and 512 PIDs |
| Live cable connected | The service refused the batch before creating a job |
| Work directory on a system Btrfs subvolume | The supervisor refused the shared storage pool |
| Interrupted job | The running container was removed. The guest published zero files. |
| Input and export devices during processing | The input block device was read-only. The export disk was detached. |

The original runtime archive had SHA-256 `43f9d5e34a602b59951aaf27bdd43f8c537fe52a82a6edbcd8dfb2c9bfab3712`. Docker's containerd store pinned manifest `sha256:3a1cbb6b126fb8dfe13a50862650259a417d8725787b7452806c92860197e82e`, which references image configuration `sha256:2ba671147005d16b841e5b3200af9880ca822d7106e17eea40504db9a316fd5b`. The verification checked both content addresses inside the guest.

## Stock guest sample run

During the first device-profile sample in QEMU software emulation, the pinned JVM crashed while executing compiled Saxon code in EPUBCheck. The job produced no release. Two diagnostic runs on a previously accepted EPUB reached the 120-second validator deadline with the JVM still running. This configuration did not qualify for production sample use. The input's earlier acceptance result is recorded in the [original validation report](../VALIDATION.md).

The private sample acceptance procedure requires two complete jobs, 39 published book/profile outputs in each, actual file hashes matching the historical reference, and an independently rehashed export. The comparison and operator commands are in the [guest guide](README.md).
