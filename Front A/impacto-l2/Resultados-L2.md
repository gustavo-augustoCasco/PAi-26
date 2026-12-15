# Frente A · Resultados da análise de impacto no Requests

**PAi 26 · Thales · Entrega L2**

O protótipo localizou a chamada de `PreparedRequest.prepare_url` a `requests.utils.requote_uri` em ambos os casos. A verificação dos argumentos identificou a incompatibilidade simulada e preservou a classificação compatível na mudança histórica. **Os dois casos atenderam aos três critérios definidos para a chamada de referência.**

## Resultado esperado e observado

| Verificação | Caso 1 · Simulação | Caso 2 · Histórico real |
|---|---|---|
| Escopo do grafo | `src/requests/` | `requests/` |
| Definição esperada e encontrada | `src/requests/utils.py:650` | `requests/utils.py:415` |
| Mudança detectada | Assinatura e corpo | Corpo |
| Chamador esperado e encontrado | `PreparedRequest.prepare_url` | `PreparedRequest.prepare_url` |
| Linha esperada e encontrada | `src/requests/models.py:480` | `requests/models.py:402` |
| Assinatura esperada | Incompatível | Compatível |
| Assinatura observada | Incompatível | Compatível |
| Alerta de argumento ausente | Sim, falta `safe_with_percent` | Nenhum |

Nos dois casos, a chamada conferida no código é a mesma.

```python
url = requote_uri(urlunparse([scheme, netloc, path, None, query, fragment]))
```

**Caso 1.** A assinatura passou de `requote_uri(uri)` para `requote_uri(uri, *, safe_with_percent)`. O asterisco obriga a passar o novo parâmetro pelo nome. A chamada fornece apenas o valor de `uri`. O alerta aponta o argumento ausente. Essa alteração foi criada localmente sobre a versão 2.32.5.

**Caso 2.** A [mudança histórica](https://github.com/psf/requests/commit/751b35c346e1cf373fcf4b2f19683ebfbd9dae3d) manteve `requote_uri(uri)` e alterou o tratamento de URLs com um sinal de porcentagem mal codificado. A chamada continua válida. O protótipo encontrou a dependência e classificou os argumentos. A descrição do efeito sobre URLs vem da inspeção do diff e da referência, não de uma inferência semântica do programa.

## Outras chamadas conferidas no código

A análise encontrou um segundo chamador, `requests.sessions.SessionRedirectMixin.resolve_redirects`. A leitura de `sessions.py` confirmou dois caminhos alternativos. Um deles usa `urljoin(resp.url, requote_uri(url))` e o outro usa `requote_uri(url)`. Ambos passam somente um argumento a `requote_uri`.

| Caso | Arquivo e linhas posteriores | Resultado |
|---|---|---|
| Simulação | `src/requests/sessions.py`, linhas 215 e 217 | Duas chamadas incompatíveis |
| Histórico | `requests/sessions.py`, linhas 135 e 137 | Duas chamadas compatíveis com a assinatura |

Isso explica por que o terminal apresenta **duas funções e três locais de chamada por caso**. A avaliação automática considera apenas a chamada de `prepare_url` rotulada previamente. As outras duas receberam conferência manual separada.

## Cobertura e limites observados

| Indicador do grafo posterior | Simulação | Histórico |
|---|---:|---:|
| Arquivos Python indexados | 18 | 79 |
| Definições de funções e métodos | 240 | 533 |
| Locais de chamada com ligação interna identificada | 115 | 152 |
| Chamadas sem destino interno confirmado | 792 | 1.555 |

O pacote histórico inclui dependências incorporadas. As duas versões têm tamanhos e conteúdos diferentes. Os totais de chamadas sem destino interno incluem funções nativas, código externo e expressões dinâmicas. Eles não medem a quantidade de erros nem de impactos perdidos.

- O grafo cobre chamadas diretas em corpos de funções e métodos. A análise identifica funções do mesmo módulo, imports explícitos, aliases e imports relativos simples. O alvo de chamadas como `obj.metodo()` pode depender do tipo do objeto em execução.
- A análise trata de forma conservadora nomes redefinidos, imports condicionais, destinos ambíguos, funções removidas e renomeações. Chamadas em lambdas, no nível do módulo e em expressões de definição ficam fora do grafo do piloto.
- A compatibilidade cobre o formato dos argumentos. Não garante tipos, valores, efeitos colaterais ou comportamento. Expansões por `*args` e `**kwargs` e funções decoradas podem exigir verificação manual.
- A ferramenta usa a sintaxe reconhecida pelo interpretador local. Não executa o projeto estudado, não percorre cadeias indiretas, não usa IA e não aplica correções.
- Os dois exemplos usam a mesma função-alvo. Não há rótulos suficientes para calcular precisão e recall representativos do projeto.

## Como a execução foi conferida

Os relatórios saíram da interface de terminal em modo de pastas exportadas. Os mesmos pacotes foram copiados para repositórios Git temporários, com a versão anterior registrada como base e a posterior salva no disco. O modo Git produziu as mesmas alterações, ligações e classificações, sem mudar o estado observado pelo Git. Os 17 testes de regressão passaram no Python 3.12 e no 3.13, incluindo o caso em que o chamador já foi atualizado.

Execute `python avaliar.py` na pasta do programa para repetir a demonstração. Os relatórios de terminal e a comparação estruturada estão em `resultados/`. Os identificadores dos commits e a evidência de referência estão em `casos/requests-jeu-evaluation.json`.
