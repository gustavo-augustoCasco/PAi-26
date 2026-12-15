"""Testes de regressão independentes do Requests e da rede."""
import ast
import difflib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analisar_impacto import formatar
from impacto import ErroEntrada, analisar
from impacto.assinatura import verificar
from impacto.diferencas import ler_diff

CLI = Path(__file__).resolve().parents[1] / "analisar_impacto.py"


def comando(*args):
    return subprocess.run([sys.executable, str(CLI), *args], encoding="utf-8",
                          capture_output=True, check=False)


def salvar(arquivo, fonte):
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(fonte, encoding="utf-8")


class Caso(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.raiz = Path(d.name)
        self.a, self.b, self.d = self.raiz / "a", self.raiz / "b", self.raiz / "alteracao.diff"
        self.a.mkdir()
        self.b.mkdir()
        self.d.touch()

    def gravar(self, antes, depois, contexto=1):
        texto = []
        for nome in sorted(set(antes) | set(depois)):
            if nome in antes:
                salvar(self.a / nome, antes[nome])
            if nome in depois:
                salvar(self.b / nome, depois[nome])
            texto.extend(difflib.unified_diff(
                antes.get(nome, "").splitlines(True), depois.get(nome, "").splitlines(True),
                "a/" + nome if nome in antes else "/dev/null",
                "b/" + nome if nome in depois else "/dev/null", n=contexto,
            ))
        salvar(self.d, "".join(texto))

    def executar(self, **kwargs):
        return analisar(antes=self.a, depois=self.b, diff=self.d, **kwargs)

    def test_imports_e_escopo(self):
        antes = {
            "src/p/alvo.py": "def f(x): return x\n",
            "src/p/outra.py": "def f(x): return 42\n",
            "src/p/uso.py": (
                "from .alvo import f as z\nimport p.alvo as m\nfrom . import alvo\n"
                "from .outra import f\nclass C:\n"
                "    def g(self): return z(1) + m.f(1) + alvo.f(1) + f(1)\n"
            ),
        }
        depois = {**antes, "src/p/alvo.py": "def f(x, *, y): return x\n"}
        self.gravar(antes, depois)
        r = self.executar()
        chamadas = r["alteracoes"][0]["chamadas"]
        self.assertEqual(len(chamadas), 3)
        self.assertEqual({c["chamador"] for c in chamadas}, {"p.uso.C.g"})
        self.assertEqual({c["linha"] for c in chamadas}, {6})
        self.assertEqual(r["resumo"]["incompativel"], 3)
        self.assertIn("Nenhum chamador", formatar(self.executar(escopo="src/p/alvo.py")))
        self.assertEqual(self.executar(escopo=["src/p/alvo.py", "src/p/uso.py"])["resumo"]["incompativel"], 3)
        self.assertEqual(self.executar(escopo=["src/p/uso.py"])["estado"], "sem_trechos_python")

    def test_sem_importar_e_sem_confundir_nomes(self):
        antes = {"alvo.py": "raise Exception('não executar')\ndef f(x): return x\n",
                 "uso.py": (
                    "from alvo import f\n"
                    "def a(f): return f(1)\n"
                    "def b():\n    f = obter()\n    return f(2)\n"
                    "def c(obj): return obj.f(3)\n"
                    "def d(): return [f(3) for f in lista]\n"
                    "def e(): return f(3)\n"
                 ), "outro.py": "def g(): return f(2)\n"}
        self.gravar(antes, {**antes, "alvo.py": "raise Exception('não executar')\ndef f(x): return x + 1\n"})
        r = self.executar()
        self.assertEqual([x["chamador"] for x in r["alteracoes"][0]["chamadas"]], ["uso.e"])
        self.assertEqual(r["resumo"]["nao_resolvidas"], 6)
        self.assertIn("obj.f", formatar(r, detalhes=True))

    def test_chamador_ja_corrigido(self):
        self.gravar({"m.py": "def f(x): return x\ndef g(): return f(2)\n"},
                    {"m.py": "def f(x, *, y): return x\ndef g(): return f(2, y=4)\n"})
        r = self.executar()
        self.assertEqual([m["funcao"] for m in r["alteracoes"]], ["m.f", "m.g"])
        self.assertEqual(r["resumo"]["compativel"], 1)
        self.assertEqual(r["resumo"]["incompativel"], 0)

    def test_trechos_deslocados_e_definicao_interna(self):
        a = ("def primeiro():\n    x = 1\n    return x\n\ndef fora():\n"
             "    def dentro():\n        x = 1\n        return x\n    return dentro()\n")
        b = a.replace("    x = 1\n    return", "    x = 2\n    x += 2\n    x += 2\n    return")
        b = b.replace("        x = 1\n", "")
        self.gravar({"p.py": a}, {"p.py": b}, contexto=0)
        r = self.executar()
        self.assertEqual([m["funcao"] for m in r["alteracoes"]], ["p.primeiro", "p.fora.dentro"])
        self.assertEqual(r["alteracoes"][1]["chamadas"][0]["chamador"], "p.fora")

    def test_arquivo_criado_e_removido(self):
        self.gravar({"a.py": "def a(): return 1\n"}, {"b.py": "def b(): return 1\n"})
        r = self.executar()
        self.assertIn("removida", " ".join(r["avisos"]))
        self.assertEqual(r["alteracoes"][0]["funcao"], "b.b")
        self.assertIsNone(r["alteracoes"][0]["assinatura_antes"])

    def test_alteracao_de_modulo(self):
        self.gravar({"x.py": "K = 1\ndef f(): return K\n"}, {"x.py": "K = 2\ndef f(): return K\n"})
        r = self.executar()
        self.assertFalse(r["alteracoes"])
        self.assertIn("fora de funções", " ".join(r["avisos"]))

    def test_redefinicao_no_modulo_de_origem(self):
        a = {"origem.py": "def f(): return 1\nf = outro\n", "u.py": "from origem import f\ndef g(): f()\n"}
        self.gravar(a, {**a, "origem.py": a["origem.py"].replace("1", "2")})
        self.assertEqual(self.executar()["resumo"]["ligacoes"], 0)

    def test_arquivo_invalido_e_parcial(self):
        a = {"p.py": "def f(): return 0\n", "ruim.py": "def i( \n"}
        self.gravar(a, {**a, "p.py": "def f(): return 2\n"})
        r = self.executar()
        self.assertIn("ruim.py", str(r["avisos"]))
        self.assertEqual(r["resumo"]["arquivos_indexados"], 1)

    def test_erro_sintaxe_alvo(self):
        self.gravar({"m.py": "def f(): pass\n"}, {"m.py": "def f( : pass\n"})
        with self.assertRaisesRegex(ErroEntrada, "m.py"):
            self.executar()

    def test_vazio_e_divergente(self):
        self.assertEqual(self.executar()["estado"], "diff_vazio")
        self.gravar({"m.py": "def f(): pass\n"}, {"m.py": "def f(): return 2\n"})
        salvar(self.b / "m.py", "def f(): return 3\n")
        with self.assertRaisesRegex(ErroEntrada, "divergente"):
            self.executar()

    def test_entradas_invalidas(self):
        for args in ([], ["--antes", self.a], ["--repo", self.a, "--diff", self.d]):
            self.assertEqual(comando(*args).returncode, 2)
        with self.assertRaises(ErroEntrada):
            self.executar(escopo="../")
        with self.assertRaises(ErroEntrada):
            self.executar(escopo="nao-existe")
        for dados in (b"abc", b"--- a/../../s.py\n+++ b/s.py\n@@ -1 +1 @@\n-x\n+y",
                      b"--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x"):
            with self.assertRaises(ErroEntrada):
                ler_diff(dados)

    def test_sem_git(self):
        with patch("impacto.entradas.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ErroEntrada, "Git não encontrado"):
                analisar(repo=self.a)
            self.assertEqual(self.executar()["estado"], "diff_vazio")

    def test_decorador_e_async(self):
        a = "async def f(x): return x\nasync def g(): return await f(5)\n"
        self.gravar({"a.py": a}, {"a.py": "@decorador\n" + a})
        self.assertEqual(self.executar()["resumo"]["inconclusiva"], 1)


class TesteAssinatura(unittest.TestCase):
    def test_parametros(self):
        exemplos = [
            ("x, *, y", "1", "incompativel"),
            ("x, *, y", "1, 2", "incompativel"),
            ("x, *, y", "1, y=3", "compativel"),
            ("x, *, y=None", "1", "compativel"),
            ("a, /, b=2", "a=3", "incompativel"),
            ("a, /, b=2", "3, b=4", "compativel"),
            ("a, *val, b=1, **op", "3, 4, extra=5", "compativel"),
            ("a, *val, b", "1, 2, 3", "incompativel"),
            ("x", "1, x=3", "incompativel"),
            ("x", "1, outro=4", "incompativel"),
            ("x", "*args", "inconclusiva"),
            ("x", "**kw", "inconclusiva"),
        ]
        for assinatura, args, esperado in exemplos:
            with self.subTest(assinatura=assinatura, args=args):
                f = ast.parse(f"def f({assinatura}): pass").body[0]
                chamada = ast.parse(f"f({args})").body[0].value
                self.assertEqual(verificar(f, chamada)[0], esperado)


@unittest.skipUnless(shutil.which("git"), "Exige o executável Git")
class TesteGit(unittest.TestCase):
    def git(self, *args):
        return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=self.repo,
                              capture_output=True, check=True).stdout

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.repo = Path(d.name).resolve()
        self.git("init", "-q")
        self.f = self.repo / "src/p/alvo.py"
        self.g = self.repo / "src/p/usuário.py"
        salvar(self.f, "def f(v): return v\n")
        salvar(self.g, "from .alvo import f\ndef g(): return f(0)")
        self.git("add", ".")
        self.git("-c", "user.name=Teste", "-c", "user.email=teste@example.org",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Base")

    def test_salvo_preparado_e_nao_rastreado(self):
        salvar(self.repo / "novo.py", "from p.alvo import f\ndef g(): f()\n")
        self.assertEqual(analisar(repo=self.repo)["estado"], "diff_vazio")
        salvar(self.f, "def f(v, *, k): return v\n")
        self.git("add", "src/p/alvo.py")
        r = analisar(repo=self.f.parent)
        self.assertEqual(r["resumo"]["incompativel"], 1)
        self.assertEqual(r["resumo"]["arquivos_indexados"], 2)
        salvar(self.g, "from .alvo import f\ndef g(): return f(0, k=1)")
        estado = self.git("status", "--porcelain")
        versao = self.git("rev-parse", "HEAD")
        ret = comando("--repo", self.g.parent, "--json")
        self.assertEqual(ret.returncode, 0, ret.stderr)
        dados = json.loads(ret.stdout)
        self.assertEqual(dados["resumo"]["compativel"], 1)
        self.assertEqual(dados["resumo"]["incompativel"], 0)
        self.assertEqual(estado, self.git("status", "--porcelain"))
        self.assertEqual(versao, self.git("rev-parse", "HEAD"))

    def test_arquivo_removido(self):
        self.g.unlink()
        r = analisar(repo=self.repo, escopo="src/p/usuário.py")
        self.assertIn("removida", str(r["avisos"]))

    def test_arquivo_com_espaco(self):
        p = self.repo / "caminho com espaço.py"
        salvar(p, "def nova(): pass\n")
        self.git("add", ".")
        self.assertEqual(analisar(repo=self.repo)["alteracoes"][0]["arquivo"], p.name)


if __name__ == "__main__":
    unittest.main()
