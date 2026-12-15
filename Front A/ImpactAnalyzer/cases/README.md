# Pilot cases: two changes in psf/requests

Source: <https://github.com/psf/requests> (Apache 2.0 licence; its `LICENSE` and `NOTICE` files are kept in each copy). These are **input data**, read by the analyzer, not part of its code.

Each case folder holds three inputs that belong together:

| Item | What it is |
|---|---|
| `antes/` | The code before the change, exported from Git |
| `depois/` | The code after the change |
| `alteracao.diff` | The full Git diff between the two |

| Case | Before → after | What changed |
|---|---|---|
| `caso-1-simulado` | `b25c87d` (v2.32.5) → `8f5625c` (local commit made for the evaluation) | `requote_uri` in `src/requests/utils.py` now requires the argument `safe_with_percent`. The call in `PreparedRequest.prepare_url` (`src/requests/models.py:480`) still passes only the URL, so it should be flagged **incompatible** |
| `caso-2-historico` | `bd3cf95` → `751b35c` (a real Requests commit) | `requote_uri(uri)` keeps its signature but handles badly encoded `%` signs differently. The call at `requests/models.py:402` should stay **compatible** |

`requests-jeu-evaluation.json` holds the expected answers (function, caller, line, classification) that `avaliar.py` checks against. Full commit IDs and the original notes, in Portuguese: [`../docs/casos-LEIA-ME.txt`](../docs/casos-LEIA-ME.txt).

The copies include Requests' own test files (`tests/`, `test_requests.py`); `pytest.ini` keeps pytest from running them.
