"""Command-line integration using a simulated HTTPS transport."""
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from analyze_impact import formatar, main

CASO = Path(__file__).resolve().parents[1] / "casos" / "caso-2-historico"
ARGS = [
    "--before", str(CASO / "antes"), "--after", str(CASO / "depois"),
    "--diff", str(CASO / "alteracao.diff"), "--scope", "requests",
]


def executar(args):
    saida, erro = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
        codigo = main(args)
    return codigo, saida.getvalue(), erro.getvalue()


def dados_api(payload):
    return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


class TesteOpenRouter(unittest.TestCase):
    def setUp(self):
        ambiente = patch.dict(os.environ, {"OPENROUTER_API_KEY": "chave-de-teste"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        transporte = patch("impacto.openrouter.build_opener")
        self.requisitar = transporte.start().return_value.open
        self.addCleanup(transporte.stop)

    def test_relatorio_com_evidencia_no_diff(self):
        def resposta(pedido, timeout):
            self.assertEqual(pedido.full_url, "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(pedido.headers["Authorization"], "Bearer chave-de-teste")
            self.assertGreater(timeout, 0)
            corpo = json.loads(pedido.data)
            self.assertNotIn("chave-de-teste", pedido.data.decode())
            self.assertEqual(corpo["model"], "teste/modelo")
            self.assertFalse(corpo["stream"])
            self.assertNotIn("tools", corpo)
            self.assertEqual(corpo["messages"][0]["role"], "system")
            self.assertIn("Write every explanation and suggested test in English",
                          corpo["messages"][0]["content"])
            contexto = json.loads(corpo["messages"][1]["content"])
            pares = contexto["pairs"]
            self.assertEqual(len(pares), 2)
            prepare_url = pares[0]
            self.assertTrue(prepare_url["caller_signature"].startswith("prepare_url("))
            self.assertIn("C403 |         self.url = url", prepare_url["caller"])
            linha_diff = next(linha for linha in prepare_url["diff"].splitlines()
                              if linha.endswith("+    except InvalidURL:"))
            ref_diff = linha_diff.split(" | ", 1)[0]
            self.assertNotIn("test_requests.py", pedido.data.decode())
            avaliacoes = [
                {"id": "1", "status": "possible_impact", "impact": "Percent-encoding behavior.",
                 "reference": ref_diff, "suggested_test": "Use %ppicture."},
                {"id": 2, "status": "possible_impact", "impact": "Possible effect on redirects.",
                 "reference": "C135", "suggested_test": "Redirect to a URL containing %ppicture."},
            ]
            return dados_api({"model": "teste/modelo", "choices": [
                {"message": {"content": json.dumps({"assessments": avaliacoes})}, "finish_reason": "stop"},
            ]})

        self.requisitar.side_effect = resposta
        codigo, texto, erro = executar([*ARGS, "--ai", "--model", "teste/modelo", "--json"])
        self.assertEqual(codigo, 0, erro)
        self.requisitar.assert_called_once()
        relatorio = json.loads(texto)
        self.assertEqual(relatorio["summary"]["compatible"], 3)
        self.assertEqual(relatorio["ai"]["status"], "assessed")
        self.assertEqual(relatorio["ai"]["resolved_model"], "teste/modelo")
        self.assertEqual(relatorio["ai"]["assessments"][0]["lines"], [402])
        self.assertEqual(relatorio["ai"]["assessments"][1]["lines"], [135, 137])
        evidencia_diff = relatorio["ai"]["assessments"][0]["evidence"]
        self.assertEqual(evidencia_diff, {"source": "diff", "snippet": "+ except InvalidURL:"})
        evidencia_chamador = relatorio["ai"]["assessments"][1]["evidence"]
        self.assertEqual(evidencia_chamador["line"], 135)
        self.assertIn("requote_uri(url)", evidencia_chamador["snippet"])
        relatorio_terminal = formatar(relatorio)
        self.assertIn("BEHAVIOR ANALYSIS · OPENROUTER", relatorio_terminal)
        self.assertIn("POSSIBLE IMPACT — Percent-encoding behavior.", relatorio_terminal)
        self.assertIn("Suggested test: Use %ppicture.", relatorio_terminal)

    def test_sem_sinalizador_nenhuma_requisicao(self):
        codigo, texto, _ = executar([*ARGS, "--json"])
        self.assertEqual(codigo, 0)
        self.assertNotIn("ai", json.loads(texto))
        self.requisitar.assert_not_called()

    def test_lista_modelos_sem_contexto(self):
        self.requisitar.return_value = dados_api({"data": [{"id": "teste/modelo"}]})
        codigo, texto, erro = executar(["--listar-modelos"])
        self.assertEqual((codigo, texto.strip(), erro), (0, "teste/modelo", ""))
        pedido = self.requisitar.call_args.args[0]
        self.assertEqual(pedido.full_url, "https://openrouter.ai/api/v1/models/user")
        self.assertEqual(pedido.get_method(), "GET")
        self.assertIsNone(pedido.data)

    def test_falha_preserva_relatorio_estatico(self):
        self.requisitar.side_effect = HTTPError("https://openrouter.ai", 403, "Forbidden", {},
                                                io.BytesIO(b"corpo nao exibido"))
        codigo, texto, _ = executar([*ARGS, "--ia", "--modelo", "teste/modelo"])
        self.assertEqual(codigo, 1)
        self.assertIn("prepare_url", texto)
        self.assertIn("Signature COMPATIBLE", texto)
        self.assertIn("HTTP 403", texto)
        self.assertNotIn("corpo nao exibido", texto)

    def test_chave_ausente(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            codigo, texto, _ = executar([*ARGS, "--ia", "--modelo", "teste/modelo"])
        self.assertEqual(codigo, 1)
        self.assertIn("OPENROUTER_API_KEY", texto)
        self.requisitar.assert_not_called()

    def test_evidencia_inventada_cai_fora(self):
        avaliacoes = [
            {"id": 1, "status": "possible_impact", "impact": "Uncertain",
             "reference": "C9999"},
            {"id": 2, "status": "inconclusive", "impact": "A test is needed.",
             "reference": None},
        ]
        self.requisitar.return_value = dados_api({"choices": [
            {"message": {"content": json.dumps({"assessments": avaliacoes})}},
        ]})
        with patch.dict(os.environ, {"OPENROUTER_MODEL": "teste/modelo"}):
            codigo, texto, _ = executar([*ARGS, "--ia", "--json"])
        self.assertEqual(codigo, 0)
        ia = json.loads(texto)["ai"]
        self.assertEqual(ia["status"], "partial")
        self.assertEqual([a["status"] for a in ia["assessments"]], ["inconclusive"])
        self.assertIn("missing reference or reference outside the supplied snippets", ia["warnings"][0])

    def test_json_valido_sem_avaliacoes_aceitaveis(self):
        avaliacoes = [
            {"id": 1, "status": "possible_impact", "impact": "Affects the URL",
             "reference": "D1"},
            {"id": 2, "status": "estado-invalido", "impact": "Affects redirection"},
        ]
        self.requisitar.return_value = dados_api({"choices": [
            {"message": {"content": json.dumps({"assessments": avaliacoes})}},
        ]})
        codigo, texto, _ = executar([*ARGS, "--ia", "--modelo", "teste/modelo", "--json"])
        self.assertEqual(codigo, 1)
        relatorio = json.loads(texto)
        self.assertEqual(relatorio["summary"]["compatible"], 3)
        self.assertEqual(relatorio["ai"]["status"], "error")
        avisos = " ".join(relatorio["ai"]["warnings"])
        self.assertIn("missing reference or reference outside the supplied snippets", avisos)
        self.assertIn("invalid status or explanation", avisos)


if __name__ == "__main__":
    unittest.main()
