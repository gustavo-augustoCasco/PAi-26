"""Parse a unified diff with independent counters for removed and added lines."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .entradas import ErroEntrada, relativo


@dataclass
class Lado:
    arquivo: str | None
    linhas: set[int] = field(default_factory=set)
    trecho: dict[int, bytes] = field(default_factory=dict)

    def conferir(self, dados: bytes):
        fonte = dados.split(b"\n")
        for numero, linha in self.trecho.items():
            if numero < 1 or numero > len(fonte) or fonte[numero - 1].removesuffix(b"\r") != linha:
                raise ErroEntrada(
                    f"Diff mismatch at {self.arquivo}:{numero}. Check both snapshots and the diff."
                )


HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: |$)")


def _nome(raw: bytes, prefixo: str) -> str | None:
    raw = raw.split(b"\t", 1)[0]
    if raw == b"/dev/null":
        return None
    if raw.startswith(b'"') and raw.endswith(b'"'):
        def desescapar(m):
            seq = m[1]
            if len(seq) == 3:
                return bytes([int(seq, 8)])
            return {b"n": b"\n", b"r": b"\r", b"t": b"\t"}.get(seq, seq)
        raw = re.sub(rb"\\([0-3][0-7]{2}|.)", desescapar, raw[1:-1])
    try:
        return relativo(raw.decode("utf-8").removeprefix(prefixo))
    except UnicodeDecodeError as e:
        raise ErroEntrada("A path in the diff is not encoded in UTF-8.") from e


def ler_diff(dados: bytes) -> list[tuple[Lado, Lado]]:
    if not dados.strip():
        return []
    linhas = [s.removesuffix(b"\r") for s in dados.split(b"\n")]
    pares = []
    atual = None
    i = 0
    while i < len(linhas):
        s = linhas[i]
        i += 1
        if s.startswith(b"diff --git "):
            atual = None
        elif s.startswith(b"--- "):
            if i == len(linhas) or not linhas[i].startswith(b"+++ "):
                raise ErroEntrada("The +++ header for the after snapshot is missing.")
            atual = (Lado(_nome(s[4:], "a/")), Lado(_nome(linhas[i][4:], "b/")))
            i += 1
            pares.append(atual)
        elif s.startswith(b"@@"):
            m = HUNK.match(s)
            if not m or atual is None:
                raise ErroEntrada(f"Invalid hunk header at diff line {i}.")
            pos = [int(m[1]), int(m[3])]
            falta = [int(m[2] or 1), int(m[4] or 1)]
            while any(falta):
                if i == len(linhas):
                    raise ErroEntrada("Truncated diff. The last hunk is missing lines.")
                linha = linhas[i]
                i += 1
                if linha.startswith(b"\\ "):  # Missing newline marker.
                    continue
                acao = linha[:1]
                if acao not in (b" ", b"-", b"+"):
                    raise ErroEntrada(f"Invalid content at diff line {i}.")
                for j, simbolo in enumerate((b"-", b"+")):
                    if acao not in (b" ", simbolo):
                        continue
                    lado = atual[j]
                    if not falta[j] or not lado.arquivo or pos[j] < 1:
                        raise ErroEntrada(f"Invalid line count at diff line {i}.")
                    lado.trecho[pos[j]] = linha[1:]
                    if acao == simbolo:
                        lado.linhas.add(pos[j])
                    pos[j] += 1
                    falta[j] -= 1
        elif atual and s.startswith((b"+", b"-", b" ")):
            raise ErroEntrada(f"Extra lines in the diff hunk at line {i}.")
    if not pares and not any(l.startswith(b"diff --git ") for l in linhas):
        raise ErroEntrada("The file does not contain a recognizable unified diff.")
    for par in pares:
        if not any(l.linhas for l in par):
            raise ErroEntrada("The diff contains no changes after the --- and +++ headers.")
    return pares
