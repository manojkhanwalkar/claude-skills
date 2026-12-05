---
name: crypto-review
description: Fix crypto misuse and non-post-quantum crypto - weak algorithms, reused nonces, bad keys; RSA and ECC moved to ML-KEM and ML-DSA, with tests. Not for auth (service-auth). Args - [path] [--pqc]
license: Apache-2.0
---

# Crypto review

Finds cryptography misuse in code and fixes it, including **quantum-vulnerable public-key crypto** (`--pqc`: RSA, finite-field and elliptic-curve Diffie-Hellman, ECDSA, EdDSA) migrated to the NIST post-quantum standards (ML-KEM, ML-DSA, SLH-DSA). It proves each fix with a known-answer test (a published test vector) or a negative test (tampered input is rejected). `owasp-top10` treats cryptographic failures as one broad category and `service-auth` covers authentication flows; this skill checks the primitives underneath.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules, severity and return shapes. Branch prefix: `crypto/`.

## Arguments

The contract's modes: a path, `--diff [base]`, `--report-only`, `--fix`, `--out FILE`, plus:

- `--pqc` → the post-quantum review and migration (Phase 3). It **builds by default**: it inventories quantum-vulnerable crypto, migrates what the repository controls to PQC (hybrid first), and ships the change as a PR through `pr-review`. `--pqc --report-only` only reports. Without `--pqc`, Phase 2 still flags quantum-vulnerable crypto, with the severity Phase 3 gives it; under a caller (`pr-review`), use that is **already on the default branch** and not added by the diff is a Low pointing to `--pqc`, so a PR is never blocked by a migration it didn't cause.

## Phase 1 – Inventory

List every crypto call site and configuration:
- **Java:** JCA/JCE (`Cipher`, `Mac`, `Signature`, `KeyGenerator`, `KeyPairGenerator`, `SecretKeyFactory`, `KeyAgreement`, `SecureRandom`, `MessageDigest`, `KeyStore`), Bouncy Castle, Tink, JWT libraries (jjwt, Nimbus, Auth0), password encoders, `SSLContext`, `TrustManager`, `HostnameVerifier`;
- **Elsewhere:** Python `cryptography`, `hashlib`, `hmac`, `secrets`, `random`; Node `crypto`; Go `crypto/*`, `math/rand`;
- **Configuration:** TLS versions and cipher suites, keystore and truststore settings, key sizes in properties or IaC, KMS key policies.

For each: the algorithm, mode, padding, key source, IV or nonce source, and what it protects (confidentiality, integrity, passwords, tokens, identifiers).

## Phase 2 – Checks

| Area | Finding |
|---|---|
| Algorithms | DES, 3DES, RC4, Blowfish; MD5 or SHA-1 for signatures or collision-sensitive integrity (HMAC-SHA1 is still acceptable under SP 800-131A: Low at most); RSA under 2048 bits; EC curves under 256 bits; `Cipher.getInstance("AES")` (defaults to ECB) |
| Modes | ECB for anything over one block; CBC or CTR without a MAC (or MAC-then-encrypt); RSA with PKCS#1 v1.5 encryption padding instead of OAEP; RSA signatures without PSS where the protocol allows it |
| Nonces and IVs | a fixed, zero or derived-from-data IV; a GCM nonce that can repeat under one key (random 96-bit nonces past about 2^32 messages, a counter that resets on restart or wraps); a GCM tag shortened below 128 bits |
| Keys | hard-coded keys or keys in the repository; keys from a string or password without a KDF; a KDF without a salt or with a fixed one; one key used for two purposes (encryption and MAC, two tenants); no rotation path |
| Randomness | `java.util.Random`, `Math.random`, `math/rand` or Python `random` for tokens, keys, IVs or ids an attacker must not guess; a `SecureRandom` given a fixed seed |
| Comparison | `equals`, `==` or `Arrays.equals` on MACs, signatures, tokens or password hashes instead of `MessageDigest.isEqual` / `hmac.compare_digest` / `crypto.timingSafeEqual` |
| Passwords | fast hashes (SHA-*, MD5) for passwords; PBKDF2 below the current OWASP iteration count for its hash, bcrypt below cost 10, Argon2id below the OWASP minimum memory and iterations; no per-password salt |
| Identifiers | a plain hash of a low-entropy value (SSN, phone, email) used as a lookup key or filename: brute-forceable; use an HMAC with a secret key, as for any pseudonymised identifier |
| TLS | a trust-all `TrustManager`, `HostnameVerifier` that returns true, TLS below 1.2, certificate checks turned off "for tests" in main code |
| JWT and signatures | covered by `service-auth`; report only the primitive (key size, algorithm) here |
| Quantum-vulnerable | RSA, DH, ECDH, ECDSA or EdDSA protecting data that must stay secret or authentic past about 2030 ("harvest now, decrypt later"): severity as in Phase 3, migrated by `--pqc` |

Check current minimums against the OWASP Password Storage and Cryptographic Storage cheat sheets and NIST SP 800-131A, fetched once and cited with their dates, not from memory.

**Severity:** Critical where it exposes data or lets an attacker forge across users (hard-coded production key, trust-all TLS on an outbound call carrying credentials, a forgeable MAC compare reachable from outside); High for a broken primitive protecting real data (ECB, nonce reuse, fast password hash); Medium for weak-but-not-yet-broken choices and missing rotation; Low for hygiene.

## Phase 3 – Post-quantum migration (`--pqc`)

Read `references/pqc.md` now: the standards, the timelines, what each platform supports, and the migration patterns. Then:

1. **Inventory** every use of quantum-vulnerable public-key crypto from Phase 1, including TLS named groups and certificates, SSH, key wrapping (RSA-OAEP, ECIES, ECDH-derived keys), signatures on tokens, documents, releases and messages, and KMS key specs in IaC. For each, record what it protects, **how long that must stay secret or authentic**, and who is on the other end (our own code, a library default, a partner, a public client).
2. **Rank** by exposure: confidentiality of long-lived data first (key exchange and key wrapping: recorded traffic and stored ciphertext can be decrypted later), then long-lived signatures (firmware, releases, documents, root certificates), then short-lived authentication (sessions, short tokens).
3. **Migrate what the repository controls**, one call site or config per commit:
   - **key exchange and TLS:** enable the hybrid group `X25519MLKEM768` (classical plus ML-KEM-768; `SecP384r1MLKEM1024` or ML-KEM-1024 for CNSA 2.0 systems) where the runtime supports it, keeping a classical fallback only for peers that need it, and record which peers still negotiate classical;
   - **key encapsulation and wrapping** in application code: ML-KEM-768 (ML-KEM-1024 for CNSA 2.0 or top-secret-class data) in a hybrid KEM combined with X25519 through a KDF, through the platform's KEM API, so a break in either part alone does not expose the key;
   - **signatures** where both signer and verifier are in the repository: ML-DSA-65 (ML-DSA-87 for CNSA 2.0), or SLH-DSA for rarely-verified, very long-lived signatures; dual-sign (classical plus PQC) while verifiers move;
   - **symmetric and hashes:** AES-256 and SHA-384 or better for data that must last; AES-128 and SHA-256 stay acceptable elsewhere;
   - **rollout in two releases** wherever a stored or wire format changes (a new key-wrap layout, dual signatures): first ship dual-read and dual-verify, so every instance and a rollback can read both formats; only then turn on the new write format behind a flag, in a later PR. Re-wrapping on access and backfills rewrite stored data: they wait for the user's approval, and the format change is listed under Needs a decision;
   - **crypto agility:** put algorithm choices behind one configuration point and record the algorithm with each stored ciphertext, key and signature, so the next change is a config change.
4. **Prove each change:** a round-trip test (encapsulate then decapsulate, sign then verify), a known-answer test from NIST's ACVP vectors where the library exposes deterministic inputs, a negative test (a tampered signature fails verification; a tampered ML-KEM ciphertext does not throw, by implicit rejection, but yields a different secret, so the wrapped-key unwrap fails; a wrong key fails), an interop test against the other end when it is in the repository, and a TLS test that the hybrid group is negotiated (for example `openssl s_client -groups X25519MLKEM768` against the local server).
5. **What needs a decision**, listed rather than changed: anything a partner, public client or HSM/KMS must also support; certificate chains from an outside CA; JOSE/JWT and COSE signatures whose verifiers are outside the repository (ML-DSA for JOSE and COSE is RFC 9964; migrate in the repository when every verifier is there and its library supports it); stored data that must be re-encrypted or re-signed (a migration plan: dual-read, then re-wrap on access or a backfill job, each run only after the user approves); new dependencies (a PQC provider such as Bouncy Castle) ask first.
6. **Ship** the migration as one PR through `pr-review` (its security pass runs `security-review` on it as for any change), with an inventory table in the PR body: call site, algorithm before and after, what it protects, status (migrated, hybrid, needs a decision, blocked by platform).

Severity for quantum-vulnerable crypto, in every mode: High for key exchange or key wrapping protecting data that must stay secret past 2030; Medium for long-lived signatures and for missing crypto agility; Low for short-lived authentication. Under a caller, use already on the default branch is Low (above).

## Phase 4 – Fix (`--fix`)

One finding per commit, smallest correct change, preferring a high-level API (Tink, libsodium, the framework's password encoder) over hand-assembled primitives:

- each fix with a **known-answer test** (a published vector: NIST CAVP, RFC 4231 for HMAC, RFC 8018 for PBKDF2, RFC 9106 for Argon2) or a **negative test** (tampered ciphertext, a wrong tag or a wrong key is rejected; a reused nonce is refused by the code);
- **data already stored** under the old scheme (ciphertext, password hashes, hashed ids) needs a migration plan: dual-read with re-encrypt on access, rehash on next login, or a backfill job. Write the plan; a migration that rewrites stored data waits for the user's approval;
- a key that was committed is compromised: it goes to `secret-history-scan` and rotation, never only a code change.

## Phase 5 – Report

The contract's table, then the inventory (call site, algorithm, purpose, status), with `--pqc` the quantum-vulnerable inventory and what was migrated, and the migration notes. Run alone, ship the fixes as a PR through `pr-review`; under a caller, return `rows`.

**Not for:** authentication and token flows (`service-auth`), secrets committed to git history (`secret-history-scan`), or PCI and PII control mapping (`compliance-check`).
