# Front A · Requests impact analysis results

**PAi 26 · Thales · L2 prototype**

The prototype found the reference call from `PreparedRequest.prepare_url` to `requests.utils.requote_uri` in both Requests cases. Both cases met the criteria for change detection, call-site location, and signature compatibility.

| Check | Case 1 · Simulated | Case 2 · Historical |
|---|---|---|
| Scope | `src/requests/` | `requests/` |
| Modified definition | `src/requests/utils.py:650` | `requests/utils.py:415` |
| Type of change | Signature and body | Body |
| Reference call site | `src/requests/models.py:480` | `requests/models.py:402` |
| Signature result | Incompatible | Compatible |
| Reason | Missing required keyword-only argument `safe_with_percent` | The single argument still matches the signature |

The prototype found two additional calls in `SessionRedirectMixin.resolve_redirects`. These are on lines 215 and 217 of `src/requests/sessions.py` in case 1, and on lines 135 and 137 of `requests/sessions.py` in case 2. Source inspection confirmed the calls. All three are incompatible in case 1 and compatible with the signature in case 2. The reference dataset labels the `prepare_url` call site in each case.

## Historical behavior check

In case 2, the signature `requote_uri(uri)` stayed the same. The change added an `InvalidURL` handler and a fallback for malformed percent sequences. In the previous live OpenRouter run, the model suggested examining URL preparation and redirection. We tested the two historical snapshots locally with simulated redirects and without HTTP traffic. A URL containing `%ppicture` raised `InvalidURL` before the change and became `%25ppicture` afterward. URLs already containing `%25ppicture` produced the same result in both snapshots.

That earlier run demonstrated a concrete behavior hypothesis for this change. The English edition uses the same analysis and asks the model to respond in English. Its OpenRouter verification uses simulated responses. A live response depends on the workspace key and selected model.

## Coverage

| Call graph measure | Simulated case | Historical case |
|---|---:|---:|
| Python files indexed | 18 | 79 |
| Function and method definitions | 240 | 533 |
| Resolved internal call sites | 115 | 152 |
| Calls with no confirmed internal target | 792 | 1,555 |

The graph covers direct calls that can be resolved statically. Built-ins, external code, uncertain object types, and other dynamic cases can appear among unresolved calls. The reference set covers two edits to one function. Wider coverage and the usefulness of AI require evaluation across more changes.

Run `python evaluate.py --save` to refresh the outputs in `resultados/`. Revision IDs and reference checks are bundled with the snapshots.
