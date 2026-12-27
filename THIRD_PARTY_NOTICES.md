# Third-party notices

This file lists the licences found in the components Atlas depends on or ships, from the licence audit of 27 Dec 2026. Each entry says how the finding was established. "Verified" means read from the installed package or the file in this repository. "Unverified" means the claim comes from upstream knowledge or a vendor page and has not been read from the artefact.

Nothing here is a legal opinion. The owner's product licence decision is still open: the root `LICENSE` is MIT, and `core/` and `kit/` declare no licence.

The licence gate (`scripts/licence_check.py`, run by the CI security job) checks the Python distributions installed in that environment. It does not read the licences of native libraries inside a wheel, except for GPL, AGPL and SSPL text in files named like bundled notices. The entries below cover what it cannot see.

## Project

| Component | Licence | Status |
|---|---|---|
| Atlas root (`LICENSE`) | MIT | Verified (file). Applies to the repository root. |
| `core/` and `kit/` | None declared | Verified (no licence file or metadata). Owner decision open. |

## Fonts (bundled in `core/tools/static/fonts/`)

| Component | Licence | Status |
|---|---|---|
| Inter (`inter-latin-wght.woff2`) | SIL Open Font License 1.1 | Verified: `core/tools/static/fonts/LICENSE-Inter.txt` is the full OFL 1.1 text. The licence file names Italic TTFs that are not in the repository. |
| Fraunces (`fraunces-latin-wght.woff2`) | SIL Open Font License 1.1 | Verified: `core/tools/static/fonts/LICENSE-Fraunces.txt` is the full OFL 1.1 text. No Reserved Font Name was found. |

The fonts are served by `core/tools/atlas_web.py` and `core/tools/atlas_style.py`. They are not in the Python package data, so they do not travel in a built wheel.

## Runtime Python dependencies with a licence concern

| Component | Licence | Status |
|---|---|---|
| pillow-heif 1.9.0 (core dependency) | Metadata: BSD-3-Clause. Binary wheels: GPLv2 | Verified from the wheel: `licenses/LICENSES_bundled.txt` says the binary wheels are GPLv2 because they bundle libx265 (GPLv2). The same file lists libheif and libde265 (LGPLv3). Versions 0.18 to 1.8 were not checked. The licence gate refuses this wheel. Owner decision open (drop it from required dependencies, or use an LGPL-only build). |
| opencv-python 5.1.0.95 (dev, via rapidocr-onnxruntime) | Apache-2.0 (metadata) | Verified from the wheel: it bundles FFmpeg (LGPL), Qt 5.15.19 (LGPLv3), libgfortran (GPL-3.0 with GCC runtime exception), OpenBLAS (BSD), libaom, libdav1d, libvpx, libpng and libavif. The wheel has no licence directory. The licence gate refuses it on the bundled notice. Not shipped to users yet. |
| sqlcipher3-binary 0.6.0 (`secure` extra, encrypted database) | MIT (metadata, pysqlite text) | Verified: the wheel bundles OpenSSL libcrypto (OpenSSL 3, Apache-2.0). The wheel's licence file does not include the SQLCipher (Zetetic) notice or the OpenSSL notice. The SQLCipher terms were not read. Unverified for SQLCipher. |
| numpy 2.4.6 (dev) | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 (metadata) | Verified from metadata. The wheel bundles libgfortran (GPL-3.0 with GCC runtime exception) and OpenBLAS (BSD). Zlib and CC0-1.0 are not on the licence gate's allow list. |
| geonamescache 3.0.2 (dev, place names in photos) | MIT (code) | Code licence verified (metadata). The data comes from GeoNames, which upstream describes as CC BY 4.0, so attribution is expected. Unverified: the upstream terms were not re-read and no attribution text is in the repository. |
| rapidocr-onnxruntime 1.4.4 (dev) | Apache-2.0 (metadata) | Verified (metadata). The wheel ships no licence file. It bundles PP-OCRv4 ONNX models from PaddleOCR. The PaddleOCR licence (Apache-2.0 upstream) is unverified. |
| onnxruntime 1.32.0 | MIT (metadata) | Verified (metadata). The wheel's `ThirdPartyNotices.txt` mentions GPL only inside an MPL-2.0 definition and an Mbed TLS dual-licence line. The licence gate has a reviewed exception for this file. |
| playwright 1.66.1 (`browser` extra) | Apache-2.0 (metadata) | Verified (metadata). The browser binaries (Chromium, FFmpeg) are downloaded separately and were not in the audited environment. Their licences are unverified. |
| certifi 2026.11.20 | MPL-2.0 | Verified (metadata). Unmodified MPL-2.0 files need their source to be available. |
| tqdm 4.70.2 | MPL-2.0 AND MIT | Verified (metadata). Check whether it ships in the product runtime. |
| pathspec 1.1.1 | MPL-2.0 | Verified (classifier). Dev and tooling only. |

Other installed packages were checked by the licence gate and have licences on its allow list: cryptography (Apache-2.0 OR BSD-3-Clause), pillow (MIT-CMU), pypdf (BSD-3-Clause), onnxruntime (MIT), ruff (MIT, classifier), and others. The full list is produced by running `python3 -I scripts/licence_check.py` in the environment.

Packages the licence gate refuses in the audited set and that need an owner decision: numpy (Zlib, CC0-1.0), setuptools (no licence declared in its metadata), pillow-heif and opencv-python (bundled GPL text, above).

## Model weights (not yet in the repository)

| Component | Licence | Status |
|---|---|---|
| Gemma 4 26B-A4B (planned local model) | Apache-2.0 per vendor documentation | Unverified. The licence text and Gemma terms were not archived. The model manifest needs the licence file and its hash before import. |
| GPT-OSS-20B (planned fallback model) | Apache-2.0 per vendor documentation | Unverified. The same archiving step applies. |

No model entry exists in the repository yet, so nothing is loaded.

## Optional extras not installed in the audited environment

| Component | Licence | Status |
|---|---|---|
| llama-cpp-python (`gguf` extra) | MIT (upstream) | Unverified. |
| pyobjc-framework-* (`macos` extra) | MIT (upstream) | Unverified. Cannot be installed on Linux. |
| cyclonedx-bom (CI) | Apache-2.0 (upstream) | Unverified. |

## Verified notices still to ship

Before any distribution, the notices above that are Verified and carry an attribution or source-offer term (OFL 1.1 font notices, LGPL and GPL text bundled with opencv and numpy, OpenSSL Apache-2.0, and the MPL-2.0 source availability) must be shipped with the build. The repository does not yet have a build that does this.
