# PAi-26

Code for the PAi-26 project, split into three work fronts. Each front has its own README explaining its code.

```
PAi-26/
├── Front A/      Impact analysis: who is affected when a function changes — see Front A/README.md
│   └── ImpactAnalyzer/ L2 prototype: call graph + signature check, optional OpenRouter review
├── Front B/      LLMs that resolve merge conflicts — see Front B/README.md
│   ├── OpenRouter/     first iteration: one prompt to an OpenRouter model
│   ├── MergeSolver/    the backbone (merge_resolver), using OpenRouter models
│   └── dataset/        41 358 merge-conflict blocks (JSONL)
├── Front C/      Integration: one command routes a repository to Front A or B — see Front C/README.md
│   └── Integrator/     pai.py: merge conflicts → Front B, uncommitted changes → Front A
└── .gitignore    keeps .env files (API keys) out of GitHub
```

---

## Getting the code

You need **Git** installed.

```powershell
git clone https://github.com/gustavo-augustoCasco/PAi-26.git
cd PAi-26
```

Then follow the README inside the front you're working on.

---

## Git workflow

**Rule: never work directly on `main`.** Each person works on their own branch, named after them, then merges it into `main` when the work is done and tested. In the commands below, replace `YourName` with your branch name.

### First time only: create your branch

```powershell
git checkout -b YourName
git push -u origin YourName
```

### Start of each work session: get the latest code

```powershell
git checkout main
git pull
git checkout YourName
git merge main              # bring the latest main into your branch
```

### While working: save progress

```powershell
git status                  # see what changed (make sure no .env file is listed)
git add .
git commit -m "Short description of what you did"
git push                    # sends your branch to GitHub
```

Commit often, with messages that say *what* changed ("Add model setting to .env", not "update").

### When the work is ready: merge into main

```powershell
git checkout main
git pull                    # make sure main is up to date
git merge YourName          # bring your branch's work into main
git push                    # publish main
git checkout YourName       # go back to your branch for the next task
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
