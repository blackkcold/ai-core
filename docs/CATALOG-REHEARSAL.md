# Rehearse a signed advisory catalog offline

Use a private empty directory with the [verified v1.18.0 wheel](DISTRIBUTIONS.md),
the existing optional `cryptography>=46` verifier and the two reviewed examples
[producer](../examples/catalog_rehearsal.py) and [reader](../examples/catalog_reader.py).
The wheel does not include the example scripts. No account, network fetch,
workflow dispatch, signing secret or new service is required for the exercise.

## 1. Review the candidate

```sh
python -I catalog_rehearsal.py --as-of 2026-12-28 --provider deepseek --model deepseek-v4-pro
```

This is a historical fixture date. Never backdate a live review. The existing
offline candidate validator checks exact sources and observation dates. The
example selects one current direct ID for the supplied day, rejecting future
or stale observations and router listings. It does not fetch prices. The
review includes the wheel version, candidate revision, digest of the dated
offline view, selected source and date, and exact proposed v1 snapshot.
Effective date, entitlement and signature expiry remain unknown. The
feature list is empty because pricing alone cannot prove capabilities.

Inspect the exact ID, channel, revision and the absence of execution fields.
Review the source through the existing [price review process](PRICING.md#daily-operations)
before considering any real change. Compare against the previously approved
snapshot, including removals. Record the exact evidence and reviewer in a
separate review record. For this fixture only, copy the printed review_sha256
into the command below after inspection. A matching digest checks reproducibility.
It cannot establish reviewer identity or confer production approval.

## 2. Stage once

```sh
python -I catalog_rehearsal.py --as-of 2026-12-28 --provider deepseek --model deepseek-v4-pro --reviewed-sha256 REVIEWED_DIGEST --stage run
```

The example rebuilds the review, refuses drift and refuses existing output
directories. It signs only revision 1 on the rehearsal channel with a new
in-memory test key. The payload is deterministic. A new key gives a different
envelope. Only run/public/models.json belongs on the simulated mirror. The
review record and run/host/test.pub must remain outside it. The test pin is
passed by the local operator to a separate reader. This single-machine
exercise does not establish a production distribution chain.

## 3. Check as a separate consumer

```sh
python -I catalog_reader.py --pin run/host/test.pub --mirror run/public/models.json --state reader.db
python -I catalog_reader.py --pin run/host/test.pub --mirror run/public/models.json --state reader.db --refresh
python -I catalog_reader.py --pin run/host/test.pub --mirror run/public/models.json --state reader.db --refresh
```

Expect bundled data, one verified update and then a deferred read on v1.18.
Check status and source even when the reader exits normally. Only the file
transport reads the mirror. An injected GET counts as one fixture read and
zero network calls. The same envelope verifies on v1.17 with the original
explicit per-call refresh behavior. New readers report unknown local age for
an old cache without timestamps. V1 has no signed expiration. A recent fetch
cannot prove a recent publication. Even a stale revision may still verify.

For automated coverage run
`python -m unittest discover -s tests -p 'test_catalog*.py' -v`
in the checkout with the verifier installed. Four v1.18 readers sharing
SQLite spend one refresh slot. A wrong signing key leaves the previous
snapshot available. A separate test key exercises revisions 1, 2, replayed 1,
conflicting 2 and corrective 3. Restore earlier content with a higher signed
revision under the same authorized pin. Never delete the reader database or
accept a new key from a mirror to undo a revision. Starting a new rehearsal
with a fresh key creates a different trust scope.

## Before any public launch

- Treat scheduled review.json as untrusted, unsigned candidate evidence.
  Check the main commit, run, event, attempt, artifact digest, coverage and
  missing fields. With no prior accepted snapshot, a null diff is unknown.
  Never feed that artifact directly to a signer. A route listing cannot
  establish a direct model price. [GitHub scheduling](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
  can be delayed. [Workflow artifacts](https://docs.github.com/en/actions/concepts/workflows-and-actions/workflow-artifacts)
  and release checksums are distinct from publisher signatures.
- Require a separate decision on a named key custodian, recovery and
  revocation. Prefer an offline operator-held signing key with independent
  review of the exact snapshot digest. Keep CI read-only for candidate
  generation. The publisher should only receive the approved envelope.
  Ship the pinned public key, channel and fixed HTTPS URL through a separately
  reviewed host release. V1 binds the channel and payload, not the URL.
- Gate a live pilot on a clean host install, initial minimum revision,
  interrupted atomic publication, mirror rollback, stale display, key
  rotation and recovery with no routing, authorization or price effects.
  The rehearsal does not add a minimum revision or rotation mechanism.
  Signed expiry requires a separate compatibility decision. Retain v1
  unknown semantics until then.

See the [existing host contract](INTEGRATION.md#optional-online-model-metadata-separate-from-routing)
and [Ed25519 library API](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/).
