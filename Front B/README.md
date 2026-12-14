# Front B: OpenRouter script

`hy_openrouter.py` sends a prompt to a model through [OpenRouter](https://openrouter.ai) and prints the reply.

| File | What it is |
|---|---|
| `hy_openrouter.py` | The script |
| `requirements.txt` | Python packages it needs |
| `.env.example` | Template for your key and model (copy it to `.env`) |
| `.env` | Your own key and model. **Never committed**: each person creates their own |

All commands below are run from inside this folder (`cd "Front B"`).

---

## 1. Setup (once per computer)

You need **Python 3**. Install the packages:

```powershell
python -m pip install -r requirements.txt
```

### Add your OpenRouter key

1. Get a key at <https://openrouter.ai/keys>. Use the copy button so you get the whole key; it starts with `sk-or-v1-`.
2. Copy the template and open it:

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

3. Paste the key after `OPENROUTER_API_KEY=` (no quotes, no spaces) and save.

> **Never commit `.env` or paste your key anywhere else** (chat, email, code). The repo's `.gitignore` already keeps `.env` out of Git.
> Everyone uses their own key. If a key leaks, delete it on openrouter.ai/keys and make a new one.

---

## 2. Running the script

```powershell
python hy_openrouter.py
```

The prompt is the `"input"` line inside `hy_openrouter.py`. Change it and run again.

### Changing the model

Edit `OPENROUTER_MODEL=` in `.env`. Copy the model ID from <https://openrouter.ai/models> (it looks like `provider/model-name`). Prices differ a lot between models, so check them first.

---

## 3. If something goes wrong

The script stops with a message saying what to fix:

| Message | What to do |
|---|---|
| `OPENROUTER_API_KEY not found` | Create `.env` from `.env.example` (step 1 above). |
| `looks incomplete: it should start with 'sk-or-v1-'` | Part of the key is missing. Copy the whole key again. |
| `OpenRouter error 401` | Key is wrong, expired or deleted. Make a new one. |
| `OpenRouter error 402` | The key is out of credits or hit its limit. |
| `OpenRouter error 400` / `404` mentioning the model | The model ID is wrong. Copy it again from openrouter.ai/models. |
| `No module named ...` | Run the `pip install -r` command from step 1. |
