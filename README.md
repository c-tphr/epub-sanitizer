# EPUB CDR

EPUB CDR reconstructs EPUB 2 and EPUB 3 inputs as static EPUB 3.3 publications. It emits new XHTML, CSS, navigation, metadata, image containers and ZIP records. Output fonts can only come from digest-pinned upstream sources. A content-derived UUID lets the verifier compare the entire rebuilt archive byte for byte.

[Sample acceptance results and reader checks](VALIDATION.md)

## Omarchy guest

The dedicated x86-64 guest launcher runs intake, reconstruction, verification and export inside one VM boot. [Convert EPUBs in Downloads](omarchy/README.md#convert-epubs-in-downloads) · [Installation and qualification](omarchy/README.md) · [First test with a generated EPUB](omarchy/README.md#first-test-with-a-generated-book)

## Local batch

Use Linux x86-64 with Docker, space for two runtime filesystems, and a private directory for the book collection. Build from this checkout. The build fetches the pinned browser image, Python wheels, fonts, EPUBCheck, epub.js and renderer. Book processing runs offline.

```sh
docker build -t epubcdr:local .
python tools/local_batch.py /private/sample-epub-files.zip /private/cdr-run
python tools/acceptance_report.py /private/cdr-run/inventory.json /private/cdr-run /private/cdr-run/verification.json
```

A build environment with a private HTTPS certificate authority can pass its public CA bundle using `--secret id=build_ca,src=/path/to/public-ca-bundle.pem`. The build consumes this bundle during dependency installation.

The default batch runs `device`, `web-strict` and `kindle`. Use repeated `--profile` arguments to select destinations. For each profile the runner starts independent A and B containers. A sees the input directory and a candidate destination. B sees candidates and its own publication destination. The host stages the outer sample archive under content hashes and keeps the EPUB contents opaque. Keep the run directory private and outside desktop sync or indexing paths.

Under each profile, `candidates/` contains A's reconstructions and audit files. `sanitized/` contains B's publications, audits, and SQLite ledger. A published filename starts with the first 16 hexadecimal digits of the original SHA-256. The inventory maps it to the original filename. The ledger records the full digests, profile, settings and build fingerprint. Running the command again checks stored output hashes and resumes the batch.

## CLI

The container entry point is `epubcdr`. A root orchestrator starts unprivileged workers. Use the local batch runner for the two-runtime mount layout. In a provisioned runtime the commands are:

```sh
epubcdr sanitize /private/input.epub /private/candidate.epub --profile device
epubcdr verify /private/candidate.epub --profile device
epubcdr batch A /private/inputs /private/candidates --profile web-strict
epubcdr batch B /private/candidates /private/sanitized --profile web-strict
```

`sanitize` writes a candidate and an audit. `verify` returns verification results. The B batch is the publication entry point. Use identical settings in both runtimes.

| Setting | Default | Behavior |
| --- | --- | --- |
| `--profile` | `device` | Device uses native MathML. Web-strict and Kindle render formulas to PNG. Kindle omits CJK subsets and tries lower JPEG qualities down to 70 before enforcing the 50 MB cap. |
| `--embed-fonts` | `needed` | Also accepts `all` and `none`. |
| `--links` | `text` | Also accepts `drop` and `live-https`. The latter keeps validated HTTPS links with visible destinations. |
| `--mathml`, `--svg` | `native`, `raster` | Profile requirements take precedence for math. SVG always becomes raster content. |
| `--on-recovery` | `accept` | `reject` refuses input that requires HTML5 recovery. |
| `--fxl-fallback` | `raster` | `reject` refuses complex fixed-layout pages. |
| `--keep-isbn` | `yes` | Preserves checksum-valid ISBNs. |
| `--retention-pass`, `--retention-min` | `98`, `90` | Control advisory review routing in percent. |
| `--jpeg-lossless` | off | Reconstruct eligible photographs from bounded numerical DCT data and check decoded pixel agreement. |
| `--requantize` | off | Perturb channels by at most one using a deterministic coordinate-based rule that is stable on subsequent passes. |

## Reconstruction and verification

The ZIP reader checks header agreement, file tiling, names, decompressed lengths, CRCs and a second ZIP interpretation. XML decoding and prolog checks precede parsing and XHTML recovery. The resource graph feeds a closed document IR. CSS selectors match the source document, but the output uses generated classes. Page layout, formulas, images, links and symbol substitutions each have an explicit disposition.

Each book gets an isolated Python interpreter, resource limits, a private temporary directory and a network syscall filter. Each asset gets a fresh worker. A separate unprivileged broker launches Chromium renderers under a memory cgroup for jobs that require Chromium's large virtual address reservation. The book worker stays under its own 4 GiB hard limit. The startup probe checks code permissions, private-file and Drive visibility, and socket denial.

The writer checks the types, vocabulary, attribute values, pixel lengths and references that cross the worker boundary. Ordinary JPEG compression can change an image again on the second decode and encode. The encoder tests for a stable JPEG within a fixed budget and uses lossless PNG when convergence fails. This can enlarge illustrated books. Photographs eligible for the lossless switch use independently reconstructed JPEG headers and scans.

Runtime B treats its candidate as an input, reconstructs it, and requires literal byte equality. Downstream validators receive the locally regenerated publication. Gate records cover the canonical ZIP, fixed point, static allowlists, XML/HTML5 agreement, actual Chromium/WebKit loads, epub.js activity on open, font provenance, EPUBCheck 5.3.0 and nh3. EPUBCheck 5.3.0 targets EPUB 3.3. The epub.js activity probe enables scripted content in both browsers. It uses Chromium script instrumentation and WebKit report-only script-policy events. Parser agreement compares exact text, namespace, element order and attributes.

A's advisory compares normalized source text with reconstructed text and counts headings, images, tables, internal links, notes and navigation entries. The ordered retention measure uses a conservative bound for large repetitive passages. B also computes the text hash of the serialized chapters. B issues `RELEASED` or `REVIEW` after the gates pass. `DEGRADED` goes under `held/`. A structural rejection or DRM marker is recorded as `QUARANTINED`. A gate failure is `REFUSED`. A reason code by itself does not establish malicious intent.

## Colab notebooks

Start A and B in **separate fresh runtimes**. A opens the originals. B only receives candidates, their advisory records and scoped output capabilities. The notebook setup expects Python 3.12 on Linux x86-64, a Java runtime with the source launcher/compiler module, libseccomp, the required browser libraries, an unprivileged worker identity and a memory cgroup. Staging directories and capability manifests must be private. The startup test aborts if Ghostscript or a readable Drive mount is present.

- [A processing notebook](notebooks/A-process.ipynb)
- [B verification notebook](notebooks/B-verify.ipynb)

Provision one HTTPS capability per object and operation. The manifest is a JSON array, stored at `/content/capabilities.json` with mode `0600`. Supply each notebook with its own manifest. Credentials and signed URLs must stay out of source control and audit files.

```json
[{
  "input_sha256": "<64 hexadecimal characters>",
  "get": "<scoped GET for this runtime's input>",
  "put_book": "<scoped PUT for its candidate or release>",
  "put_audit": "<scoped PUT for its per-book audit>",
  "put_ledger": "<scoped PUT for its batch checkpoint>"
}]
```

B also needs `get_audit` for A's advisory and `put_held` for a degraded result. Give B's credentials access only to candidate and output objects. A checkpoint uploads after each book. Preserve the returned SQLite file to resume an interrupted runtime with the same settings and output objects. The local Docker batch exercises the same reconstruction, verification, audit and publication code paths.

## Tests

```sh
docker run --rm --network=none --read-only --memory=4g --pids-limit=512 \
  --tmpfs /tmp:rw,nosuid,nodev,size=2g --shm-size=512m \
  -e EPUBCDR_TEST_CONTAINMENT=1 -e HYPOTHESIS_STORAGE_DIRECTORY=/tmp/hypothesis \
  --entrypoint python epubcdr:local -m pytest -q -p no:cacheprovider
docker run --rm --network=none --entrypoint python -e PYTHONPATH=/opt/epubcdr \
  epubcdr:local tools/output_campaign.py --trees 100000
```

The generated-IR campaign batches independent trees into chapters and publications and checks round-trip structure, G1, G3, G4 and EPUBCheck. Hypothesis exercises serialization with text metacharacters and multilingual content. Tests also cover recovery, containment, JPEG coefficients, SVG, math, fixed layout and custom symbols. The Atheris entry point accepts `zip`, `xml`, `css` and `ir` as its first argument followed by libFuzzer options and corpus directories. Use a disposable, resource-limited runtime for fuzzing.

To stage the two pinned public reference publications, run `python -m tools.public_corpus /path/to/private-inputs` from the repository root. Their source URLs, SHA-256 digests and expected dispositions are in [the public corpus manifest](tests/corpus/public.json). Use separate A and B runs as for the supplied sample books.

For a dependency update, regenerate the platform wheel hashes, verify upstream font and binary digests, rebuild both runtimes, and rerun the property campaign, corpus, browser tests and sample acceptance report. Run these local commands when checking monthly browser drift or preparing CI.

## Limits

Rebuilt text and pixels can still carry persuasive content, watermarks or steganography. Re-encoding removes source containers and active features. Reader bugs triggered by allowed output content remain possible. Unsupported CSS, font effects and fixed-layout transforms can change appearance. Fidelity metrics guide human review. Physical-reader behavior, assistive-technology behavior and hosted Colab deployment require testing in those environments.
