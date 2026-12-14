"""The model interface, a fictitious model, and an adapter for a real one.

Training and evaluation only ever talk to `ResolverModel`. Anything that
implements its five methods can be dropped in:

    encode_prompt(prompt)   -> token ids the model reads (chat template included)
    encode_response(text)   -> token ids of an answer, ending with eos_id
    decode(ids)             -> text
    forward(input_ids, attention_mask) -> logits [batch, time, vocab] (causal LM)
    generate(prompts, ...)  -> answers (a default sampling loop is provided)

    model = build_model("dummy")                  # fictitious, runs anywhere
    model = build_model("hf:Qwen/Qwen3.6-27B")    # real model + LoRA adapters
"""
from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import nn


@dataclass
class Generation:
    text: str               # the answer, as text
    token_ids: list[int]    # the same answer as tokens, eos included when it was produced


class ResolverModel(nn.Module):
    """What the rest of the code expects from a model."""

    pad_id: int
    eos_id: int

    # ---- to implement --------------------------------------------------------
    def encode_prompt(self, prompt: str) -> list[int]:
        raise NotImplementedError

    def encode_response(self, text: str) -> list[int]:
        raise NotImplementedError

    def decode(self, ids: list[int]) -> str:
        raise NotImplementedError

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor | None = None) -> torch.Tensor:
        """Next-token logits: position t predicts token t + 1."""
        raise NotImplementedError

    # ---- provided --------------------------------------------------------------
    @property
    def device(self) -> torch.device:
        return next(self.parameters()).device

    def trainable_parameters(self) -> list[nn.Parameter]:
        """What the optimizer updates (only the LoRA adapters for a real model)."""
        return [p for p in self.parameters() if p.requires_grad]

    def save(self, path) -> None:
        """Save the trainable weights only."""
        state = {n: p.detach().cpu() for n, p in self.named_parameters() if p.requires_grad}
        torch.save(state, str(path))

    def load(self, path) -> None:
        self.load_state_dict(torch.load(str(path), map_location="cpu"), strict=False)

    @torch.no_grad()
    def generate(self, prompts: list[str], num_samples: int = 1, max_new_tokens: int = 2048,
                 temperature: float = 0.0) -> list[list[Generation]]:
        """`num_samples` answers per prompt. temperature 0 = greedy.

        Generic loop built on forward(); simple, not fast. A real model should
        override it with its own cached generation.
        """
        was_training = self.training
        self.eval()
        results = []
        for prompt in prompts:
            prompt_ids = self.encode_prompt(prompt)
            ids = torch.tensor([prompt_ids] * num_samples, dtype=torch.long, device=self.device)
            done = torch.zeros(num_samples, dtype=torch.bool, device=self.device)
            new_tokens = []
            for _ in range(max_new_tokens):
                logits = self(ids)[:, -1].float()
                if temperature > 0:
                    nxt = torch.multinomial(torch.softmax(logits / temperature, dim=-1), 1).squeeze(1)
                else:
                    nxt = logits.argmax(dim=-1)
                nxt = torch.where(done, torch.full_like(nxt, self.pad_id), nxt)
                new_tokens.append(nxt)
                done = done | (nxt == self.eos_id)
                ids = torch.cat([ids, nxt.unsqueeze(1)], dim=1)
                if bool(done.all()):
                    break
            rows = torch.stack(new_tokens, dim=1).tolist() if new_tokens else [[]] * num_samples
            answers = []
            for row in rows:
                if self.eos_id in row:
                    row = row[:row.index(self.eos_id) + 1]
                answers.append(Generation(text=self.decode(row), token_ids=row))
            results.append(answers)
        self.train(was_training)
        return results


class DummyResolver(ResolverModel):
    """Fictitious model: a tiny byte-level language model.

    It learns nothing useful; it exists so that the whole pipeline (training,
    validation, test) runs on a laptop CPU before a real model is plugged in.
    """

    BOS, EOS, PAD = 256, 257, 258   # ids 0..255 are raw bytes

    def __init__(self, hidden: int = 128):
        super().__init__()
        self.pad_id, self.eos_id = self.PAD, self.EOS
        self.embed = nn.Embedding(259, hidden)
        self.rnn = nn.GRU(hidden, hidden, batch_first=True)
        self.head = nn.Linear(hidden, 259)

    def encode_prompt(self, prompt: str) -> list[int]:
        return [self.BOS] + list(prompt.encode("utf-8"))

    def encode_response(self, text: str) -> list[int]:
        return list(text.encode("utf-8")) + [self.EOS]

    def decode(self, ids: list[int]) -> str:
        return bytes(i for i in ids if i < 256).decode("utf-8", "replace")

    def forward(self, input_ids, attention_mask=None):
        # Padding sits on the right and a GRU only looks left, so the mask is not needed.
        hidden, _ = self.rnn(self.embed(input_ids))
        return self.head(hidden)


class HFResolver(ResolverModel):
    """A Hugging Face causal language model with LoRA adapters.

    NOT RUN YET: written against the usual transformers / peft interfaces as
    the place where the real model goes. Check the chat template, the
    reasoning switch and the end-of-turn token of the model actually chosen.
    """

    def __init__(self, name: str, lora_rank: int = 128, lora_alpha: int = 128,
                 load_in_4bit: bool = True):
        super().__init__()
        from peft import LoraConfig, get_peft_model
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.tokenizer = AutoTokenizer.from_pretrained(name)
        quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16) \
            if load_in_4bit else None
        base = AutoModelForCausalLM.from_pretrained(name, quantization_config=quant, device_map="auto")
        lora = LoraConfig(r=lora_rank, lora_alpha=lora_alpha, target_modules="all-linear",
                          task_type="CAUSAL_LM")
        self.lm = get_peft_model(base, lora)   # base weights frozen, adapters trainable
        self.eos_id = self.tokenizer.eos_token_id
        self.pad_id = self.tokenizer.pad_token_id if self.tokenizer.pad_token_id is not None else self.eos_id

    @property
    def device(self):
        return self.lm.device

    def encode_prompt(self, prompt):
        text = self.tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
        return self.tokenizer(text, add_special_tokens=False)["input_ids"]

    def encode_response(self, text):
        return self.tokenizer(text, add_special_tokens=False)["input_ids"] + [self.eos_id]

    def decode(self, ids):
        return self.tokenizer.decode(ids, skip_special_tokens=True)

    def forward(self, input_ids, attention_mask=None):
        return self.lm(input_ids=input_ids, attention_mask=attention_mask).logits

    @torch.no_grad()
    def generate(self, prompts, num_samples=1, max_new_tokens=2048, temperature=0.0):
        was_training = self.training
        self.eval()
        results = []
        for prompt in prompts:
            ids = torch.tensor([self.encode_prompt(prompt)], dtype=torch.long, device=self.device)
            sample = temperature > 0
            options = dict(do_sample=True, temperature=temperature, num_return_sequences=num_samples) \
                if sample else dict(do_sample=False)
            out = self.lm.generate(
                input_ids=ids, attention_mask=torch.ones_like(ids), max_new_tokens=max_new_tokens,
                pad_token_id=self.pad_id, eos_token_id=self.eos_id, **options)
            rows = out[:, ids.shape[1]:].tolist()
            answers = []
            for row in rows:
                if self.eos_id in row:
                    row = row[:row.index(self.eos_id) + 1]
                else:
                    row = [t for t in row if t != self.pad_id]
                answers.append(Generation(text=self.decode(row), token_ids=row))
            if not sample:   # greedy gives one answer; repeat it if several were asked
                answers = answers * num_samples
            results.append(answers)
        self.train(was_training)
        return results


def build_model(spec: str, device: str = "auto") -> ResolverModel:
    """"dummy" -> the fictitious model; "hf:<name>" -> a real model with LoRA."""
    if spec == "dummy":
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        return DummyResolver().to(device)
    if spec.startswith("hf:"):
        return HFResolver(spec[3:])   # placed on the GPUs by device_map="auto"
    raise ValueError(f"unknown model {spec!r}: use 'dummy' or 'hf:<model name>'")
