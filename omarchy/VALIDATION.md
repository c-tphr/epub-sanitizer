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

During the first device-profile sample with QEMU's `max` CPU model, the pinned JVM crashed while executing compiled Saxon code in EPUBCheck. The job produced no release. Two single-vCPU diagnostic runs on a previously accepted EPUB reached the 120-second validator deadline with the JVM still running. Switching the emulated CPU model to `Haswell-v4` allowed the unmodified JVM to validate two previously accepted EPUBs within the original deadline. The earlier sample acceptance result is recorded in the [original validation report](../VALIDATION.md).

On a fresh stock-guest run using QEMU 10.0.13 with that CPU model, 63 core tests, four subtests, 12 supervisor tests and 100,000 generated trees passed. The live sample batch again encountered a JVM SIGSEGV. The first book received `GATE_EPUBCHECK`. The next book exceeded the worker deadline and A recorded `WORKER_TIMEOUT` under its private `QUARANTINED` status. Both originals had previously passed the pinned pipeline. Both outcomes fail sample acceptance. The job was stopped after confirming the JVM had crashed, its records were retained, and it published zero EPUBs.

With QEMU 11.1.3, the stock Omarchy installation released the first supplied EPUB under the device profile. The VM used four emulated `Haswell-v4` CPUs, 8 GiB of RAM, a 512 MiB TCG translation cache and the same pinned runtime. B passed all nine gates. An independent check reconciled the B ledger, the build fingerprint and the original reference SHA-256 with the actual handoff, verifier output and published book. A second focused job on the previously timed-out original again returned `WORKER_TIMEOUT` and produced no candidate. These runs establish one of the 39 book/profile combinations on this configuration.

## Second guest configuration

The same Omarchy installation and pinned runtime also booted with a User-Mode Linux kernel built from the Omarchy 7.2.15-1 source and distribution patches. This guest ran the 63 core tests, four subtests, all 12 supervisor tests and the 100,000-tree campaign. It had one vCPU, 8 GiB RAM, a separate 8 GiB work volume and no virtual network adapter.

Two fresh systemd jobs processed a generated one-chapter EPUB through all three profiles in a single guest boot. All six results reached RELEASED. An independent read checked both inventories, six B ledgers, each handoff and publication, and all nine gates per output. The two jobs produced identical profile hashes. After both jobs finished, the export disk was attached and the export service wrote the second job. The exported manifest, exact directory contents and all three exported EPUB hashes matched.

Intake staged all 13 supplied EPUBs. An independent SHA-256 read of each staged original matched its entry in the private reference. The first supplied book stopped in runtime A before publication. On its previously accepted output, Chromium completed 60 document loads across 30 documents and opened the book with epub.js. WebKit's content process received SIGSEGV. Guest cgroups recorded zero memory-limit hits, OOM kills and PID-limit hits. The UML kernel reported a host-side memory-mapping allocation failure. The supplied collection remains unqualified on that configuration.

In a subsequent boot, UML placed its temporary guest-memory file on a private executable tmpfs. The preceding boot used an overlay filesystem for that file. The kernel, browser binaries, Playwright options and deadlines stayed the same. With tmpfs, WebKit completed the 60 document loads and epub.js open on the same reference EPUB. The diagnostic disk was unmounted and detached before the full input medium was attached.

With guest memory on tmpfs, A produced two device-profile candidates among its first three source audits. One worker crashed and the guest kernel again reported a host-side memory-mapping failure. A then exited before it finished the batch. The supervisor withheld publication. Neither the worker crash nor this incomplete job establishes that an original is malicious.

The packaged generated-book smoke command released all three profiles and rehashed the three temporary exports. A separate ordinary-user Downloads run in the UML guest used the locally tagged image and the actual sudo and Docker commands. It converted the generated EPUB, retained its input digest and original filename, and wrote one user-owned EPUB. The folder also contained a symlink, an unrelated ZIP and a nested EPUB. A focused run on a supplied device-profile book in this guest matched the B ledger, all nine gates and the historical digest.

The private sample acceptance procedure requires two complete jobs, 39 published book/profile outputs in each, actual file hashes matching the historical reference, and an independently rehashed export. The comparison and operator commands are in the [guest guide](README.md).
