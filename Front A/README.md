# Front A: impact analysis of code changes

When a Python function changes, which other functions call it, and do those calls still work?

| Folder | What it is |
|---|---|
| [`ImpactAnalyzer/`](ImpactAnalyzer/README.md) | L2 prototype (by Bruno): reads a Git diff, finds every function that calls a changed function, and checks whether the call's arguments still fit the new signature. Optional: asks an OpenRouter model whether the *behaviour* change can affect each caller |
| `.env.example` | Template for the OpenRouter settings (key and model), only needed for the optional AI mode |
| `.env` | Your own key and model. **Never committed**: each person creates their own |

You need **Python 3.12 or newer**. The analyzer uses only Python's standard library, so there is nothing to install to run it.

---

## Settings: OpenRouter key and model (only for `--ia`)

The normal analysis runs entirely on your computer and needs no key. Only the optional `--ia` mode (and `--listar-modelos`) talks to OpenRouter. It reads `Front A\.env`, the same way Front B reads `Front B\.env`.

1. Get a key at <https://openrouter.ai/keys> (for the project's workspace, pick the organization **Thales - ECL PAi 26**). Use the copy button so you get the whole key.
2. From the repository root, copy the template and open it:

   ```powershell
   Copy-Item "Front A\.env.example" "Front A\.env"
   notepad "Front A\.env"
   ```

3. Paste the key after `OPENROUTER_API_KEY=` and a model ID after `OPENROUTER_MODEL=`, then save.

Variables already set in the terminal (`$env:OPENROUTER_API_KEY = ...`) take priority over the file.

> **Never commit `.env` or paste your key anywhere else.** The repo's `.gitignore` already keeps `.env` out of Git.
> **Only public code** may be sent with `--ia`, never the client's code.

---

## If something goes wrong

The messages are in Portuguese:

| Message | What to do |
|---|---|
| `Configure OPENROUTER_API_KEY ...` | Create `Front A\.env` from `.env.example` (steps above). |
| `Chave recusada` (HTTP 401) | Key is wrong, expired or deleted. Make a new one. |
| `Créditos ou orçamento indisponíveis` (HTTP 402) | The key is out of credits or hit its limit. |
| `Requisição rejeitada` (400) / `não está disponível` (404) | The model ID is wrong. List the allowed ones with `python analisar_impacto.py --listar-modelos`. |
| `Indique um modelo permitido com --modelo ou OPENROUTER_MODEL` | Set `OPENROUTER_MODEL=` in `Front A\.env`, or pass `--modelo <ID>`. |
| `Escolha apenas --repo ou o conjunto --antes, --depois e --diff` | Give either a Git repository, or the two folders plus the diff, not both. |
| `Git não encontrado` | `--repo` mode needs Git installed. The `--antes/--depois/--diff` mode does not. |
