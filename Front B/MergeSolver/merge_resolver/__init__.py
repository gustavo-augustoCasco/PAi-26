"""merge_resolver - resolves Python merge conflicts with OpenRouter models (PAi 26 THALES, Frente B).

    data.py       dataset of conflict blocks (the JSONL files of Front B/dataset)
    api_model.py  an OpenRouter model (or any OpenAI-compatible API)
    baselines.py  reference strategies without AI (keep left, keep right...)
    scoring.py    automatic checks, comparison with the reference, metrics
    evaluate.py   run a model on the blocks, classify its answers, report
"""
