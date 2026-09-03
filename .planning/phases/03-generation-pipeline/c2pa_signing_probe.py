"""Establish the exact certificate recipe C2PA will accept from a local signer.

Attempt 1 (a single self-signed cert) failed with "the certificate is invalid".
The C2PA spec wants an end-entity cert issued by a CA, so try a two-cert chain:
a self-signed root, and a leaf it signs, presented as leaf-then-root PEM.
"""
import datetime, json, pathlib, tempfile
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from PIL import Image
import c2pa

out = pathlib.Path(tempfile.mkdtemp(prefix="c2pa2_"))
now = datetime.datetime.now(datetime.timezone.utc)


def nm(cn):
    return x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, cn),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Zarzilla"),
        x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
    ])


# --- root CA, self-signed ---
root_key = ec.generate_private_key(ec.SECP256R1())
root = (
    x509.CertificateBuilder()
    .subject_name(nm("Media System Local Root CA"))
    .issuer_name(nm("Media System Local Root CA"))
    .public_key(root_key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now - datetime.timedelta(days=1))
    .not_valid_after(now + datetime.timedelta(days=3650))
    .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    .add_extension(x509.KeyUsage(
        digital_signature=True, content_commitment=False, key_encipherment=False,
        data_encipherment=False, key_agreement=False, key_cert_sign=True,
        crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
    .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()),
                   critical=False)
    .sign(root_key, hashes.SHA256())
)

# --- leaf, issued BY the root ---
leaf_key = ec.generate_private_key(ec.SECP256R1())
leaf = (
    x509.CertificateBuilder()
    .subject_name(nm("Media System Content Signer"))
    .issuer_name(root.subject)
    .public_key(leaf_key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now - datetime.timedelta(days=1))
    .not_valid_after(now + datetime.timedelta(days=3650))
    .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
    .add_extension(x509.KeyUsage(
        digital_signature=True, content_commitment=False, key_encipherment=False,
        data_encipherment=False, key_agreement=False, key_cert_sign=False,
        crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]),
                   critical=False)
    .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()),
                   critical=False)
    .add_extension(
        x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
        critical=False)
    .sign(root_key, hashes.SHA256())
)

chain_pem = (leaf.public_bytes(serialization.Encoding.PEM)
             + root.public_bytes(serialization.Encoding.PEM))
key_pem = leaf_key.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
)
print("chain built   : leaf(EKU emailProtection, CA:false) <- self-signed root CA")

src = out / "src.jpg"
Image.new("RGB", (640, 640), (28, 74, 52)).save(src, quality=92)

manifest = {
    "claim_generator_info": [{"name": "media-system", "version": "0.1.0"}],
    "title": "probe.jpg",
    "assertions": [
        {
            "label": "c2pa.actions",
            "data": {"actions": [
                {"action": "c2pa.created",
                 "digitalSourceType":
                     "http://cv.iptc.org/newscodes/digitalsourcetype/"
                     "compositeWithTrainedAlgorithmicMedia"},
            ]},
        }
    ],
}

signer = c2pa.Signer.from_info(c2pa.C2paSignerInfo(
    alg=b"es256", sign_cert=chain_pem, private_key=key_pem, ta_url=None,
))
dest = out / "signed.jpg"
c2pa.Builder(manifest).sign_file(str(src), str(dest), signer)
print("SIGNED        :", src.stat().st_size, "->", dest.stat().st_size, "bytes")

reader = c2pa.Reader(str(dest))
state = reader.get_validation_state()
print("validation    :", state)
doc = json.loads(reader.json())
m = doc["manifests"][doc["active_manifest"]]
act = m["assertions"][0]["data"]["actions"][0]
print("action        :", act.get("action"))
print("sourceType    :", act.get("digitalSourceType"))

# The property the pipeline actually depends on: a later write DESTROYS the
# manifest. This is why C2PA must be the last write, and it should be provable.
print()
im = Image.open(dest)
recompressed = out / "recompressed.jpg"
im.save(recompressed, quality=85)
try:
    r2 = c2pa.Reader(str(recompressed))
    print("after re-encode: manifest STILL PRESENT ->", r2.get_validation_state())
except Exception as e:
    print("after re-encode: manifest GONE ->", type(e).__name__, str(e)[:80])

print()
print("RESULT: local two-cert chain signing WORKS.")
