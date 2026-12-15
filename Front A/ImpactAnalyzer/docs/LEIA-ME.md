# PAi 26 · Thales | Análise de impacto em Python

> Versão original em português, de Bruno. O README principal, em inglês, está em [`../README.md`](../README.md).

**Frente A · Protótipo L2**  
O programa encontra funções que chamam uma função alterada. Para cada chamada, mostra o arquivo, a linha e se os argumentos ainda são aceitos. A decisão de editar o código fica com o desenvolvedor.

## Experimente em um minuto

1. Abra o terminal na pasta `Front A/ImpactAnalyzer`, que contém `analisar_impacto.py` e `avaliar.py`. Todos os comandos abaixo partem dessa pasta.
2. Use Python 3.12 ou 3.13, versões testadas. Se o comando `python` não estiver disponível, use `py -3` no Windows ou `python3` no macOS e Linux.
3. Execute a demonstração com os dois casos incluídos.

```bash
python avaliar.py
```

O último resultado esperado é **2/2 casos de referência aprovados**. A demonstração roda localmente, sem instalar Requests, Git ou pacotes via pip. A opção `--salvar` atualiza as cópias dos resultados em `results/`. A referência permanece intacta.

## Ativar a análise de comportamento com OpenRouter

1. No [painel do OpenRouter](https://openrouter.ai/settings/keys), selecione a organização **Thales - ECL PAi 26** e o workspace do projeto. Crie ali uma chave de API de inferência com as permissões e o orçamento do workspace. A participação na organização dá acesso ao workspace conforme o papel atribuído. Se a tela não oferecer a criação de chaves, verifique o workspace selecionado e consulte o administrador da organização.
2. Abra o PowerShell do VS Code na pasta que contém `analisar_impacto.py`. Use este comando para carregar a chave na sessão atual, com entrada oculta.

```powershell
$env:OPENROUTER_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host "Chave de API do OpenRouter" -AsSecureString)).Password
python analisar_impacto.py --listar-modelos
```

3. Copie o ID de um modelo de texto que o workspace autorize. Substitua `ID_DO_MODELO` e execute o teste no caso público do Requests.

```powershell
python analisar_impacto.py --antes cases/caso-2-historico/antes --depois cases/caso-2-historico/depois --diff cases/caso-2-historico/alteracao.diff --escopo requests --ia --modelo "ID_DO_MODELO"
```

Em vez do comando acima, também é possível colocar a chave e o modelo em `Front A/.env` (modelo em `Front A/.env.example`), como na frente B. Para guardar o modelo durante a sessão do PowerShell, defina `$env:OPENROUTER_MODEL = "ID_DO_MODELO"` e dispense a opção `--modelo`. O mesmo modo funciona com `--repo` e pode emitir a saída estruturada com `--json`. A execução sem `--ia`, inclusive `python avaliar.py`, continua local.

Use a opção de IA apenas com código público ou código não classificado autorizado para esse serviço. O acesso à organização do OpenRouter não autoriza o envio de código confidencial. Mantenha a chave no ambiente do terminal e fora do repositório, do chat e dos relatórios.

O modo opcional envia, em uma única requisição, o diff de cada função alterada selecionada e trechos dos chamadores identificados pelo grafo. Agrupa as chamadas de um mesmo chamador, limita o envio a seis pares e a 24.000 bytes de contexto, e informa se algum par ficou de fora. O relatório separa os alertas de assinatura das hipóteses sobre comportamento. O modelo indica uma linha numerada do contexto e o programa recupera o trecho correspondente no código. A interpretação continua sujeita a revisão e testes.

Se a consulta ou a validação falhar, a CLI imprime a análise estática e registra o motivo no bloco do OpenRouter. A execução retorna código `1` quando nenhuma avaliação da consulta é aceita. O catálogo consulta o endpoint de modelos filtrado pela chave, sem enviar código. A validação automatizada deste pacote usa respostas simuladas.

## Analisar seu próprio repositório Git

Salve sua edição em um projeto Python com pelo menos um commit. Na pasta do protótipo, passe o caminho do projeto ao comando. Substitua o caminho entre aspas pelo caminho real.

```bash
python analisar_impacto.py --repo "/caminho/para/meu-projeto"
```

É necessário ter o executável Git instalado para este modo. A ferramenta identifica a raiz mesmo quando o caminho aponta para uma subpasta. Compara o último commit local, `HEAD`, com os arquivos salvos no disco. Inclui o efeito conjunto das mudanças preparadas e das que ainda não foram preparadas. Arquivos novos ainda não adicionados ao Git ficam de fora. Se já fez o commit e a pasta está limpa, o diff estará vazio.

O programa lê o Git local e os arquivos. Ele não troca de branch, não edita o índice, não faz commit e não pede uma conta do GitHub. Não envie relatórios contendo trechos confidenciais a serviços externos.

### Limitar o escopo e obter o grafo

Os caminhos de `--escopo` são relativos à raiz do projeto. Inclua a função modificada **e os arquivos onde podem estar seus chamadores**. Sem filtro, a busca cobre os arquivos Python rastreados disponíveis no diretório de trabalho.

```bash
python analisar_impacto.py --repo ../requests --escopo src/requests
python analisar_impacto.py --repo ../requests --escopo src/requests/utils.py src/requests/models.py
python analisar_impacto.py --repo ../requests --json > relatorio.json
python analisar_impacto.py --help
```

O terminal resume as chamadas sem destino confirmado. Use `--detalhes` para listá-las, ou `--json` para obter também os nós e as ligações do grafo. Sem mudanças Python no escopo, o programa encerra a análise antes de montar o grafo.

## Reproduzir um caso sem Git

Cada comando usa duas pastas de código e o diff unificado do Git que corresponde a essas versões. A comparação verifica as linhas presentes nos trechos do diff. Mantenha os três insumos juntos.

**1 · Alteração simulada sobre o Requests 2.32.5**

```bash
python analisar_impacto.py --antes cases/caso-1-simulado/antes --depois cases/caso-1-simulado/depois --diff cases/caso-1-simulado/alteracao.diff --escopo src/requests
```

**2 · Alteração histórica do Requests**

```bash
python analisar_impacto.py --antes cases/caso-2-historico/antes --depois cases/caso-2-historico/depois --diff cases/caso-2-historico/alteracao.diff --escopo requests
```

Para uma primeira demonstração com apenas um chamador, substitua o filtro do primeiro comando por `--escopo src/requests/utils.py src/requests/models.py`. Sem `--escopo`, os arquivos de testes também participam. A varredura das pastas exportadas ignora `.git`, `__pycache__`, `.venv` e `venv`.

## Ler um alerta

- **Dependência direta** indica que a função a revisar contém uma chamada à função alterada. A seta no grafo vai de quem chama para quem é chamado. A busca pelo impacto consulta a direção inversa.
- **Incompatível** indica um problema na passagem de argumentos, como a ausência de um parâmetro obrigatório. A verificação usa a chamada posterior, inclusive quando ela já foi ajustada.
- **Compatível** indica que a assinatura aceita os argumentos fornecidos. Uma mudança no comportamento da função ainda pode exigir revisão ou testes.
- **Inconclusiva** indica que o destino foi identificado, mas não é seguro concluir se a assinatura aceita a chamada. Exemplos incluem expansão de argumentos e decoradores.
- **Chamada sem destino confirmado** fica registrada à parte. A contagem pode incluir funções nativas, bibliotecas externas e métodos de objetos. Não localizá-la no grafo não permite concluir que o projeto inteiro está livre de impactos.

O analisador retorna código de saída `0` ao concluir a análise, inclusive com incompatibilidades ou diff vazio. Retorna `1` para falhas de execução ou de leitura e `2` para uso incorreto da linha de comando. Erros vão para a saída de erro. Um arquivo com sintaxe inválida pode gerar análise parcial, com aviso, ou impedir a execução se for essencial para a comparação.

## Integração com a frente C

O núcleo devolve um dicionário serializável. A CLI usa o mesmo resultado para montar texto ou JSON.

```python
from impacto import analisar, ErroEntrada

try:
    resultado = analisar(repo="../requests", escopo=["src/requests"])
except ErroEntrada as erro:
    print(erro)
else:
    for mudanca in resultado["alteracoes"]:
        for uso in mudanca["chamadas"]:
            print(uso["chamador"], uso["arquivo"], uso["linha"], uso["compatibilidade"])
```

| Componente | Responsabilidade |
|---|---|
| `analisar_impacto.py` | Lê opções do terminal e formata o resultado. |
| `impacto/entradas.py` | Obtém o diff e os arquivos locais dos dois modos de entrada. |
| `impacto/diferencas.py` | Acompanha a numeração antiga e nova de cada trecho. |
| `impacto/grafo.py` | Indexa definições e imports com AST. Em seguida, resolve chamadas e indexa chamadores. |
| `impacto/assinatura.py` | Compara as definições. Usa `inspect.Signature.bind` com marcadores, sem avaliar o valor dos argumentos. |
| `impacto/analise.py` | Liga o diff à função mais interna, consulta o grafo posterior e organiza o relatório. |
| `impacto/ia.py` | Prepara o contexto e confere as respostas opcionais do modelo. |
| `impacto/openrouter.py` | Consulta o catálogo e chama a API de inferência via HTTPS. |
| `avaliar.py` | Executa a CLI e só então compara os resultados com a referência. |
| `tests/` | Contém os testes de regressão do protótipo. |

O resultado tem os campos `estado`, `origem`, `modo`, `escopo`, `resumo`, `alteracoes`, `avisos` e `grafo`. Os nós, as ligações e as chamadas sem destino confirmado ficam em `grafo.nos`, `grafo.ligacoes` e `grafo.nao_resolvidas`. As evidências em `trecho` são reconstruídas pela AST e podem ter formatação diferente da original.

## Conferir a entrega

```bash
python -m unittest discover -s tests -v
python avaliar.py --salvar
```

O primeiro comando roda os testes do analisador. Três testes criam repositórios temporários e são ignorados se não houver Git. O segundo atualiza os relatórios dos dois casos e a comparação em JSON. Consulte [Resultados e limites do piloto](Resultados-L2.md).

Os exemplos vêm de [psf/requests](https://github.com/psf/requests). A pasta `cases/` inclui os arquivos Python das duas versões de cada caso, os diffs originais, os avisos de licença e a referência de avaliação. A primeira alteração é uma simulação local. Os identificadores das revisões estão em [`docs/casos-LEIA-ME.txt`](casos-LEIA-ME.txt). Os arquivos do Requests são insumos de leitura, mantidos separados do código do protótipo.
