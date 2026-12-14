"""merge_resolver - backbone of the merge-conflict resolution model (PAi 26 THALES, Frente B).

    data.py      dataset of conflict blocks (JSONL produced by extract_conflicts.py)
    scoring.py   automatic checks, comparison with the reference, reward, metrics
    model.py     the interface every model implements, a fictitious model, an HF adapter
    train.py     training (GRPO or SFT) with periodic validation
    evaluate.py  validation / test: generate, classify, report

Only model.py and train.py need PyTorch.
"""
