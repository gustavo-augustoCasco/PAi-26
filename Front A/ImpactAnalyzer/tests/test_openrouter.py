"""Integração pela CLI com o transporte HTTPS simulado."""
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from analisar_impacto import main

CASO = Path(__file__).resolve().parents[1] / "cases" / "caso-2-historico"
ARGS = [
    "--antes", str(CASO / "antes"), "--depois", str(CASO / "depois"),
    "--diff", str(CASO / "alteracao.diff"), "--escopo", "requests",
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
        # Os testes não leem o Front A/.env de quem os executa.
        sem_env = patch("analisar_impacto.ENV_FILE", CASO / "nao-existe.env")
        sem_env.start()
        self.addCleanup(sem_env.stop)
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
            contexto = json.loads(corpo["messages"][1]["content"])
            pares = contexto["pares"]
            self.assertEqual(len(pares), 2)
            prepare_url = pares[0]
            self.assertTrue(prepare_url["chamador_assinatura"].startswith("prepare_url("))
            self.assertIn("C403 |         self.url = url", prepare_url["chamador"])
            linha_diff = next(linha for linha in prepare_url["diff"].splitlines()
                              if linha.endswith("+    except InvalidURL:"))
            ref_diff = linha_diff.split(" | ", 1)[0]
            self.assertNotIn("test_requests.py", pedido.data.decode())
            avaliacoes = [
                {"id": "1", "estado": "impacto_possivel", "impacto": "Tratamento de porcentagem.",
                 "referencia": ref_diff, "teste_sugerido": "Usar %ppicture."},
                {"id": 2, "estado": "impacto_possivel", "impacto": "Efeito no redirecionamento.",
                 "referencia": "C135", "teste_sugerido": "Redirecionar uma URL com %ppicture."},
            ]
            return dados_api({"model": "teste/modelo", "choices": [
                {"message": {"content": json.dumps({"avaliacoes": avaliacoes})}, "finish_reason": "stop"},
            ]})

        self.requisitar.side_effect = resposta
        codigo, texto, erro = executar([*ARGS, "--ia", "--modelo", "teste/modelo", "--json"])
        self.assertEqual(codigo, 0, erro)
        self.requisitar.assert_called_once()
        relatorio = json.loads(texto)
        self.assertEqual(relatorio["resumo"]["compativel"], 3)
        self.assertEqual(relatorio["ia"]["estado"], "avaliado")
        self.assertEqual(relatorio["ia"]["modelo_usado"], "teste/modelo")
        self.assertEqual(relatorio["ia"]["avaliacoes"][0]["linhas"], [402])
        self.assertEqual(relatorio["ia"]["avaliacoes"][1]["linhas"], [135, 137])
        evidencia_diff = relatorio["ia"]["avaliacoes"][0]["evidencia"]
        self.assertEqual(evidencia_diff, {"fonte": "diff", "trecho": "+ except InvalidURL:"})
        evidencia_chamador = relatorio["ia"]["avaliacoes"][1]["evidencia"]
        self.assertEqual(evidencia_chamador["linha"], 135)
        self.assertIn("requote_uri(url)", evidencia_chamador["trecho"])

    def test_sem_sinalizador_nenhuma_requisicao(self):
        codigo, texto, _ = executar([*ARGS, "--json"])
        self.assertEqual(codigo, 0)
        self.assertNotIn("ia", json.loads(texto))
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
        self.assertIn("Assinatura COMPATÍVEL", texto)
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
            {"id": 1, "estado": "impacto_possivel", "impacto": "Impreciso",
             "referencia": "C9999"},
            {"id": 2, "estado": "inconclusivo", "impacto": "Falta executar um teste.",
             "referencia": None},
        ]
        self.requisitar.return_value = dados_api({"choices": [
            {"message": {"content": json.dumps({"avaliacoes": avaliacoes})}},
        ]})
        with patch.dict(os.environ, {"OPENROUTER_MODEL": "teste/modelo"}):
            codigo, texto, _ = executar([*ARGS, "--ia", "--json"])
        self.assertEqual(codigo, 0)
        ia = json.loads(texto)["ia"]
        self.assertEqual(ia["estado"], "parcial")
        self.assertEqual([a["estado"] for a in ia["avaliacoes"]], ["inconclusivo"])
        self.assertIn("referência ausente ou fora dos trechos enviados", ia["avisos"][0])

    def test_json_valido_sem_avaliacoes_aceitaveis(self):
        avaliacoes = [
            {"id": 1, "estado": "impacto_possivel", "impacto": "Afeta a URL",
             "referencia": "D1"},
            {"id": 2, "estado": "estado-invalido", "impacto": "Afeta o redirecionamento"},
        ]
        self.requisitar.return_value = dados_api({"choices": [
            {"message": {"content": json.dumps({"avaliacoes": avaliacoes})}},
        ]})
        codigo, texto, _ = executar([*ARGS, "--ia", "--modelo", "teste/modelo", "--json"])
        self.assertEqual(codigo, 1)
        relatorio = json.loads(texto)
        self.assertEqual(relatorio["resumo"]["compativel"], 3)
        self.assertEqual(relatorio["ia"]["estado"], "erro")
        avisos = " ".join(relatorio["ia"]["avisos"])
        self.assertIn("referência ausente ou fora dos trechos enviados", avisos)
        self.assertIn("estado ou explicação inválidos", avisos)


class TesteArquivoEnv(unittest.TestCase):
    def test_env_preenche_apenas_o_que_falta(self):
        import tempfile
        from analisar_impacto import carregar_env
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / ".env"
            arquivo.write_text("# comentário\nOPENROUTER_API_KEY=sk-do-arquivo\n"
                               "OPENROUTER_MODEL=\"modelo/do-arquivo\"\n", encoding="utf-8")
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "OPENROUTER_MODEL": "modelo/do-terminal"}):
                carregar_env(arquivo)
                self.assertEqual(os.environ["OPENROUTER_API_KEY"], "sk-do-arquivo")
                self.assertEqual(os.environ["OPENROUTER_MODEL"], "modelo/do-terminal")


if __name__ == "__main__":
    unittest.main()
