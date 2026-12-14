# PAi-26

Code for the PAi-26 project, split into three work fronts.

```
PAi-26/
├── Front A/            (reserved, empty for now)
├── Front B/            OpenRouter script
│   ├── hy_openrouter.py    sends a prompt to a model and prints the reply
│   ├── requirements.txt    Python packages needed
│   └── .env.example        template for your key and model (copy to .env)
├── Front C/            (reserved, empty for now)
└── .gitignore          keeps .env (your key) out of GitHub
```

---

## 1. Setup (once per computer)

You need **Python 3** and **Git** installed.

```powershell
git clone https://github.com/gustavo-augustoCasco/PAi-26.git
cd PAi-26
python -m pip install -r "Front B\requirements.txt"
```

### Add your OpenRouter key

1. Get a key at <https://openrouter.ai/keys>. Use the copy button so you get the whole key; it starts with `sk-or-v1-`.
2. Copy the template and open it:

   ```powershell
   Copy-Item "Front B\.env.example" "Front B\.env"
   notepad "Front B\.env"
   ```

3. Paste the key after `OPENROUTER_API_KEY=` (no quotes, no spaces) and save.

> **Never commit `.env` or paste your key anywhere else** (chat, email, code). `.gitignore` already keeps `.env` out of Git.
> Everyone uses their own key; if a key leaks, delete it on openrouter.ai/keys and make a new one.

---

## 2. Running the script

```powershell
python "Front B\hy_openrouter.py"
```

The prompt is the `"input"` line inside `hy_openrouter.py`. Change it and run again.

### Changing the model

Edit `OPENROUTER_MODEL=` in `Front B\.env`. Copy the model ID from <https://openrouter.ai/models> (it looks like `provider/model-name`). Prices differ a lot between models, so check them first.

### If something goes wrong

The script stops with a message saying what to fix:

| Message | What to do |
|---|---|
| `OPENROUTER_API_KEY not found` | Create `Front B\.env` from `.env.example` (step 1 above). |
| `looks incomplete: it should start with 'sk-or-v1-'` | Part of the key is missing. Copy the whole key again. |
| `OpenRouter error 401` | Key is wrong, expired or deleted. Make a new one. |
| `OpenRouter error 402` | The key is out of credits or hit its limit. |
| `OpenRouter error 400` / `404` mentioning the model | The model ID is wrong. Copy it again from openrouter.ai/models. |
| `No module named ...` | Run the `pip install -r` command from step 1. |

---

## 3. Git workflow

**Rule: never work directly on `main`.** Each person works on their own branch (for example `Casco`), then merges it into `main` when the work is done and tested.

### Start of each work session: get the latest code

```powershell
git checkout main
git pull
git checkout Casco          # your own branch
git merge main              # bring the latest main into your branch
```

First time only? Create your branch instead of checking it out:

```powershell
git checkout -b YourName
git push -u origin YourName
```

### While working: save progress

```powershell
git status                  # see what changed (make sure .env is NOT listed)
git add .
git commit -m "Short description of what you did"
git push                    # sends your branch to GitHub
```

Commit often, with messages that say *what* changed ("Add model setting to .env", not "update").

### When the work is ready: merge into main

```powershell
git checkout main
git pull                    # make sure main is up to date
git merge Casco             # bring your branch's work into main
git push                    # publish main
git checkout Casco          # go back to your branch for the next task
```

If Git reports a **merge conflict**, open the files it lists, keep the right version between the `<<<<<<<` / `>>>>>>>` markers, delete the markers, then `git add .` and `git commit`.

Alternative: instead of merging locally, open a **Pull Request** on GitHub (your branch → `main`). This lets others review before merging.

### Handy commands

| Command | What it does |
|---|---|
| `git status` | What changed, and which branch you're on |
| `git branch` | List branches (`*` marks the current one) |
| `git log --oneline -10` | Last 10 commits |
| `git diff` | Exact changes not yet committed |
| `git restore <file>` | Throw away uncommitted changes to a file |
