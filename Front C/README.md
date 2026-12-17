# Front C: integration of Front A and Front B

One command for a Git repository. It looks at the repository's state and sends it to the right front:

```
                    Git repository
                          │
           merge conflicts in progress?
             yes │                  │ no
                 ▼                  ▼
     Front B · MergeSolver     uncommitted changes?
     proposes a resolution       yes │        │ no
     for each conflict               ▼        ▼
                         Front A · impact-l2        nothing to do
                         lists who calls each
                         changed function and
                         whether the call still fits
```

The two routes chain naturally: after Front B resolves a merge, you review and `git add` the files, run the command again, and Front A tells you which callers the merged changes break.

| Folder | What it is |
|---|---|
| [`Integrator/`](Integrator/README.md) | The command (`pai.py`) and its code |
| `.env.example` | Template for the settings shared by both fronts (key and model) |
| `.env` | Your own key and model. **Never committed**: each person creates their own |

You need **Python 3.12 or newer** and **Git**, plus Front B's two packages:

```powershell
python -m pip install -r "Front C\Integrator\requirements.txt"
```

---

## Settings: one key and one model for both fronts (once per computer)

Front C reads `Front C\.env` and checks the settings **before** doing any work, so a run never stops halfway. Front A and Front B then both use this same key and model.

1. Get a key at <https://openrouter.ai/keys>. Use the copy button so you get the whole key; it starts with `sk-or-v1-`.
2. From the repository root, copy the template and open it:

   ```powershell
   Copy-Item "Front C\.env.example" "Front C\.env"
   notepad "Front C\.env"
   ```

3. Paste the key after `OPENROUTER_API_KEY=` and a model ID after `OPENROUTER_MODEL=` (from <https://openrouter.ai/models>), then save.

Variables already set in the terminal take priority over the file, and `--model <ID>` overrides the model for one run. With `--no-ai`, no key is needed and nothing is sent.

> **Never commit `.env` or paste your key anywhere else.** The repo's `.gitignore` already keeps `.env` out of Git.
> **Only public code** may be sent to OpenRouter, never the client's code. Use `--no-ai` for anything else.

---

## If something goes wrong

| Message | What to do |
|---|---|
| `OPENROUTER_API_KEY not found` | Create `Front C\.env` from `.env.example` (steps above), or run with `--no-ai`. |
| `looks incomplete: it should start with 'sk-or-v1-'` | Part of the key is missing. Copy the whole key again. |
| `No model chosen` | Set `OPENROUTER_MODEL=` in `Front C\.env`, or pass `--model <ID>`. |
| `OpenRouter error 401` / `402` / `404` | Key wrong or expired / out of credits / model ID wrong. |
| `Not inside a Git repository` | Give the path of a folder inside a Git repository. |
| `The repository needs a first commit` | Commit something first: both fronts compare with the last commit. |
| `Git not found` | Install Git from <https://git-scm.com>. |
