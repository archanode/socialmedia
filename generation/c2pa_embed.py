"""
REQ-002's provenance half: a C2PA manifest embedded on the FINAL bytes.

What this achieves, and what it does NOT -- read before citing it
------------------------------------------------------------------
Two different things hide behind the word "valid", and 03-TOOLING-PROBE.md §5
separates them explicitly so nothing downstream conflates them:

  * Provenance is embedded and internally verifiable.  **`[V]`, measured.**
    `Reader.get_validation_state()` returns `Valid`, meaning the signature
    verifies against the certificate chain embedded alongside it.

  * A platform reads that manifest and shows an AI label.  **`[M]`, UNTESTED.**
    The chain here is self-signed. Our signer is not on the C2PA trust list --
    getting there costs money and time and is a separate operator decision --
    and it is unverified whether Meta or TikTok surface anything at all from a
    manifest signed by an untrusted issuer.

So: **nothing may treat this manifest as platform-recognised AI disclosure.**
D-49 already routes Facebook disclosure through the caption precisely because
the platform flag was unreachable, and that stays the control. This module is
defence in depth and durable provenance, not the disclosure mechanism.

Why the certificate is a CHAIN
-------------------------------
Every line of the recipe below cost a failed attempt on this machine
(03-TOOLING-PROBE.md §2), and each failure's error message pointed somewhere
other than the cause:

  single self-signed cert          -> "Signature: the certificate is invalid"
  two-cert chain, ta_url=b""       -> "Signature: empty string"
  two-cert chain, ta_url=None      -> Valid

`b""` is not "no timestamp authority", it is an INVALID one, and the error names
neither the field nor the value. The first failure reads like a bad key or a bad
algorithm and is neither -- C2PA wants an end-entity certificate issued by a CA,
presented leaf-first.

Why `compositeWithTrainedAlgorithmicMedia`
--------------------------------------------
Both `trainedAlgorithmicMedia` (purely model output) and
`compositeWithTrainedAlgorithmicMedia` (model output combined with other
material) exist in the IPTC vocabulary. REQ-025 requires that our text, logo and
CTA are composited programmatically AFTER generation -- so by the time these
bytes exist they are, precisely, a composite. The plain AI value would be the
convenient default and would also be a false assertion in a provenance manifest,
which is a worse place to be casually wrong than most.

Why this must be the last write
--------------------------------
Not argued -- measured. 03-TOOLING-PROBE.md §4: sign, then re-encode with Pillow
at quality 85, then read back ->

    ManifestNotFound: no JUMBF data found

The manifest does not degrade and does not warn. It is gone. `verify_manifest`
exists so that a same-process read-back proves the bytes about to be uploaded
still carry it, rather than trusting the embed call's return.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib
from typing import Any

import c2pa
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

#: IPTC digitalSourceType for "generative output combined with other material".
COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA = (
    "http://cv.iptc.org/newscodes/digitalsourcetype/"
    "compositeWithTrainedAlgorithmicMedia"
)

#: Machine-scoped, same location and reasoning as CLAUDE.md deviation 3's secret
#: store: LocalSystem must reach it, and a user profile is exactly what it must
#: not be. The private key here is not a credential to any external service --
#: losing it costs a re-issue and nothing more -- but it signs assertions
#: published under the brand's name, so it is ACLed to SYSTEM/Administrators/
#: operator like everything else under this root.
SIGNING_DIR = (
    pathlib.Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "media-system"
    / "c2pa"
)
KEY_PATH = SIGNING_DIR / "signer-key.pem"
CHAIN_PATH = SIGNING_DIR / "signer-chain.pem"

_ORG = "Zarzilla"
_COUNTRY = "US"
_ROOT_CN = "Media System Local Root CA"
_LEAF_CN = "Media System Content Signer"
_VALID_DAYS = 3650


#: Validation states that mean "the signature verifies against the chain".
#:
#: EXACT membership against an allowlist, not a substring test. The state
#: vocabulary was MEASURED rather than assumed: on this build
#: `str(reader.get_validation_state())` returns the bare word `'Valid'` or
#: `'Invalid'` (2026-09-05), not the `ValidationState.Valid` repr one might
#: expect from an enum. `"Valid" not in state` happens to be correct for those
#: two exact spellings -- the capital V saves it -- but it is correct by
#: accident: a `.casefold()` anywhere, or a future repr of `ValidationState.
#: Invalid`, makes the substring form accept the failure it was written to
#: catch. Exact membership cannot acquire that bug, and an unrecognised state
#: is refused rather than pattern-matched.
#:
#: `Trusted` is the C2PA spec's stronger state -- signer present in a recognised
#: trust list -- and is accepted so that installing a real certificate one day
#: does not start failing every embed. This project's self-signed chain reads
#: `Valid`, and that is NOT platform-recognised disclosure; see the module
#: docstring and `platform_recognised_disclosure`, which stays `None` either way.
VALID_STATES: frozenset[str] = frozenset({"Valid", "Trusted"})


class ManifestMissing(RuntimeError):
    """
    The bytes on disk carry no readable C2PA manifest.

    Raised by `verify_manifest`. In the pipeline this is a hard stop rather than
    a warning: unprovenanced bytes reaching a publish path is the exact failure
    REQ-002's ordering rule exists to prevent, and "we embedded it, the read
    just failed" is not a distinction anyone can make after the upload.
    """


def _name(common_name: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, _ORG),
            x509.NameAttribute(NameOID.COUNTRY_NAME, _COUNTRY),
        ]
    )


def _build_chain() -> tuple[bytes, bytes]:
    """
    Generate a root CA and a leaf it issues. Returns (chain_pem, key_pem).

    The chain is `leaf || root`, leaf FIRST -- that ordering is what C2PA
    accepts, and reversing it fails as an invalid certificate rather than as a
    malformed chain.
    """
    now = datetime.datetime.now(datetime.timezone.utc)

    root_key = ec.generate_private_key(ec.SECP256R1())
    root = (
        x509.CertificateBuilder()
        .subject_name(_name(_ROOT_CN))
        .issuer_name(_name(_ROOT_CN))
        .public_key(root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()),
            critical=False,
        )
        .sign(root_key, hashes.SHA256())
    )

    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(_name(_LEAF_CN))
        .issuer_name(root.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        # emailProtection specifically. C2PA's accepted EKU set is narrower than
        # it looks and this is the value the probe measured working; codeSigning
        # and serverAuth are the intuitive guesses and are not it.
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]),
            critical=False,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
            critical=False,
        )
        .sign(root_key, hashes.SHA256())
    )

    chain_pem = leaf.public_bytes(serialization.Encoding.PEM) + root.public_bytes(
        serialization.Encoding.PEM
    )
    key_pem = leaf_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return chain_pem, key_pem


def ensure_signing_material(
    *, signing_dir: pathlib.Path | None = None
) -> tuple[bytes, bytes]:
    """
    Return (chain_pem, key_pem), generating and persisting them once.

    Reused rather than regenerated per call, so every asset this system signs
    traces to one signer identity. A per-image chain would make the manifests
    mutually unrelatable, which throws away most of what provenance is for.
    """
    directory = signing_dir or SIGNING_DIR
    key_path = directory / KEY_PATH.name
    chain_path = directory / CHAIN_PATH.name

    if key_path.is_file() and chain_path.is_file():
        return chain_path.read_bytes(), key_path.read_bytes()

    directory.mkdir(parents=True, exist_ok=True)
    _harden(directory)

    chain_pem, key_pem = _build_chain()
    # Key first, then chain. `ensure_signing_material` treats "both files
    # present" as done, so writing the chain first would let a crash in between
    # leave a state that reads as complete and is missing the key.
    key_path.write_bytes(key_pem)
    chain_path.write_bytes(chain_pem)
    return chain_pem, key_pem


def _harden(directory: pathlib.Path) -> None:
    """
    ACL the signing directory to SYSTEM / Administrators / the operator.

    Reuses `ops.secrets._harden` rather than re-implementing icacls. Reaching
    for a private name across modules is a smell, and it is still the right
    call: a second hand-written ACL grant string is a second place to get a
    security control subtly wrong, and the two would drift the first time one
    was fixed. If a third caller ever appears, promote it there instead of
    copying it again.

    Best-effort by design. On a machine where `icacls` is unavailable this
    should not stop provenance from being embedded -- the private key protects
    a signature nobody trusts yet, so the failure mode of a loose ACL here is
    materially smaller than the failure mode of unsigned media.
    """
    try:
        from ops.secrets import _harden as harden_dir

        harden_dir(directory)
    except Exception:  # noqa: BLE001 - see docstring
        pass


def build_manifest(
    *,
    model: str,
    prompt_digest: str,
    title: str,
    software_agent: str = "media-system",
) -> dict[str, Any]:
    """
    The manifest asserted over the final bytes.

    `prompt_digest`, not the prompt. A prompt can carry brand strategy, an
    unreleased campaign angle, or an operator's phrasing, and a C2PA manifest is
    published WITH the image -- anything in here is public the moment the post
    is. A digest still answers "was this the brief we recorded?" against
    `generation_jobs.request_json`, which is the forensic question worth being
    able to answer, without publishing the brief itself.
    """
    return {
        "claim_generator_info": [{"name": software_agent, "version": "0.1.0"}],
        "title": title,
        "assertions": [
            {
                "label": "c2pa.actions",
                "data": {
                    "actions": [
                        {
                            "action": "c2pa.created",
                            "digitalSourceType": (
                                COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA
                            ),
                            "softwareAgent": software_agent,
                            "parameters": {
                                "com.zarzilla.model": model,
                                "com.zarzilla.prompt_sha256": prompt_digest,
                            },
                        }
                    ]
                },
            }
        ],
    }


def digest_prompt(prompt: str) -> str:
    """SHA-256 of the scene prompt, hex. See `build_manifest` for why."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def embed_manifest(
    in_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    model: str,
    prompt_digest: str,
    signing_dir: pathlib.Path | None = None,
) -> pathlib.Path:
    """
    Sign `in_path` into `out_path` and verify the result in the same process.

    MUST be the last write in the pipeline. `generate_variant` calls this
    immediately before `upload_asset` and nothing touches the file in between;
    `tests/test_c2pa_embed.py` pins that both directions round.
    """
    source = pathlib.Path(in_path)
    dest = pathlib.Path(out_path)
    if not source.is_file():
        raise FileNotFoundError(f"nothing to sign at {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    chain_pem, key_pem = ensure_signing_material(signing_dir=signing_dir)
    signer = c2pa.Signer.from_info(
        c2pa.C2paSignerInfo(
            alg=b"es256",
            sign_cert=chain_pem,
            private_key=key_pem,
            # None, NOT b"". An empty bytestring is an INVALID timestamp
            # authority rather than an absent one, and it fails as
            # "Signature: empty string" -- a message that names neither the
            # field nor the reason. 03-TOOLING-PROBE.md §2.
            ta_url=None,
        )
    )
    manifest = build_manifest(
        model=model, prompt_digest=prompt_digest, title=dest.name
    )
    c2pa.Builder(manifest).sign_file(str(source), str(dest), signer)

    # Same-process read-back. 03-RESEARCH Pitfall 4 asks for this, and the probe
    # gave it a proven failure mechanism to detect rather than a theoretical one.
    #
    # The STATE is checked, not merely the presence of a manifest (WR-08).
    # `verify_manifest` only raises when `c2pa.Reader` itself throws, and
    # measured on this machine 2026-09-05, both of these SIGN AND READ BACK
    # WITHOUT AN ERROR while reporting `validation_state == 'Invalid'`:
    #
    #   * a chain and a key that do not belong together (IN-02's partial-state
    #     regeneration produces exactly this pair);
    #   * a signed file whose pixels were altered afterwards -- the JUMBF box
    #     survives, so the manifest is present and the hash binding is broken.
    #
    # The second is the one that matters: it is the same event the ordering rule
    # exists to prevent, and until now the read-back reported success on it. The
    # module docstring's whole `[V]` claim is that "the signature verifies
    # against the certificate chain embedded alongside it", which is precisely
    # the thing that was not being asserted.
    state = verify_manifest(dest)["validation_state"]
    if state not in VALID_STATES:
        raise ManifestMissing(
            f"{dest} carries a manifest whose validation state is {state!r}, "
            f"not one of {sorted(VALID_STATES)}. Embedded-but-unverifiable "
            f"provenance is worse than none: it asserts an origin nothing can "
            f"check. Two measured causes -- a mismatched signer key/chain pair, "
            f"and bytes rewritten after the signature."
        )
    return dest


def verify_manifest(path: str | pathlib.Path) -> dict[str, Any]:
    """
    Read the manifest back. Raises `ManifestMissing` if it is absent or unparseable.

    Returns `{"validation_state": ..., "digital_source_type": ..., "action": ...}`.
    `validation_state` being `Valid` means the signature verifies against the
    chain embedded next to it -- see the module docstring before reading more
    into that word than it carries.

    This function REPORTS the state; it does not judge it. A manifest that is
    present and `Invalid` returns normally from here, and that is deliberate:
    a reader that wants to inspect a bad file needs to be able to. The
    fail-closed judgement lives in `embed_manifest`, which is the only place
    that is producing bytes for publication (WR-08).
    """
    target = pathlib.Path(path)
    try:
        reader = c2pa.Reader(str(target))
        state = reader.get_validation_state()
        doc = json.loads(reader.json())
    except Exception as exc:  # noqa: BLE001 - c2pa raises its own error types
        raise ManifestMissing(
            f"no readable C2PA manifest in {target}: "
            f"{type(exc).__name__}: {exc}. If this fired right after a "
            f"successful embed, something WROTE THE FILE AFTERWARDS -- a Pillow "
            f"re-encode leaves 'no JUMBF data found', measured "
            f"(03-TOOLING-PROBE.md §4). Check pipeline ordering before the "
            f"library."
        ) from exc

    active = doc.get("manifests", {}).get(doc.get("active_manifest"), {})
    action: dict[str, Any] = {}
    for assertion in active.get("assertions", []):
        # `startswith`, not equality. MEASURED 2026-09-03: an assertion written
        # with label `c2pa.actions` reads back as **`c2pa.actions.v2`** -- the
        # Rust core normalizes it to the versioned spec label on the way in.
        # 03-TOOLING-PROBE.md did not catch this because it indexed
        # `assertions[0]` positionally; an exact-match lookup silently found
        # nothing and reported `digital_source_type: None`, which is the
        # failure mode that looks like "the manifest is fine, the read is
        # broken" and is neither. Prefix-matching also survives a future
        # `.v3`.
        if str(assertion.get("label", "")).startswith("c2pa.actions"):
            actions = assertion.get("data", {}).get("actions", [])
            if actions:
                action = actions[0]
            break
    return {
        "validation_state": str(state),
        "digital_source_type": action.get("digitalSourceType"),
        "action": action.get("action"),
        # Explicit, so a caller reading this dict cannot accidentally read
        # `validation_state == "Valid"` as a platform disclosure guarantee.
        "platform_recognised_disclosure": None,
    }
