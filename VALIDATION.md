# Local validation

On November 21, 2026, runtime B released all 39 publications from the 13-book sample archive. The private inventory was reconciled against every EPUB entry in the uploaded ZIP. The following counts refer to the supplied books.

| Profile | Inputs | Released | Review | Held | Quarantined | Refused |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Device | 13 | 13 | 0 | 0 | 0 | 0 |
| Web-strict | 13 | 13 | 0 | 0 | 0 | 0 |
| Kindle | 13 | 13 | 0 | 0 | 0 | 0 |

The minimum ordered text retention was **99.8644%**. The two runtimes had separate filesystems and scoped mounts. B had access to candidates and their advisory records. The acceptance report reconciled A's candidate and B's release with both audit files and both SQLite ledgers for every book and profile. All nine gates passed. B reproduced each candidate byte for byte, including its content-derived UUID.

B performed **9,240 browser document loads** across XHTML and HTML interpretations in Chromium 151.0.7922.34 and WebKit 26.5. The epub.js 0.3.93 open probe observed zero book script executions and zero external requests in both engines. EPUBCheck 5.3.0 reported zero errors and zero fatal errors on all releases.

## Additional checks

- The local test suite passed 63 tests and four subtests, including the containment and renderer integration tests.
- A seeded campaign checked 100,000 generated IR trees in batches. The canonical container, static vocabulary, XML/HTML5 tree agreement, exact IR round-trip and EPUBCheck all passed.
- Atheris completed bounded runs for ZIP, XML, CSS and EPUB-to-IR processing, including 2,500 iterations through the full CSS cascade.
- The pinned Project Gutenberg and Standard Ebooks publications both reached RELEASED under the device profile.
- The A and B notebooks' processing cells ran in separate provisioned containers against a local TLS service with method- and object-scoped access. The test verified both ledger uploads, the audit transfers and literal equality of candidate and release.
- Thorium 3.5.1, Calibre 7.6.0 and KOReader 2026.07.1 opened each of the 14 distinct release byte streams. Each showed a nonblank view and responded to navigation. Identical SHA-256 values connect these desktop checks to all 39 book/profile outputs.
- Thorium displayed the red left page and blue right page together in both a generated comic and a captioned picture book. These fixtures also retained their spine spread properties.

## Fidelity and coverage limits

One additional generated picture book placed white captions over colored artwork without declaring a CSS background for the captions. The hidden-text rule resolved a white background, removed the captions and routed the book to DEGRADED. The audit recorded the loss. A fixture with an explicit black caption background retained its text and reached RELEASED.

Hosted Colab, Apple Books, Kindle Previewer and Send to Kindle, and physical e-readers still require checks in their respective environments. The specification's downstream 50-book sample per profile and the external DistriNet adversarial suite also remain open. This run used inert defensive fixtures and the supplied collection. GitHub Actions and scheduled drift runs are deferred to the CI phase.

## Reproduction

The README describes the image build, local batch, independent acceptance report, property campaign and public corpus. The test runtime was Linux x86-64 with Python 3.12. Its package fingerprint was `4d6f86a9bb5c5195b3e5fb237e855e41ab5a873de0947dc3de595e57d87a654d`. Keep sample bundles, per-book audit files, ledgers, capability URLs and verification reports in private storage.

[Local batch and test commands](README.md)
