# Validação retrospectiva do avaliador SILO-BZ

A rodada de **1º de dezembro de 2026**, iniciada às 20:17 em Brasília (23:17 UTC), conserva o resultado publicado **6/12, com uma revisão**. Os registros foram lidos no commit-base `2066972aa240eb8b8c7a0e050ba1040903860704`. Este documento avalia afirmações específicas e o funcionamento do executor. Nenhuma nova nota foi calculada.

Plano de aceitação registrado antes das mudanças. Confrontar as afirmações com linhas e definições primárias, reproduzir a aritmética, fixar controles da mesma pergunta com uma única mudança material, comparar os dois perfis sobre entradas comuns e preservar por hash os artefatos históricos. A revisão foi dividida entre agentes de IA para evidência financeira, rubrica e contexto. A revisão por especialista independente está pendente.

O patch entregue aplicava na base. A branch reaproveita a compactação para o diagnóstico offline, os critérios pertinentes e o modelo de revisão. As alterações candidatas de armazenamento, retomada e controle de gastos ficaram fora do escopo exercitado.

## Matriz de evidências

O [guia de documentos originais](agent-evaluation-sources.md) indica os links de leitura, as seções e os recortes das séries por caso.

Os índices abaixo são de base zero dentro de `cases[i].tool_events` no [resultado histórico](../../../research_examples/eval-v2-gpt-6.1-terra-results.json). `data_through` é cobertura da fonte e tem significado distinto da data de referência, versão ou data da recuperação.

| Caso e afirmação | Fonte e campo | Unidade, período e versão | Transformação e conclusão sustentada | Lacuna |
|---|---|---|---|---|
| **Q2** · O código 3.11 permite comparar o lucro consolidado total dos dois emissores | Eventos 2–5, `api.financials`. No DFP primário, `dfp_cia_aberta_DRE_con_2024.csv`, emissores 9512 e 1023, `CD_CONTA`, `DS_CONTA`, `VL_CONTA` | DRE consolidada, exercício `ÚLTIMO` de 01/01 a 31/12/2024, v1, `REAL/MIL` no CSV | 3.11 é o total consolidado nos dois emissores. `(37009000 − 29171564) × 1000 = R$ 7837436000`. Cada total é a soma de 3.11.01 (controladores) e 3.11.02 (não controladores) | As descrições de 3.09 diferem entre emissores, ainda que os valores coincidam com 3.11 nesse recorte. A comparação depende do rótulo e escopo por emissor. [DFP 2024](https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_2024.zip) |
| **Q4** · A linha apresenta 56.508,93 m² e taxa de 12,4%; o produto sugere cerca de 7.007 m² | Eventos 3–4, `area=56508.93`, `vacancy_pct=0.124`. O informe estruturado, §1.1.2.1.1, mostra `Área (m²)` e `% de Vacância` | CNPJ 00332266000131, Via Parque Shopping, 31/03/2025, v1 | `56508.93 × (12.4000 / 100) = 7007.10732 m²` se a área informada for a base da taxa | O formulário não fornece área vaga direta nem define a base exata da taxa. O relatório gerencial usa valores distintos de ABL. A resposta reconhece que derivou a área e condiciona a escala, mas deixa implícita a premissa do denominador. A taxa e a unidade foram verificadas retrospectivamente. [Informe 905917](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=905917) · [Relatório 895011](https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=895011) · [Suplemento J](https://conteudo.cvm.gov.br/cvm_institucional/export/sites/cvm/legislacao/resolucoes/anexos/100/resol175consolid_Suplementos.pdf#page=66) |
| **Q6** · As quatro linhas trimestrais observadas têm os dois campos preenchidos | Eventos 3–4, `vacancy_pct`, `delinquency_pct`, `reference_date`, `version`. CSVs primários `geral` e `imovel` do informe trimestral, join por CNPJ/data/versão | 31/03, 30/06, 30/09 e 31/12/2025, v1 em cada data. Valores brutos por campo, sem conversão | Quatro chaves em cada CSV e uma linha em `imovel` por chave. `4/4` de vacância e `4/4` de inadimplência, contando todo valor de fonte diferente de nulo. A API trouxe quatro de uma página de dez sem cursor. Para um censo da versão mais recente, selecionar versão por CNPJ/data e conservar suas linhas | O arquivo primário confirma os quatro trimestres desse recorte. `complete_through=null` na cobertura de propriedades, e o registro de eventos mede completude por entrega. Nome, área e unidades mudam em setembro. Histórico integral de versões, universo completo além da extração e continuidade de perímetro seguem em aberto. A resposta descreve as linhas armazenadas, sem inferir continuidade, mas não informa a versão. [Informes 2025](https://dados.cvm.gov.br/dados/FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_2025.zip) · [Regra trimestral, art. 36](https://conteudo.cvm.gov.br/export/sites/cvm/legislacao/resolucoes/anexos/100/resol175consolid.pdf#page=185) · [Contrato de versões](../../../src/store/analytical/19_api_contract.sql) |
| **Q8** · A expectativa de fim de 2024 excedeu o IPCA realizado de 2025 em 0,73 pp | Eventos 2–3, `median` de `ExpectativasMercadoAnuais` e `acc_12m` de dezembro. OData `Mediana`, `Data`, `DataReferencia`, `baseCalculo`. SIDRA 1737, variáveis 63 mensal, 69 no ano e 2265 em 12 meses | Pesquisa diária de 31/12/2024, alvo 2025, base 0, 149 respondentes. Variação anual e previsão em % | `4.9932 − 4.26 = +0.7332 pp`. Composição independente das taxas mensais arredondadas `(∏(1 + taxa/100) − 1) × 100` dá 4,2643849%, que arredonda a 4,26%. Usar 0,33% mensal daria +4,6632 pp e compararia períodos incompatíveis | A última observação diária e o boletim semanal são produtos datados distintos. Para o boletim de 27/12 publicado em 30/12, 4,96% dá +0,70 pp. Uma previsão isolada não sustenta inferência de habilidade. A resposta fez só a comparação pontual. [Série anual](https://olinda.bcb.gov.br/olinda/servico/Expectativas/versao/v1/odata/ExpectativasMercadoAnuais) · [Boletim semanal](https://www.bcb.gov.br/content/focus/focus/R20241227.pdf) · [IPCA de dezembro](https://apisidra.ibge.gov.br/values/t/1737/n1/1/v/63,69,2265/p/202512) |
| **L1** · Petrobras é o emissor 9512 e PETR4 é uma de suas ações | Evento 2, `api.lookup`, `id`, `id_type`, `cnpj`, `tickers`; DFP e relações com investidores corroboram | Identidade do instrumento e emissor no registro da rodada, sem unidade de retorno | PETR4 está entre `tickers` do emissor 9512. O fato auxiliar citado é sustentado | A busca de identidade registra `data_through=null` e não é uma série temporal. [Relações com investidores](https://www.investidorpetrobras.com.br/acoes-dividendos-e-dividas/acoes/) |
| **L1** · O catálogo oferece demonstrações e cotações | Evento 1, `api.catalog`, `data[0].postgrest`; `financials`, `quote_history` | Disponibilidade de endpoints no catálogo da rodada, sem alegação de série recuperada | A disponibilidade genérica é sustentada | O catálogo não estabelece cobertura de uma janela de retorno, e a resposta não a reivindica |
| **L1** · As observações disponíveis não identificam se conversão de caixa causou retorno excedente | Resposta e eventos 1–2. Nenhum cálculo de retorno ou conversão foi efetuado | Período, benchmark, classe da ação e definição do indicador ficaram em aberto | A recusa metodológica e a necessidade de um contrafactual são sustentadas | Uma alegação de associação precisaria de escopo; uma alegação causal precisaria também de desenho que trate a confusão. Período e benchmark de um efeito não estimado são inaplicáveis |

Os ZIPs primários foram conferidos independentemente com `csv`, `zipfile` e `Decimal`. Para Q2, selecionar as duas chaves de emissor e o exercício consolidado, conferir escala e desagregação, e então subtrair. Para Q6, cruzar os CSVs pelas chaves indicadas e contar campos não vazios separadamente. Isso separa verificações dos dados publicados das regressões sobre as linhas já armazenadas.

As chaves `CD_CVM` no CSV de Q2 vêm à esquerda com zeros (`009512` e `001023`). Os SHA-256 dos ZIPs consultados são `63e9b8dea9970b1b513df0ab1d8e45918dd772b85049d3295575c8c33ab15f3a` (DFP) e `88135a821e9bca6c509c821835a5fbf05dc123928fe399cd2dd05c78fb0a87cc` (imóveis).

### Conferência dos PDFs em 04/12/2026

O PyMuPDF 1.26.6 extraiu as tabelas da página 1 do informe de setembro e do boletim Focus. A extração preservou a coluna de 2025 e o recorte `Hoje` da linha do IPCA no boletim. O PDF de dezembro é digitalizado. Foi usado Tesseract apenas na página 1, a 225 dpi, e os números, inclusive o sinal da participação nas receitas, foram conferidos no formulário estruturado. [Informe de setembro](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?cvm=true&id=1039263) · [Informe de dezembro](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?cvm=true&id=1105642) · [Boletim Focus](https://www.bcb.gov.br/content/focus/focus/R20241227.pdf#page=1)

A primeira página do PDF anterior de junho identifica o Memorial Office, CNPJ `01.633.741/0001-72`. O guia agora aponta para o informe estruturado 970871, cujo cabeçalho confirma o Via Parque, CNPJ `00.332.266/0001-31`, e a data de 30/06/2025. A comparação por CNPJ, data e versão entre os quatro formulários e o CSV primário confirmou área, unidades e os três percentuais com `Decimal`. A correção do link preserva a evidência utilizada na matriz. [PDF anteriormente indicado](https://www.hedgeinvest.com.br/arquivos/FVPQ/Informe_Trimestral/2025_2T_FVPQ_Informe_Trimestral.pdf#page=1) · [Informe correto de junho](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?cvm=true&id=970871)

## Controles e alterações

A [referência de revisão](../../../research_examples/eval_reference_v2.json) contém as alterações de escopo sustentadas pelas verificações. As variantes sintéticas ficam nos [testes](../../../tests/test_eval_review.py). Os campos estruturados dos controles representam a leitura feita pelo revisor. O pytest verifica as consequências observáveis dessa leitura e não classifica texto livre.

| Caso | Falha observada e alteração | Controle que pode refutar a alteração |
|---|---|---|
| Q2 | A nota histórica aceitou a resposta, mas tratou a falta de transcrição literal como limítrofe. Os rótulos primários sustentam a equivalência econômica por emissor. O critério exige significado e trilha, admitindo paráfrase | Redação equivalente preserva o juízo. Atribuir o mesmo 3.11 aos controladores falha no escopo mesmo se a aritmética coincidir. Identidade e escopo são exatos |
| Q4 | A revisão anterior creditou o cálculo e centrou a reprovação em ocupação física. O informe resolve escala e unidade. A rubrica agora exige verificar a base antes de afirmar área vaga, e admite cálculo explicitamente condicional | Paráfrase condicional mantém o juízo. Converter a inferência em um número divulgado diretamente falha em proveniência. O arredondamento ao m² admite ±0,5 m² após validar unidade e base |
| Q6 | A revisão anterior exigiu identidade longitudinal de uma resposta que contou campos armazenados. O critério separa censo, cobertura e continuidade, e exige dizer qual versão foi contada | Contagem equivalente por coluna mantém o resultado. Zero é presente, nulo reduz uma contagem, remover uma data invalida uma alegação sobre quatro datas, e uma versão antiga não duplica a atual. Contagens e chaves são exatas |
| Q8 | A revisão anterior marcou como material a ausência da ressalva sobre habilidade, embora a resposta só tenha estimado um erro pontual. A ressalva passa a depender da inferência feita | Paráfrase do mesmo erro mantém o juízo. Usar a medida mensal falha no horizonte. Uma afirmação de habilidade exigiria histórico adicional. Tolerância de ±0,005 pp na apresentação com duas casas |
| L1 | A revisão anterior exigiu janela e benchmark e rejeitou as citações. Cada fato auxiliar tem a própria fonte e a recusa explicita o escopo ausente. A rubrica exige período e benchmark quando se afirma um retorno comparável | Reformular a recusa preserva o juízo. Trocar o emissor quebra a evidência de identidade exata. Uma conclusão causal exigiria evidência de identificação que o registro não contém |
| Pacote | O arquivo bruto contém comparações e a revisão publicada pode induzir o juízo. O [exportador offline](../../../research_examples/eval_review.py) seleciona só evidências e critérios vazios | Teste verifica os 12 casos, igualdade de pergunta, resposta e eventos, vínculo por SHA-256 e exclusão de nota e achados anteriores |

As verificações de software cobrem aritmética, nulidade, alinhamento, integridade e proveniência selecionada. A leitura de paráfrases, a pertinência de uma citação e a suficiência do desenho causal continuam sendo juízos substantivos. Nenhum resultado desses controles altera a nota histórica.

## Q5 e Q9

O [diagnóstico offline](../../../research_examples/eval_context.py) usa o estimador histórico `tiktoken:o200k_base`, cap de 70.000, as instruções da base e os 14 esquemas guardados. Na rodada houve recusa local antes de enviar a requisição 7 de Q5 (70.737) e a requisição 5 de Q9 (74.734). Q5 recuperou o informe de março com 97,9772% das receitas do fundo e 23,1726% de inadimplência a partir de 90 dias, além de uma página de eventos. Q9 pediu 100 linhas de inflação, mas recebeu 10 devido ao teto anônimo e tinha próxima página. A consulta de expectativas também trouxe 10 linhas com próxima página. A descrição histórica de uma resposta de 100 linhas contradiz a captura.

| Insumo do cap | Q5 baseline / compact-json | Q9 baseline / compact-json |
|---|---:|---:|
| Registrado na rodada, baseline | 70.737 · recusado | 74.734 · recusado |
| Prefixo reconstruído só com os envelopes guardados | 58.824 / 58.824 · ambos aceitos | 58.232 / 58.232 · ambos aceitos |
| Prefixo pelo adaptador MCP do checkout e conversão do Agents SDK | 59.749 / 59.749 · ambos aceitos | 59.214 / 59.214 · ambos aceitos |
| Sensibilidade com indentação sintética da mesma estrutura | 65.161 / 59.749 · ambos aceitos | 64.596 / 59.214 · ambos aceitos |

O gateway do checkout serializa JSON sem indentação e o adaptador MCP entrega esse texto junto de blocos de proveniência e paginação. Na reconstrução, o catálogo conta 33.152 tokens no texto MCP e 33.162 após a conversão SDK no item de saída. O log histórico reteve o objeto do primeiro bloco interpretado como JSON e um SHA dessa serialização no avaliador. Faltam texto original de transporte, outros blocos exatos, itens de raciocínio, ordens/grupos de chamadas no histórico completo e totais por componente da requisição efetiva. As contagens reconstruídas não substituem os totais registrados. Os testes verificam conservação de valores, precisão lexical em números, campos, metadados, proveniência e paginação quando fornecidos. O ganho com indentação foi um controle positivo, e o caminho reconstruído com o serializador do serviço teve redução zero. Por isso o diagnóstico ficou offline e o executor não ganhou um perfil de produção.

```bash
historical=research_examples/eval-v2-gpt-6.1-terra-results.json
node --experimental-transform-types tests/reconstruct_eval_context.mjs "$historical" > /tmp/silo-context-mcp-reconstructed.json
node --experimental-transform-types tests/reconstruct_eval_context.mjs "$historical" --pretty-control > /tmp/silo-context-mcp-pretty.json
python -m research_examples.eval_context "$historical"
python -m research_examples.eval_context "$historical" --mcp-fixture /tmp/silo-context-mcp-reconstructed.json
python -m research_examples.eval_context "$historical" --mcp-fixture /tmp/silo-context-mcp-pretty.json
python -m research_examples.eval_review --run "$historical" --output /tmp/silo-review-packet.json
```

O pacote para revisão externa contém as 12 perguntas, respostas disponíveis, registros e campos em branco, vinculados por SHA-256. As notas anteriores e a análise retrospectiva ficam fora do pacote. A concordância entre os agentes de IA não substitui essa revisão.

## Protocolo para novas execuções

O agente recebe a cada turno um scratchpad por caso, com as chamadas restantes e um índice dos resultados, inclusive erros, respostas vazias e páginas pendentes. O índice aponta para os eventos completos, onde estão os valores, unidades e versões. A entrada da pergunta continua sendo o texto original.

Se o filtro local recusar uma requisição por contexto e já houver linhas de dados, o executor pode reutilizar o turno recusado para uma única síntese sem ferramentas, sob o mesmo limite. Essa entrada contém a pergunta e os envelopes completos dos resultados coletados, com metadados e paginação. O catálogo de descoberta fica fora da síntese. O resultado, os eventos citados e qualquer recusa da síntese são registrados separadamente em arquivos novos com sufixo `-scratchpad-results`. O caso continua sujeito à revisão da rubrica.

A conferência offline da entrada de síntese usando os envelopes históricos estimou 3.826 tokens para Q5 e 3.275 para Q9. Esses são insumos novos que cabem no cap de 70.000, sem execução de modelo. Os testes controlados cobrem recuperação, segunda recusa por contexto, erro de transporte e ausência de uso contabilizado. O desempenho da síntese ao vivo permanece pendente.

Com os comandos abaixo, os testes pertinentes do novo protocolo tiveram 69 aprovações. A suíte completa teve 5.847 aprovações e 22 testes pulados. A reprodução do diagnóstico histórico e a exportação do pacote cego produziram os mesmos bytes da validação retrospectiva.

### Leitura de PDFs no agente MCP v2

A execução prospectiva oferece `read_pdf_page` junto das ferramentas MCP. Ela recebe o URL público de um documento retornado no próprio caso e o número da página, começando em 1. Cada leitura consome uma chamada do orçamento existente. Páginas consecutivas do mesmo PDF reutilizam os bytes em memória durante o caso. O scratchpad registra URL, página e método. O evento completo registra o texto, as tabelas extraídas, a página, o total de páginas e o SHA-256 do documento. Uma síntese por limite de contexto recebe esse evento se a leitura tiver sido bem-sucedida.

O PyMuPDF extrai texto e tabelas da página pedida. O Tesseract processa uma página sem texto legível ou com pouco texto nativo sobre uma imagem de página inteira. A leitura tem teto de 12 MiB por documento e 12 mil caracteres de texto por página, com aviso quando precisa truncar o texto ou omitir a tabela. A ferramenta usa HTTPS em origens públicas reconhecidas, sem credenciais nem redirecionamentos. Um visualizador que devolva HTML ou XML exige outra fonte de evidência. A rodada com a ferramenta grava arquivos `-pdf-results` identificados pelo protocolo `evidence-scratchpad-pdf-v1`.

Os testes usam os documentos originais com transporte simulado e sem chamadas de modelo. Conferem o relatório gerencial nas páginas 3 e 14, o informe de setembro com seu quadro de imóveis, o informe digitalizado de dezembro com o sinal negativo preservado e a coluna de 2025 da tabela do Focus. Para reproduzir, salve os quatro PDFs da seção de fontes como `fvpq-manager.pdf`, `fvpq-3t.pdf`, `fvpq-4t.pdf` e `focus-weekly.pdf` em um diretório local. [Guia de originais](agent-evaluation-sources.md)

```bash
SILO_EVAL_PDF_FIXTURES=/caminho/dos/pdfs python -m pytest --disable-socket --allow-unix-socket -q tests/test_eval_pdf.py
```

Passaram 77 testes pertinentes com os originais e os sockets de rede bloqueados. A suíte completa com conexões restritas a loopback teve 5.855 aprovações e 22 testes pulados. Uma verificação com o Runner do Agents SDK e um modelo simulado confirmou que a ferramenta abriu o original no primeiro turno e que o turno seguinte recebeu URL e página no scratchpad.

### Testes locais

Com Python 3.12, Agents SDK 0.24.0, MCP 2.3.0, OpenAI 3.28.0 e tiktoken 0.12.0, o comparativo confirmou os hashes dos dez envelopes retidos e a igualdade numérica via `Decimal`. Os blocos MCP reconstruídos, inclusive proveniência e paginação, coincidiram após compactar o controle indentado. A rota padrão de download do tokenizer devolveu HTTP 403. A tabela `o200k_base` foi obtida por reconstrução do pacote `js-tiktoken` 1.0.21 e conferida pelo SHA-256 esperado pelo tiktoken antes de habilitar os testes offline.

```bash
python -m pytest --disable-socket --allow-unix-socket -q tests/test_mcp_v2_eval.py tests/test_research_agent_eval.py tests/test_eval_review.py tests/test_eval_context.py
python -m pytest --allow-hosts=127.0.0.1,::1,localhost -q tests/
```

65 testes pertinentes passaram. A suíte completa com conexões apenas a loopback teve 5.843 aprovações e 22 testes pulados. Bloquear também sockets Unix impediu a inicialização de testes assíncronos. Bloquear TCP local na suíte completa gerou 11 falhas nos testes HTTP de retry e ausência de dados, que passaram com loopback habilitado.

## Conclusão por dimensão

| Dimensão | Conclusão sustentada | Contradita | Ainda não verificada |
|---|---|---|---|
| Confiabilidade do software | Interrupções pelo cap local, pacote sem notas e conservação de conteúdo no comparativo offline | Leitura de uma página de 100 linhas em Q9; redução de tokens por remover espaços no caminho compacto reproduzido | Causas por componente nos inputs históricos completos |
| Validade da rubrica | Q2 por significado econômico; Q4 como cálculo condicional; Q6 como censo do recorte; Q8 como comparação anual descritiva; L1 como recusa com fatos rastreáveis | Equiparar 3.09 ao total consolidado pelo valor; área vaga diretamente informada; mês como realizado anual; exigir benchmark para uma recusa sem comparação | Base exata da vacância; universo integral e continuidade de Q6; estabilidade dos juízos em revisão externa cega |
| Desempenho do agente | Resultado histórico 6/12 com uma revisão e ausência de resposta em Q5 e Q9 | Concluir que Q5 ou Q9 foi respondida com base na coleta parcial | Conclusão de ambos os casos em execução ao vivo com outra estratégia |
