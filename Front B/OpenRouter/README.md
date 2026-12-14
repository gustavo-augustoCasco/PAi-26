# OpenRouter: first iteration

`hy_openrouter.py` sends one prompt to a model through [OpenRouter](https://openrouter.ai) and prints the reply.
It's the simplest check that your key and model work.

| File | What it is |
|---|---|
| `hy_openrouter.py` | The script |
| `requirements.txt` | Python packages it needs |

The key and model come from `Front B\.env`. If you don't have it yet, set it up first: see [Front B/README.md](../README.md).

## Running

From this folder (`cd "Front B\OpenRouter"`):

```powershell
python -m pip install -r requirements.txt
python hy_openrouter.py
```

The prompt is the `"input"` line inside `hy_openrouter.py`. Change it and run again.
To change the model, edit `OPENROUTER_MODEL=` in `Front B\.env`.

If it stops with an error, the table in [Front B/README.md](../README.md#if-something-goes-wrong) says what to do.
