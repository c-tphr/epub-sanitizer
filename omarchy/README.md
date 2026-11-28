# Omarchy VM

Run the entire batch in one boot of a dedicated x86-64 Omarchy VM. An unprivileged intake container reads the transfer medium. For each profile, a fresh A container constructs candidates and a fresh B container reconstructs and verifies them. The guest supervisor stages opaque bytes, checks B's ledger and publishes the completed batch. Containers share the guest kernel. A clean recovery snapshot belongs to the hypervisor and should predate the first book.

## Provision the guest

Allow about 4 vCPUs, 16 GiB of RAM and 80 GiB of disk to start. Allocate space separately for Omarchy and Docker, a bounded private work filesystem, and removable transfer media. An 8 GiB work filesystem suffices for the supplied sample set. Size larger batches for originals, candidates, handoff copies, B outputs, publication copies and incomplete jobs. A subvolume sharing the system Btrfs filesystem draws from the same storage pool and fails the work-volume check.

Enable Intel VT-x or AMD-V and use the hypervisor's hardware-assisted x86-64 mode. With KVM on a single physical host, select the host CPU model using `host-passthrough`. The browser and EPUBCheck deadlines run on the guest clock. Record the hypervisor, acceleration mode and guest CPU model with the sample acceptance result.

1. While the VM is empty, provision the Omarchy guest, Docker Engine with cgroup v2 controllers, and the reviewed checkout. Use an administrator account for Docker. The intake operator only needs the fixed systemd operations below. Docker group membership grants control over the guest.
2. If provisioning a minimal Omarchy guest, install the distribution packages for Docker Engine, Buildx and Python using the normal Arch update procedure. Build the pinned pipeline image in the guest, or import a previously reviewed image using `docker load`. Record the full image ID alongside the checkout commit. The service uses this ID and runs Docker with `--pull=never`.

```sh
sudo pacman -Syu --needed git docker docker-buildx python
git clone --branch omarchy-vm --single-branch https://github.com/c-tphr/epub-sanitizer.git
cd epub-sanitizer
sudo systemctl enable --now docker
sudo docker build -t epubcdr:omarchy .
```

Take the clean recovery snapshot with the guest powered off. Disconnect the virtual NIC before processing. Disable host folders, clipboard sharing, drag-and-drop, and automatic mounting. Use the guest's text console with the desktop session stopped so thumbnailers, indexers and readers never inspect the incoming books. Keep the checkout, Docker daemon, service files, and image-ID configuration under administrator control.

## Convert EPUBs in Downloads

After building `epubcdr:omarchy`, disconnect the VM’s virtual network adapter. If the books are in the host’s Downloads folder, transfer the EPUBs into the guest first. Run this command from the checkout as your usual guest user:

```sh
python -I omarchy/convert.py "$HOME/Downloads"
```

It reads loose `.epub` files in that folder, one book at a time. Each book goes through the same offline probe, intake, A, B, ledger and publication checks as the batch service. The default is the `device` profile. Add `--profile kindle` or `--profile web-strict` for those destinations. The command prompts for sudo to use the local Docker image and create bounded temporary guest filesystems. Its working files and audits are temporary. Only RELEASED copies go into `Downloads/Sanitized EPUBs/`, under their original filenames. A subsequent run creates a new output directory.

The personal folder and outputs are opened by your normal user. The privileged worker receives one already-open input stream. The containers see that staged book and its job files. This workflow needs the built image and checkout. The persistent service installation, work disk and export disk apply to the longer batch workflow below.

## Tidy the sanitized library

From the checkout in the offline guest, preview filename and metadata changes for `~/Downloads/Sanitized EPUBs/`:

```sh
python -I omarchy/tidy.py
```

To apply that cleanup:

```sh
python -I omarchy/tidy.py --apply
```

Names use `Book Title - Author.epub`. Multiple authors appear in credit order. A book without an author uses its title. Collisions receive numbered suffixes. The script normalizes Unicode and spacing in bibliographic text and removes duplicate records with identical language, role and refinements. It preserves ISBNs, publisher, credits, series, series position and rights. It reads the embedded metadata offline.

For each change, the script verifies a rebuilt EPUB through A and B and checks the metadata graph and the book’s content before updating the library. It stores the previous file under its original name in the hidden `.epubcdr-backup-…` directory printed during the run. A second preview shows which changes remain. The Downloads converter and persistent batch service continue to use their existing naming rules.

Pass a quoted directory path to target a different output folder. For books originally converted with another profile, pass `--profile kindle` or `--profile web-strict` when applying changes. Use the checkout and the existing `epubcdr:omarchy` image from the conversion.

## Install the persistent batch service

For jobs with retained audits and removable exports, install the systemd supervisor after the image build:

```sh
image=$(sudo docker image inspect --format '{{.Id}}' epubcdr:omarchy)
sudo bash omarchy/install.sh "$image"
```

For the runtime archive used in verification, copy the archive into the empty guest and run these commands there. The checksum covers the compressed archive. Docker checks the content-addressed layers during import.

```sh
echo '43f9d5e34a602b59951aaf27bdd43f8c537fe52a82a6edbcd8dfb2c9bfab3712  runtime.tar.gz' | sha256sum --check &&
sudo docker load --input runtime.tar.gz &&
image=$(sudo docker image inspect --format '{{.Id}}' epubcdr:local) &&
sudo bash omarchy/install.sh "$image"
```

## First test with a generated book

On a newly provisioned VM, disconnect its virtual network adapter and stop the desktop session. From the checkout, run:

```sh
sudo python -I omarchy/smoke.py
```

This command creates a one-chapter EPUB and runs the installed supervisor with its pinned image, fresh A and B containers, and all three profiles. It mounts three temporary guest filesystems under a new directory in `/run`. It opens the export filesystem after publication, rehashes all three exported EPUBs and removes the temporary filesystems on exit. A successful run ends with `PASS: 3 profiles released, 3 exported EPUBs rehashed.` It needs no private samples, reference report or preformatted data disks. For sample acceptance, continue with the persistent volumes below.

## Mount storage

The following examples assume already formatted, distinctly labeled guest volumes. The installer creates the mount points and leaves existing filesystems intact. The launcher checks the mount boundaries, ownership, permissions and available work space.

```sh
sudo mount -o rw,nodev,nosuid,noexec LABEL=CDRSTATE /var/lib/epubcdr-vm
sudo chown root:root /var/lib/epubcdr-vm
sudo chmod 0700 /var/lib/epubcdr-vm
sudo systemctl start epubcdr-vm@qualify
sudo mount -o ro,nodev,nosuid,noexec LABEL=CDRINPUT /mnt/epubcdr-input
```

Use a dedicated work filesystem with a fixed capacity. This bounds writes from the container even when processing exhausts free space. Use a Linux filesystem supporting directory fsync and atomic rename for work and export. The read-only input medium may contain loose `.epub` or `.quarantined` files and ZIP bundles at its top level. The guest container's UID/GID 65534 must be able to read them. An ISO with ordinary readable files works. For ext4, the transfer operator can grant group 65534 traverse/read access when preparing the medium. Keep this media exclusive to the dedicated VM.

## Process and export

```sh
sudo systemctl start epubcdr-vm@run
sudo journalctl -u epubcdr-vm@run -b --no-pager
```

One invocation runs intake, all three profiles, B verification and private publication. The journal prints a job ID and outcome counts. The authoritative publication is `/var/lib/epubcdr-vm/<job-id>/release/`. The private inventory maps source names to hashes. Repeated identical inputs share a publication and retain all source labels. The intake limit is 10,000 books, 500 MB per EPUB, and 2 GB of decompressed EPUBs per batch. Source filenames never become output paths.

After completion, attach the export disk. Substitute the recorded 32-character job ID below.

```sh
sudo mount -o rw,nodev,nosuid,noexec LABEL=CDREXPORT /mnt/epubcdr-export
sudo systemctl start epubcdr-vm@export-JOBID
sudo umount /mnt/epubcdr-export
```

Each export contains profile directories with hash-named EPUBs and a manifest containing B's status and SHA-256. RELEASED and REVIEW are exportable. The manifest retains the REVIEW designation. DEGRADED and REFUSED books remain in the private work area. NO_CANDIDATE means A produced an audit without a candidate. Its original disposition is in the private A audit. Batch completion records those outcomes even for a mixed collection. The 13-book qualification requires every result to be RELEASED.

A worker timeout or validator crash fails sample acceptance. A can label a timed-out book `QUARANTINED` in its private audit. Preserve the original and the reason code for a rerun. Classifying the source as malicious requires separate evidence.

A system or verification error leaves the job without a completed release directory. Retrying starts a new job with fresh containers. Earlier completed jobs remain addressable by their own IDs. Inspect the journal and retain incomplete job files for diagnosis. If the guest kernel or daemon may have been compromised, stop the guest and recover from the clean snapshot before trusting another release.

## Runtime boundaries

| Phase | Read-only input | Writable destination |
| --- | --- | --- |
| Intake | Incoming medium, supervisor's reviewed code | Bounded temporary memory. A length-delimited stream transfers opaque bytes to the supervisor. |
| A | Hash-named originals, reviewed code | This job's private candidate directory |
| B | Private copy of expected candidate EPUBs and advisory JSON, reviewed code | A new private verifier directory |
| Export | Completed private publication and manifest | Temporary export directory, atomically renamed after the last digest check |

The supervisor confirms container removal before handing data to the next phase. It checks lengths, file types and link counts when copying the handoff. A's SQLite files stay private. Publication requires matching B ledger/audit records, matching candidate and release bytes, and evidence for all nine gates. The service calls the guest's local Docker socket. Intake, A and B receive no socket, display session, host home or writable code mount.

Containers have a read-only root, no external network, 6 GiB of memory, zero swap, up to two CPUs, 512 PIDs and a 3 GiB temporary filesystem. The launcher inspects the actual controller files inside the container. Each job first exercises containment, MathML rendering and fixed-layout rendering on generated content. Qualification also runs the full image test suite, supervisor regressions and the 100,000-tree output campaign. Keep networking disconnected while running the service. The supervisor checks the guest's link state before intake, before A and B, and before publication. Its systemd service permits only Unix sockets and denies IP traffic.

## Verify a deployment

For sample acceptance, run two new jobs from the 13-book input medium. Give the administrator's comparison process the private reference report from the original acceptance run. From the checkout:

```sh
sudo python -m tools.verify_omarchy /private/reference/verification.json \
    /var/lib/epubcdr-vm/FIRST_JOB_ID /var/lib/epubcdr-vm/SECOND_JOB_ID \
    --export /mnt/epubcdr-export/epubcdr-SECOND_JOB_ID
```

The comparison requires 78 released book/profile outputs, the same image in both jobs, the original pipeline build fingerprint, the original SHA-256 values, all B gates and both B ledgers. It checks each handoff file and the actual published bytes. Run the command with the export volume mounted to verify its manifest, exact file set and 39 file hashes. Omit `--export` for an initial check before attaching the volume. Originals, candidate databases and private reference reports belong outside Git. Repeat qualification after changing the kernel, Docker Engine, supervisor or runtime image.

[Omarchy test results and tested configurations](VALIDATION.md)
