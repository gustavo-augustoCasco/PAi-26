# PAi 26 · Thales | Python change impact analysis

**Front A · L2 prototype with optional L3 behavior analysis**

The prototype finds functions that call a modified function and reports each call site, its location, and whether the arguments still match the signature. The optional OpenRouter stage proposes possible behavior changes and tests to verify them. The developer reviews the report and decides how to act.

## Run the included demo

Open a terminal in the extracted folder containing `analyze_impact.py` and `evaluate.py`. Use Python 3.12 or 3.13. On Windows, `py -3` also works if `python` is unavailable.

~~~sh
python evaluate.py
~~~

Both Requests reference cases should pass. The demo reads the bundled snapshots locally and requires only the Python standard library. Run `python evaluate.py --save` to refresh the English reports and comparison JSON in `resultados/`.

## Enable OpenRouter behavior analysis

Use an API key from the **Thales - ECL PAi 26** workspace and choose a model available to that key. In PowerShell, load the key into the current session using hidden input.

~~~powershell
$env:OPENROUTER_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host "OpenRouter API key" -AsSecureString)).Password
python analyze_impact.py --list-models
~~~

Run the historical Requests example with the same model tested in the Portuguese prototype. If your workspace uses another model, pass its ID with `--model`.

~~~powershell
python analyze_impact.py --before casos/caso-2-historico/antes --after casos/caso-2-historico/depois --diff casos/caso-2-historico/alteracao.diff --scope requests --ai --model "openai/gpt-4.1-mini"
~~~

The terminal shows the static findings and the **BEHAVIOR ANALYSIS · OPENROUTER** section. The model instructions request explanations and suggested tests in English. You can also set `OPENROUTER_MODEL` instead of passing `--model`. With `--ai` omitted, the analysis runs locally.

Use the OpenRouter option with public code or unclassified code authorized for that service. Keep the key in your local session. The included Requests examples are public.

The integration sends one request with up to six modified-function and caller pairs and a 24,000-byte context limit. It groups multiple call sites in the same caller and includes the relevant function diff, caller snippets, and signature findings. The model cites a numbered line and the program displays the matching source text. Review behavior hypotheses against the code or confirm them with tests. If the API or response validation fails, the terminal shows the static report and the reason for the failure.

## Analyze a local Git repository

Save your Python edits in a local repository with at least one commit. Install Git for this mode, then pass the repository path.

~~~sh
python analyze_impact.py --repo "../my-project"
python analyze_impact.py --repo "../my-project" --scope src tests
python analyze_impact.py --repo "../my-project" --json > report.json
~~~

The comparison uses local `HEAD` and the saved working tree. It includes staged and unstaged changes to tracked paths. Add a new file to Git to include it in the diff. The tool reads the repository and keeps Git operations read-only. Add `--details` to inspect calls whose targets were not confirmed. Add `--help` to list all options.

## Reproduce the two snapshots

The snapshots retain their original paths so existing demo commands still work. Both of these commands perform static analysis.

**Case 1 · Simulated signature change**

~~~sh
python analyze_impact.py --before casos/caso-1-simulado/antes --after casos/caso-1-simulado/depois --diff casos/caso-1-simulado/alteracao.diff --scope src/requests
~~~

**Case 2 · Historical behavior change**

~~~sh
python analyze_impact.py --before casos/caso-2-historico/antes --after casos/caso-2-historico/depois --diff casos/caso-2-historico/alteracao.diff --scope requests
~~~

The original Portuguese commands and option names remain accepted, including `python analisar_impacto.py`, `python avaliar.py`, `--antes`, `--depois`, `--escopo`, and `--ia`. They produce the English output in this edition.

## Interpret the report

- **Direct dependency** identifies a call to the modified function. The graph points from caller to callee and the analysis looks up incoming edges.
- **Incompatible signature** indicates an argument mismatch, such as a missing required argument.
- **Compatible signature** indicates that the current signature accepts the arguments. The returned value, exceptions, or other behavior may still change.
- **Inconclusive signature** flags calls that need more information, for example when argument unpacking or decorators prevent a reliable check.
- **Calls with no confirmed internal target** can include code outside the scope, built-ins, and dynamic calls. This count describes graph coverage.
- **Possible impact** in the OpenRouter section is a hypothesis with a source reference. The cited line is checked against the supplied context. A code review or test verifies the behavior itself.

Exit codes are `0` for a completed run, `1` for an input, execution, or complete AI assessment failure, and `2` for invalid command-line arguments. A signature incompatibility is a report finding.

## Integration and tests

The existing Python entry point `impacto.analisar` returns the structured report. The English edition uses JSON schema version 2 with English fields and status values. For example, `changes[].calls[]` holds the call sites, `graph.unresolved_calls` lists unresolved calls, and `ai.assessments` contains the optional model results. Consumers of the Portuguese schema should update their field mappings before switching.

~~~python
from impacto import analisar

report = analisar(repo="../requests", escopo=["src/requests"])
for change in report["changes"]:
    for call in change["calls"]:
        print(call["caller"], call["file"], call["line"], call["compatibility"])
~~~

~~~sh
python -m unittest discover -s testes -v
~~~

The OpenRouter tests simulate responses and check the English instructions, formatting, and evidence validation. The fixtures come from [Requests](https://github.com/psf/requests). Their original Python files, diffs, and license notices are preserved. See [the L2 results](Results-L2.md) and [fixture notes](casos/README.txt) for details.
