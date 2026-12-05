# Post-quantum migration reference

Read by `crypto-review --pqc`. Facts here change quickly: before relying on a platform row, check the runtime's current release notes and the library's documentation (fetched once per run, cited with their dates), and say in the report which facts were checked and which come from this file.

## What a quantum computer breaks

| Primitive | Effect of a large quantum computer | Action |
|---|---|---|
| RSA (encryption, signatures, key transport) | Broken (Shor) | Replace with ML-KEM / ML-DSA |
| Finite-field DH, ECDH (X25519, P-256, …) | Broken (Shor) | Hybrid with ML-KEM |
| ECDSA, EdDSA (Ed25519, Ed448), DSA | Broken (Shor) | ML-DSA (or SLH-DSA) |
| AES, ChaCha20 | Weakened (Grover, square-root speed-up) | AES-256 for long-lived data |
| SHA-2, SHA-3, HMAC | Weakened slightly | SHA-256 fine for most uses; SHA-384+ for long-lived signatures |

**Harvest now, decrypt later:** traffic recorded today and data encrypted under a quantum-vulnerable key exchange or key wrap can be decrypted once such a computer exists. That is why confidentiality of long-lived data comes first, ahead of signatures, which only need to be safe at the time they are verified.

## Standards

- **FIPS 203, ML-KEM** (from CRYSTALS-Kyber): key encapsulation. Parameter sets ML-KEM-512, -768 (the usual default), -1024.
- **FIPS 204, ML-DSA** (from CRYSTALS-Dilithium): signatures. ML-DSA-44, -65 (the usual default), -87.
- **FIPS 205, SLH-DSA** (from SPHINCS+): hash-based signatures; large and slow, but rest only on hash security. Suits rarely verified, very long-lived signatures (firmware, roots).
- **FN-DSA** (from Falcon, FIPS 206) and **HQC** (a second KEM) were still being standardised when this file was written: check their status before using them.
- **Hybrid TLS key exchange:** `X25519MLKEM768` (IETF draft, widely deployed by browsers, Cloudflare, Go, OpenSSL 3.5+ and BoringSSL). Prefer the hybrid over pure ML-KEM for TLS today.
- **Timelines:** NIST IR 8547 (final, October 2026) deprecates quantum-vulnerable algorithms, including 128-bit-strength RSA and ECC, after 2030 and disallows them after 2035; NSA's CNSA 2.0 asks national-security systems to prefer PQC from 2025 and use it exclusively by 2030–2033 depending on the system, with ML-KEM-1024 and ML-DSA-87.
- **JOSE / JWT, COSE, X.509 and CMS:** PQC identifiers are recent RFCs (ML-DSA for JOSE and COSE: RFC 9964) or drafts; library support varies. Treat these as "needs a decision" unless every verifier is in the repository and its library supports them.

## Platforms

| Platform | KEM | Signatures | TLS hybrid | Notes |
|---|---|---|---|---|
| **Java (JDK 24+)** | `KeyPairGenerator.getInstance("ML-KEM")` with the `javax.crypto.KEM` API (JEP 496) | `KeyPairGenerator` / `Signature.getInstance("ML-DSA")` (JEP 497) | Check the JDK's release notes for hybrid named groups (`jdk.tls.namedGroups`); JDK 27+ makes `X25519MLKEM768` a default TLS group (JEP 527); otherwise Bouncy Castle's JSSE provider (`bctls-jdk18on`), or terminate TLS at a proxy that supports it | SLH-DSA: Bouncy Castle. Builds for an older JDK → `org.bouncycastle:bcprov-jdk18on` (PQC and the BCPQC provider; there is no `bcpqc` artifact), a new dependency: ask first |
| **Bouncy Castle (Java)** | ML-KEM | ML-DSA, SLH-DSA | BCJSSE with hybrid groups | Pin the version from Maven Central; check its release notes |
| **Go 1.24+** | `crypto/mlkem` | Check `crypto` and `x/crypto` for ML-DSA | `X25519MLKEM768` enabled by default in `crypto/tls` | `CurvePreferences` can restrict it: check it isn't excluded |
| **OpenSSL 3.5+** | ML-KEM | ML-DSA, SLH-DSA | `X25519MLKEM768` in the default groups | Older OpenSSL: the oqs-provider (liboqs) |
| **Python** | Check `cryptography`'s release notes for ML-KEM / ML-DSA; otherwise `liboqs-python` (a native dependency: ask first) | same | Follows the linked OpenSSL | |
| **Node.js** | Check the release notes of the running major for ML-KEM / ML-DSA in `crypto` | same | Follows the bundled OpenSSL | |
| **Cloud KMS / HSM** | Check the provider's key specs for ML-KEM / ML-DSA | same | Load balancers and CDNs: check their PQC TLS policy | A KMS without PQC keys blocks key-wrap migration: needs a decision |

## Patterns

- **Hybrid KEM for key wrapping:** prefer a library hybrid KEM (X-Wing, or HPKE with an ML-KEM or hybrid KEM) over building one. If you must combine by hand, derive the wrapping key with HKDF over a domain label and `ss_MLKEM ‖ ss_X25519 ‖ ct_X25519 ‖ pk_X25519` (the X25519 ephemeral share and the recipient's X25519 public key, as NIST SP 800-56C and SP 800-227 require, so the key stays bound to the X25519 exchange if ML-KEM falls), then wrap the data key with AES-256-GCM (or AES-KW). Store a version byte and both ciphertexts with the wrapped key.
- **Envelope re-wrap:** data encrypted under a data key wrapped with RSA or ECDH needs only its data keys re-wrapped, not the data re-encrypted: first release dual-read (accept old and new wrapping); a later release writes the new format behind a flag; re-wrap on access and the backfill job run only with the user's approval; then remove the old path.
- **Dual signatures:** sign with both the classical and the PQC key while verifiers move; a verifier accepts either during the transition and requires PQC after a cut-over date recorded in the design doc.
- **Crypto agility:** algorithm names and parameter sets in one configuration point; an algorithm identifier stored with each ciphertext, key and signature; tests that fail if a call site bypasses the configuration point.
- **Sizes:** ML-KEM-768 public keys are 1,184 bytes and ciphertexts 1,088 bytes; ML-DSA-65 signatures are 3,309 bytes and public keys 1,952 bytes. Check column widths, header limits (cookies, JWTs in headers), message size caps and MTU-sensitive protocols before switching.

## Tests

- **Known-answer:** NIST ACVP vectors for ML-KEM (keyGen, encap/decap) and ML-DSA (keyGen, sigGen, sigVer), run only where the API accepts deterministic seeds; otherwise round-trip plus negative tests.
- **Negative:** a flipped bit in an ML-KEM ciphertext yields a different shared secret (implicit rejection) so decryption of the wrapped key fails; a flipped bit in a message or signature fails verification; a key from another pair fails.
- **TLS:** the server negotiates `X25519MLKEM768` with a hybrid-capable client (`openssl s_client -groups X25519MLKEM768`, or the JDK's debug output) and still serves a classical-only client when the fallback is kept.
