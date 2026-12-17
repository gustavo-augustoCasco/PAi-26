REQUESTS CHANGE IMPACT EVALUATION

Upstream source
https://github.com/psf/requests

Each case folder contains two exported source snapshots (antes/ and depois/)
and the corresponding unified Git diff (alteracao.diff). The paths preserve
the original demo layout.

CASE 1 — SIMULATED INCOMPATIBLE CALL
Before  b25c87d7cb8d6a18a37fa12442b5f883f9e41741 (Requests 2.32.5)
After   8f5625c86b4afe6c1db319ff0cbe373b9067fde1 (local evaluation commit)

The revised requote_uri in src/requests/utils.py requires the keyword-only
argument safe_with_percent. PreparedRequest.prepare_url still passes only
the URL at src/requests/models.py:480.

CASE 2 — SIGNATURE-COMPATIBLE HISTORICAL CHANGE
Before  bd3cf95e34aa49c8d764c899672048df107e0d70
After   751b35c346e1cf373fcf4b2f19683ebfbd9dae3d

The function retains the signature requote_uri(uri) and changes how certain
malformed percent sequences are encoded. The reference call remains at
requests/models.py:402. In this historical revision the package is at the
repository root under requests/.

The expected results and supporting evidence are in
requests-jeu-evaluation.json. The Requests snapshots and diffs retain
their original source content and license notices.
