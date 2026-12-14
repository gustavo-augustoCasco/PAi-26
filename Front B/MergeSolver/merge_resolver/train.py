"""Training with periodic validation.

Two modes on the same data, model interface and validation:

    grpo  the model writes G answers per conflict, each gets a reward, and the
          answers better than the group average are made more likely
          (the project's target, section 9 of the specification)
    sft   the model is taught to copy the developer's resolution
          (the control experiment)

Quick run with the fictitious model:

    python -m merge_resolver.train --mode grpo --model dummy \
           --data "dataset_B.part*.jsonl.gz" --out-dir runs/debug \
           --limit 32 --max-steps 4 --group-size 4 --max-new-tokens 64 \
           --eval-every 2 --eval-examples 8

Real run: same command with --model hf:<name> and the default settings.
"""
from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

from .data import ConflictDataset, keep_list
from .evaluate import evaluate
from .model import ResolverModel, build_model
from .scoring import RewardConfig, classify, reward


@dataclass
class TrainConfig:
    mode: str = "grpo"              # "grpo" or "sft"
    model: str = "dummy"            # "dummy" or "hf:<model name>"
    data: str = "dataset_B.part*.jsonl.gz"
    out_dir: str = "runs/debug"
    seed: int = 0
    limit: int = 0                  # use only the first N training blocks (0 = all)
    # optimisation
    epochs: int = 1
    max_steps: int = 0              # stop after N steps (0 = no limit)
    batch_size: int = 2             # conflicts per optimisation step
    micro_batch: int = 4            # sequences per forward pass (memory knob)
    lr: float = 5e-5
    warmup_steps: int = 30
    grad_clip: float = 1.0
    max_prompt_tokens: int = 0      # skip longer prompts (0 = trust the dataset; 512 in the spec)
    max_new_tokens: int = 2048      # answer length, reasoning included
    # GRPO
    group_size: int = 16            # G answers per conflict
    temperature: float = 0.9
    clip_eps: float = 0.2
    inner_steps: int = 1            # gradient steps on each group of answers
    mu: float = 0.0                 # penalty for a wrong resolution (reward = -mu): caution knob
    syntax_penalty: float = 0.0
    # validation
    eval_every: int = 50            # steps between two validations
    eval_examples: int = 100        # validation blocks used each time
    lam: float = 2.0                # cost of a wrong resolution in the net score


def chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def response_logprobs(model: ResolverModel, prompts: list[list[int]], responses: list[list[int]]):
    """Log-probability of each answer token given everything before it.

    Returns (logp, row): logp[k] is the log-probability of the k-th answer
    token of the batch and row[k] the index of the sequence it belongs to.
    Only answer tokens are scored; the prompt is masked.
    """
    device = model.device
    width = max(len(p) + len(r) for p, r in zip(prompts, responses))
    input_ids = torch.full((len(prompts), width), model.pad_id, dtype=torch.long, device=device)
    attention = torch.zeros((len(prompts), width), dtype=torch.long, device=device)
    is_answer = torch.zeros((len(prompts), width), dtype=torch.bool, device=device)
    for i, (p, r) in enumerate(zip(prompts, responses)):
        n = len(p) + len(r)
        input_ids[i, :n] = torch.tensor(p + r, dtype=torch.long, device=device)
        attention[i, :n] = 1
        is_answer[i, len(p):n] = True

    logits = model(input_ids, attention)        # [batch, time, vocab]
    mask = is_answer[:, 1:]                     # token t is predicted at position t - 1
    picked = logits[:, :-1][mask].float()       # [answer tokens, vocab]
    targets = input_ids[:, 1:][mask]
    logp = F.log_softmax(picked, dim=-1).gather(1, targets.unsqueeze(1)).squeeze(1)
    row = mask.nonzero()[:, 0]
    return logp, row


def finish_step(model: ResolverModel, optimizer, scheduler, cfg: TrainConfig) -> None:
    if cfg.grad_clip:
        torch.nn.utils.clip_grad_norm_(model.trainable_parameters(), cfg.grad_clip)
    optimizer.step()
    scheduler.step()


def sft_step(model: ResolverModel, optimizer, scheduler, batch, cfg: TrainConfig) -> dict:
    """One supervised step: cross-entropy on the tokens of the reference answer."""
    model.train()
    items = []
    for ex in batch:
        prompt = model.encode_prompt(ex.prompt)
        if ex.reference is None or (cfg.max_prompt_tokens and len(prompt) > cfg.max_prompt_tokens):
            continue
        answer = model.encode_response(f"```python\n{ex.reference}\n```")[:cfg.max_new_tokens]
        items.append((prompt, answer))
    if not items:
        return {"skipped": len(batch)}

    total_tokens = sum(len(a) for _, a in items)
    optimizer.zero_grad(set_to_none=True)
    loss_value = 0.0
    for chunk in chunks(items, cfg.micro_batch):
        logp, _ = response_logprobs(model, [p for p, _ in chunk], [a for _, a in chunk])
        loss = -logp.sum() / total_tokens
        loss.backward()                          # gradients add up over the chunks
        loss_value += loss.item()
    finish_step(model, optimizer, scheduler, cfg)
    return {"loss": loss_value, "sequences": len(items)}


def grpo_step(model: ResolverModel, optimizer, scheduler, batch, cfg: TrainConfig) -> dict:
    """One GRPO step.

    For each conflict: G answers, reward R_i for each, advantage
        A_i = (R_i - mean(R)) / std(R)
    then the clipped objective, summed over answer tokens t and divided by the
    number of answer tokens in the step:
        ratio_t = exp(logp_new_t - logp_old_t)
        loss    = - sum_t min(ratio_t * A_i, clip(ratio_t, 1 - eps, 1 + eps) * A_i) / tokens
    No critic network, no KL term (beta = 0).
    """
    reward_cfg = RewardConfig(wrong=-cfg.mu, syntax_penalty=cfg.syntax_penalty)
    batch = [ex for ex in batch if ex.reference is not None]
    stats = {"groups": 0, "groups_without_signal": 0, "sequences": 0}

    prompts = [model.encode_prompt(ex.prompt) for ex in batch]
    if cfg.max_prompt_tokens:
        keep = [i for i, p in enumerate(prompts) if len(p) <= cfg.max_prompt_tokens]
        batch, prompts = [batch[i] for i in keep], [prompts[i] for i in keep]

    # 1. sample G answers per conflict with the current model (no gradient)
    groups = model.generate([ex.prompt for ex in batch], num_samples=cfg.group_size,
                            max_new_tokens=cfg.max_new_tokens, temperature=cfg.temperature)

    # 2. reward each answer, turn rewards into advantages inside each group
    items, all_rewards, categories = [], [], []
    for ex, prompt, answers in zip(batch, prompts, groups):
        outcomes = [classify(a.text, ex) for a in answers]
        rewards = torch.tensor([reward(o, reward_cfg) for o in outcomes], dtype=torch.float32)
        all_rewards += rewards.tolist()
        categories += [o.category for o in outcomes]
        stats["groups"] += 1
        std = ((rewards - rewards.mean()) ** 2).mean().sqrt()
        if std < 1e-6:                           # all answers equally good: nothing to learn
            stats["groups_without_signal"] += 1
            continue
        advantages = (rewards - rewards.mean()) / std
        items += [(prompt, a.token_ids, adv.item())
                  for a, adv in zip(answers, advantages) if a.token_ids]

    if all_rewards:
        stats["reward_mean"] = sum(all_rewards) / len(all_rewards)
        stats["categories"] = {c: categories.count(c) for c in sorted(set(categories))}
    if not items:
        return stats
    stats["sequences"] = len(items)
    total_tokens = sum(len(a) for _, a, _ in items)
    batches = list(chunks(items, cfg.micro_batch))

    # 3. log-probabilities under the model that produced the answers
    model.train()
    with torch.no_grad():
        old = [response_logprobs(model, [p for p, _, _ in c], [a for _, a, _ in c])[0] for c in batches]

    # 4. make the better-than-average answers more likely
    loss_value = 0.0
    for _ in range(cfg.inner_steps):
        optimizer.zero_grad(set_to_none=True)
        loss_value = 0.0
        for chunk, logp_old in zip(batches, old):
            logp, row = response_logprobs(model, [p for p, _, _ in chunk], [a for _, a, _ in chunk])
            adv = torch.tensor([a for _, _, a in chunk], dtype=logp.dtype, device=logp.device)[row]
            ratio = torch.exp(logp - logp_old)
            clipped = ratio.clamp(1 - cfg.clip_eps, 1 + cfg.clip_eps)
            loss = -torch.minimum(ratio * adv, clipped * adv).sum() / total_tokens
            loss.backward()                      # gradients add up over the chunks
            loss_value += loss.item()
        finish_step(model, optimizer, scheduler, cfg)
    stats["loss"] = loss_value
    return stats


def train(cfg: TrainConfig) -> dict:
    if cfg.mode not in ("grpo", "sft"):
        raise ValueError("mode must be 'grpo' or 'sft'")
    random.seed(cfg.seed)
    torch.manual_seed(cfg.seed)
    out = Path(cfg.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "config.json").write_text(json.dumps(asdict(cfg), indent=2))

    # data: partitions were made per repository, so no project is in both
    train_set = ConflictDataset(cfg.data, partition="train", limit=cfg.limit or None)
    val_examples = ConflictDataset(cfg.data, partition="validation").sample(cfg.eval_examples, cfg.seed)
    loader = DataLoader(train_set, batch_size=cfg.batch_size, shuffle=True, collate_fn=keep_list)

    model = build_model(cfg.model)
    optimizer = torch.optim.AdamW(model.trainable_parameters(), lr=cfg.lr)
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda step: min(1.0, (step + 1) / max(1, cfg.warmup_steps)))
    step_fn = grpo_step if cfg.mode == "grpo" else sft_step

    best = {"net_score": float("-inf"), "step": None}

    def validate(step: int, log) -> None:
        if not val_examples:
            return
        report, _ = evaluate(model, val_examples, batch_size=cfg.micro_batch,
                             max_new_tokens=cfg.max_new_tokens, lam=cfg.lam)
        overall = report["overall"]
        log.write(json.dumps({"step": step, "validation": report}) + "\n")
        log.flush()
        print(f"[validation] step {step}: correct {overall['correct']:.1%}, "
              f"abstained {overall['abstained']:.1%}, net score {overall['net_score']:.3f}")
        if overall["net_score"] > best["net_score"]:      # checkpoint chosen on validation only
            best.update(net_score=overall["net_score"], step=step)
            model.save(out / "best.pt")

    step = 0
    with open(out / "log.jsonl", "a", encoding="utf-8") as log:
        for epoch in range(cfg.epochs):
            for batch in loader:
                stats = step_fn(model, optimizer, scheduler, batch, cfg)
                step += 1
                log.write(json.dumps({"step": step, "epoch": epoch, **stats}) + "\n")
                log.flush()
                if step % 10 == 0 or step == 1:
                    print(f"[train] step {step}: {stats}")
                if cfg.eval_every and step % cfg.eval_every == 0:
                    validate(step, log)
                if cfg.max_steps and step >= cfg.max_steps:
                    break
            if cfg.max_steps and step >= cfg.max_steps:
                break
        validate(step, log)
    model.save(out / "last.pt")
    print(f"best validation net score {best['net_score']:.3f} at step {best['step']} -> {out / 'best.pt'}")
    return best


def main():
    ap = argparse.ArgumentParser(description="Train the conflict-resolution model (GRPO or SFT).")
    for f in fields(TrainConfig):
        ap.add_argument("--" + f.name.replace("_", "-"), type=type(f.default), default=f.default)
    train(TrainConfig(**vars(ap.parse_args())))


if __name__ == "__main__":
    main()
