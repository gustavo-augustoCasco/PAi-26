# ImpactAnalyzer: who is affected when a Python function changes

PAi 26 THALES · Frente A · L2 prototype, by Bruno

Give it a code change (a Git diff). It finds each function that changed, then every function in the project that **calls** it, and tells you, for each call: the file, the line, and whether the arguments passed still fit the new signature. It never edits code: the decision stays with the developer.

Analogy: you change the shape of a plug. The tool lists every socket in the house that uses that plug and says which ones no longer fit.

The full original documentation, in Portuguese, is in [`docs/LEIA-ME.md`](docs/LEIA-ME.md); the pilot results are in [`docs/Resultados-L2.md`](docs/Resultados-L2.md). The program's messages and option names are in Portuguese.

## Quick start

All commands are run from this folder (`cd "Front A\ImpactAnalyzer"`). Nothing to install: only Python 3.12+.

1. **Run the demo** on the two included cases (a few seconds, no internet, no key):

   ```powershell
   python avaliar.py
   ```

   It analyzes both cases and checks them against the expected answers. The last line should be `Resultado: 2/2 casos de referência aprovados.`

2. **Analyze your own project** (any Git repository with at least one commit). It compares the last commit (`HEAD`) with the files as they are saved on disk now:

   ```powershell
   python analisar_impacto.py --repo "C:\path\to\my-project"
   ```

   It only reads: no branch switch, no commit, nothing sent anywhere. New files not yet added to Git are left out.

3. **Analyze two folders without Git**: the code before, the code after, and the diff between them:

   ```powershell
   python analisar_impacto.py --antes cases/caso-1-simulado/antes --depois cases/caso-1-simulado/depois --diff cases/caso-1-simulado/alteracao.diff --escopo src/requests
   ```

### Options

| Option | What it does |
| --- | --- |
| `--repo <folder>` | Analyze the uncommitted changes of a local Git repository |
| `--antes <folder> --depois <folder> --diff <file>` | Analyze two exported versions and their unified diff (no Git needed) |
| `--escopo <paths...>` | Only these folders/files (relative to the project root). Include the changed function **and** where its callers may be. Default: every Python file |
| `--detalhes` | Also list the calls the tool could not link to a function (built-ins, external libraries...) |
| `--json` | Structured output, with the full call graph (`grafo.nos`, `grafo.ligacoes`, `grafo.nao_resolvidas`) |
| `--ia` | Optional: also ask an OpenRouter model whether the *behaviour* change can affect each caller. Sends code to OpenRouter: **public code only**. Key and model in `Front A\.env` (see [Front A/README.md](../README.md)) |
| `--modelo <ID>` | With `--ia`: the OpenRouter model for this run (otherwise `OPENROUTER_MODEL`) |
| `--listar-modelos` | List the models your key may use (sends no code) |

`--ia` sends one request with, at most, six caller/function pairs and 24 000 bytes of code. The model's answers are kept apart from the signature check and are labelled as hypotheses to confirm with tests.

Exit code: `0` analysis done (even if it found incompatible calls), `1` error (or `--ia` got no usable answer), `2` wrong command-line options.

## Reading the result

For each changed function, each call is classified:

| Label | Meaning |
|---|---|
| **INCOMPATÍVEL** (incompatible) | The call no longer fits the signature, e.g. a new required argument is missing |
| **COMPATÍVEL** (compatible) | The arguments still fit. The function's *behaviour* may still have changed: review or test it |
| **INCONCLUSIVA** (inconclusive) | The target was found, but the tool can't be sure (e.g. `*args`, decorators) |

"Calls without a confirmed target" (`chamadas sem destino interno confirmado`) are calls to things outside the project (built-ins, libraries) or resolved only at run time. A high count is normal and does **not** mean errors.

What it does **not** do: follow indirect chains (A calls B calls the changed C), know the runtime type behind `obj.method()`, check types or values, run the project, or fix anything.

## Results on the pilot cases

Two changes in the public [psf/requests](https://github.com/psf/requests) library, both to the function `requote_uri`:

| Case | Change | Expected | Found |
|---|---|---|---|
| 1 · simulated | A new required argument `safe_with_percent` | Caller `PreparedRequest.prepare_url` becomes **incompatible** | ✔ incompatible, missing argument named |
| 2 · real commit [`751b35c`](https://github.com/psf/requests/commit/751b35c346e1cf373fcf4b2f19683ebfbd9dae3d) | Same signature, different handling of `%` | Same caller stays **compatible** | ✔ compatible |

In both cases it also found a second caller (`resolve_redirects`, 2 calls), checked by hand. Two cases are too few to measure precision and recall. Details: [`docs/Resultados-L2.md`](docs/Resultados-L2.md).

## Tests

```powershell
python -m unittest discover -s tests
```

or `python -m pytest` (after `python -m pip install -r requirements.txt`). 25 tests; 3 of them build temporary Git repositories and are skipped if Git is not installed. The OpenRouter tests use simulated answers: they spend nothing.

`python avaliar.py --salvar` reruns the demo and rewrites the reports in `results/`.

## Using it from Python (for Front C)

```python
from impacto import analisar, ErroEntrada

resultado = analisar(repo="../requests", escopo=["src/requests"])
for mudanca in resultado["alteracoes"]:
    for uso in mudanca["chamadas"]:
        print(uso["chamador"], uso["arquivo"], uso["linha"], uso["compatibilidade"])
```

The result is a plain dictionary (JSON-serializable) with the keys `estado`, `origem`, `modo`, `escopo`, `resumo`, `alteracoes`, `avisos` and `grafo`. `analisar` raises `ErroEntrada` on bad input.

## Folder layout

| Path | What it is |
|---|---|
| `analisar_impacto.py` | Command line: reads the options, prints text or JSON |
| `avaliar.py` | Demo: runs the two cases through the command line, then compares with the expected answers |
| `impacto/entradas.py` | Gets the diff and the files (Git mode or folders mode) |
| `impacto/diferencas.py` | Tracks old and new line numbers in each diff hunk |
| `impacto/grafo.py` | Builds the call graph from the code (Python's `ast`): definitions, imports, who calls whom |
| `impacto/assinatura.py` | Checks whether a call's arguments fit a signature (`inspect.Signature.bind`, without running anything) |
| `impacto/analise.py` | Links each diff hunk to its function, looks up callers, builds the report |
| `impacto/ia.py`, `impacto/openrouter.py` | Optional `--ia` mode: builds the context, calls OpenRouter over HTTPS, checks the answers |
| [`cases/`](cases/README.md) | The two pilot cases (copies of Requests source) and the expected answers |
| `results/` | Reports produced by `avaliar.py --salvar` (committed, for reference) |
| `tests/` | Regression tests |
| `docs/` | Bruno's original Portuguese documentation and the pilot results |
