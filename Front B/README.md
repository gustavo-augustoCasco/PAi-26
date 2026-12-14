# Front B: LLMs that resolve Git merge conflicts

| Folder | What it is |
|---|---|
| [`OpenRouter/`](OpenRouter/README.md) | First iteration: a small script that sends one prompt to a model through [OpenRouter](https://openrouter.ai) and prints the reply |
| [`MergeSolver/`](MergeSolver/README.md) | The backbone (`merge_resolver`): asks OpenRouter models to resolve Python merge conflicts and scores their answers |
| [`dataset/`](dataset/README.md) | 31 791 merge-conflict blocks from 295 public repositories, with the developers' resolutions |
| `.env.example` | Template for the settings both folders share (key and model) |
| `.env` | Your own key and model. **Never committed**: each person creates their own |

You need **Python 3**. Each folder has its own `requirements.txt` and README.

---

## Settings: OpenRouter key and model (once per computer)

Both folders read the same file, `Front B\.env`.

1. Get a key at <https://openrouter.ai/keys>. Use the copy button so you get the whole key; it starts with `sk-or-v1-`.
2. From the repository root, copy the template and open it:

   ```powershell
   Copy-Item "Front B\.env.example" "Front B\.env"
   notepad "Front B\.env"
   ```

3. Paste the key after `OPENROUTER_API_KEY=` (no quotes, no spaces) and save.
4. `OPENROUTER_MODEL=` picks the model. Copy any ID from <https://openrouter.ai/models> (it looks like `provider/model-name`). Prices differ a lot between models, so check them first.

> **Never commit `.env` or paste your key anywhere else** (chat, email, code). The repo's `.gitignore` already keeps `.env` out of Git.
> Everyone uses their own key. If a key leaks, delete it on openrouter.ai/keys and make a new one.

---

## If something goes wrong

Both tools stop with a message saying what to fix:

| Message | What to do |
|---|---|
| `OPENROUTER_API_KEY not found` | Create `Front B\.env` from `.env.example` (steps above). |
| `looks incomplete: it should start with 'sk-or-v1-'` | Part of the key is missing. Copy the whole key again. |
| `OpenRouter error 401` (`API key expired`, `invalid`...) | Key is wrong, expired or deleted. Make a new one. |
| `OpenRouter error 402` | The key is out of credits or hit its limit. |
| `OpenRouter error 400` / `404` mentioning the model | The model ID is wrong. Copy it again from openrouter.ai/models. |
| `No model chosen` | Set `OPENROUTER_MODEL=` in `Front B\.env`. |
| `No module named ...` | Run the `pip install -r requirements.txt` of the folder you're in. |
