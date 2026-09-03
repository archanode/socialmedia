# Phase 3 tooling probe — measured, not assumed

**Date:** 2026-09-03
**Machine:** the production desktop, Python 3.14.3, project venv
**Why:** `03-01-PLAN.md` makes C2PA embedding the last write of the tracer. Every
part of that was a plan assumption. C2PA signing is the classic step that reads
fine in a plan and then burns a day, so it was executed against the real library
before execution starts rather than during it.

Probes ran against a throwaway `--target` directory. **The project venv was not
modified** — nothing here has been added to `requirements`; that is 03-01's job.

---

## 1. Availability

| Tool | State | Consequence |
|---|---|---|
| `c2pa-python` 0.37.8 | **wheel available, loads** | Wave 1 unblocked, no operator action |
| `Pillow` 12.3.0 | **wheel available** | compositing unblocked |
| `ffmpeg` / `ffprobe` | **absent from PATH** | confirms RESEARCH; 03-05 correctly isolated |
| `c2patool` (CLI) | **absent** | not needed — the Python binding is sufficient |

`c2pa_python-0.37.8-py3-none-win_amd64.whl`, 86.5 MB, bundling c2pa Rust SDK
**0.90.15**. The wheel is `py3-none`, not `cp314` — it reaches the Rust core over
a stable FFI, so the Python version is not a constraint and a 3.14 wheel gap
cannot bite us here. **No Rust toolchain is required.**

## 2. The certificate recipe — the non-obvious part

C2PA will not sign with just any key. Two attempts failed before one worked, and
both failures are ones the plan would otherwise have hit at execution time:

| Attempt | Result |
|---|---|
| single self-signed cert (CA:false, EKU emailProtection) | `Signature: the certificate is invalid` |
| two-cert chain, `ta_url=b""` | `Signature: empty string` |
| two-cert chain, `ta_url=None` | **Valid** |

The recipe that works:

- **A chain, not a lone certificate.** A self-signed root CA (`CA:true`,
  `keyCertSign`) plus a leaf *issued by that root*. `sign_cert` is the
  concatenated PEM, **leaf first, then root**. A single self-signed cert is
  rejected outright — this is the failure most likely to be mistaken for a bad
  key or a bad algorithm.
- **Leaf extensions:** `BasicConstraints(ca=False)` critical,
  `KeyUsage(digital_signature=True)` critical, `ExtendedKeyUsage([emailProtection])`.
- **`ta_url=None`, never `b""`.** An empty bytestring is not "no timestamp
  authority" — it is an invalid one, and the error message (`empty string`) does
  not say which field it means.
- `alg=b"es256"` against P-256 (`SECP256R1`) keys.
- `cryptography` 50.0.0 is already a project dependency, so the chain can be
  generated locally with nothing new added.

## 3. `digitalSourceType` — plain AI is the wrong value for this pipeline

Both of these exist in the enum:

- `TRAINED_ALGORITHMIC_MEDIA` (12) — output purely of a generative model
- `COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA` (8) — generative output combined
  with other material

Our images are generated and *then composited* with logo and programmatic text
(REQ-025 requires exactly that). So the accurate assertion is
`compositeWithTrainedAlgorithmicMedia`, and the plans should say so rather than
defaulting to the plain AI value. Signed and read back correctly as:

```
http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia
```

## 4. C2PA-as-last-write is now demonstrated, not argued

The research asserted that a later write destroys the manifest. Measured on this
machine, with this toolchain:

```
sign                7029 -> 49715 bytes,  validation state: Valid
Pillow re-encode at quality 85
read back           ManifestNotFound: no JUMBF data found
```

The manifest does not degrade or warn. It is **gone**. This is what makes the
ordering load-bearing rather than stylistic, and it hands 03-01 a ready-made
regression test: composite-then-sign passes, sign-then-composite fails with
`ManifestNotFound`. That test cannot pass vacuously — it fails if the ordering
is ever reversed.

## 5. Open question — do NOT record this as settled `[V]`

`get_validation_state()` returned **`Valid`** for a chain we generated ourselves.
That means *the signature verifies against the embedded chain*. It does **not**
mean the signer is on the C2PA trust list, and it is **unverified** whether Meta
or TikTok surface an AI label from a manifest signed by an untrusted issuer.

Two distinct things sit behind one word "valid":

- provenance is embedded and internally verifiable — **achieved, `[V]`**
- a platform reads it and shows an AI label — **`[M]`, untested**

REQ-002 is satisfied on the first reading, and D-49 already routes Facebook
disclosure through the caption precisely because the platform flag was not
reachable — so the second is defence in depth, not the control. Getting on a
trust list costs money and time and is a separate operator decision. **Nothing
should be written that treats a self-signed manifest as platform-recognised AI
disclosure.**
