# Reprecificação de CRI e CRA depois do PL 6.155/2026

Issue [#1375](https://github.com/PedroDnT/SILO-BZ/issues/1375). Relacionado: #1371 (o cenário
do PL no motor de impostos, `tax-rules-by-instrument.md`, adendo de 2026-12-10). Medido em
2026-12-10 (UTC-3). Script: `research_examples/pl6155_repricing/study.py`, que roda
`analysis.sql` na mesma pasta. Nada aqui é recomendação de investimento.

**Status do PL em 2026-12-10:** projeto, não lei. A Câmara aprovou em 2026-12-09; falta o
Senado e a sanção. Pelo texto da Câmara (como o adendo de #1371 o resume): IR de 5% na fonte
para pessoa física sobre CRI, CRA, LCI, LCA e LIG emitidos ou integralizados depois de
2026-12-31; o estoque emitido e integralizado até essa data segue isento até o vencimento. As
debêntures incentivadas (Lei 12.431) não mudam.

## Resposta curta

Na sessão de 2026-12-09, as taxas indicativas de CRI e CRA indexados ao IPCA não caíram em
relação às debêntures incentivadas. A diferença em diferenças fica entre −0,8 e +6,1 pb por
faixa de duração, contra um limite sem repasse de −73 a −87 pb. Em fração desse limite, o
resultado fica entre −0,07 e +0,01: no extremo de **repasse integral** (0). O intervalo de 95%
de cada faixa exclui qualquer movimento maior que 11% do limite sem repasse. Na semana anterior
(2026-12-01 a 2026-12-08), as taxas de CRI e CRA subiram mais que as do controle (+10,5 pb,
EP 4,1). É a direção oposta à de um estoque isento que ganha valor, então os preços não mostram
antecipação do PL nessa semana.

Isso mede uma sessão. Ver "Limites" antes de usar o número.

## Dados

- **Tratamento:** as taxas indicativas diárias de CRI e CRA guardadas pelo SILO (tabelas
  privadas; os nomes estão em `analysis.sql`), todo título com taxa.
- **Controle:** as taxas indicativas de debêntures, só as que a característica marca como
  incentivadas (`lei_12431 = true`).
- **Sessões disponíveis na janela da issue (2026-11-25 a 2026-12-18):** só 2026-12-01 a
  2026-12-09 (7 sessões). A captura guarda as últimas 5 sessões publicadas e só para frente.
  Não houve captura entre 2026-10-27 e 2026-12-08, então 2026-11-25 a 2026-11-30 não existem no
  SILO e não podem ser recuperados. A sessão de 2026-12-09 foi capturada em 2026-12-10 às 03:48
  UTC-3 (06:48 UTC). As sessões de 2026-12-10 a 2026-12-18 ainda não existiam na medição.
- **Sessões usadas:** pré = 2026-12-01, base = 2026-12-08 (última antes do evento), evento =
  2026-12-09.
- **Marcas paradas:** nenhuma. Todos os 273 CRI/CRA e as 622 incentivadas cotados nas duas
  sessões mudaram de taxa entre 2026-12-08 e 2026-12-09, e também entre 2026-12-01 e 2026-12-08.
  Uma variação perto de zero não vem de marca repetida.

### Classificação

- **Tipo:** a característica publicada quando o SILO a tem (só 7 títulos); senão, o código
  (`CRA...` é CRA; dois dígitos + letra do mês + 7 dígitos é CRI). A regra bate com todos os
  10 títulos que têm característica no SILO. Universo cotado: 185 CRA e 94 CRI.
- **Indexador de um CRI/CRA:** a característica publicada; senão, IPCA quando a cotação traz
  uma NTN-B de referência; senão "% do DI" quando a taxa é ≥ 50; senão "DI+ ou pré", que a
  cotação sozinha não separa. É uma inferência, não um dado publicado; os grupos dizem isso.
- **Faixa de duração:** `duration_du / 252` na sessão base.

### Medidas

- **Variação de taxa:** taxa do evento menos taxa da base, em pb, na unidade publicada (IPCA:
  taxa real; DI+: spread sobre o DI; % do DI: centésimos de ponto percentual do DI).
- **Efeito no preço:** −duração / (1 + taxa) × variação, em % do preço. Não calculado para
  % do DI, cuja taxa não é um rendimento.
- **Diferença em diferenças (DiD):** média do tratamento menos média do controle, por faixa,
  com erro padrão de Welch. Só para IPCA: é o único indexador com incentivadas suficientes (623
  IPCA, 18 pré, nenhuma DI).
- **Limite sem repasse:** os títulos novos pagam o mesmo bruto e o investidor recebe 95%, então
  a taxa do estoque isento cai 5% da taxa nominal: −0,05 × ((1 + taxa real)(1 + 4,5%) − 1),
  por título. Para IPCA + 7%, dá −59 pb (a issue usa ≈ 0,56 pp). **Limite com repasse
  integral:** os novos pagam 1/0,95 do bruto e a taxa do estoque não muda (0 pb).
- **Spread sobre a curva do indexador: não medido.** A única série de NTN-B do SILO
  (as taxas diárias do Tesouro Direto) termina em 2026-12-08 e não tem 2026-12-09. Também não cobre os
  vencimentos de referência 2028-08-15, 2031-05-15 e 2033-05-15. O valor fica ausente; nenhum
  ponto de curva foi interpolado. Dentro de uma faixa de duração, o DiD já desconta o movimento
  da curva comum aos dois grupos, em primeira ordem.

## Resultado: IPCA, tratamento contra controle

Evento = 2026-12-08 → 2026-12-09. Pré = 2026-12-01 → 2026-12-08. Médias por título.

| Duração | CRI/CRA | Incentivadas | DiD pb (EP) | DiD preço % | Limite sem repasse pb | Limite preço % | Fração do limite | DiD pré pb (EP) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| < 2 anos | 30 | 84 | −0,78 (3,59) | +0,025 | −73,0 | +0,81 | +0,011 | +7,17 (7,52) |
| 2–4 anos | 49 | 156 | +0,21 (1,39) | −0,019 | −87,5 | +2,36 | −0,002 | +16,14 (6,44) |
| 4–6 anos | 22 | 156 | −0,02 (1,07) | −0,011 | −82,6 | +3,60 | 0,000 | +11,12 (9,56) |
| ≥ 6 anos | 15 | 208 | +6,11 (2,23) | −0,355 | −83,4 | +5,51 | −0,073 | +26,90 (10,83) |
| Todas | 116 | 604 | +1,66 (1,11) | −0,118 | −82,3 | +2,60 | −0,020 | +10,47 (4,14) |

"Fração do limite": 0 é repasse integral, 1 é sem repasse. A linha "Todas" mistura durações
diferentes nos dois grupos; as faixas são a medida. O pré tem um título a menos em < 2 anos
(29) e em Todas (115).

Os grupos de origem do DiD:

| Grupo | Duração | n | Média pb | Mediana pb | Efeito preço % | Pré, média pb |
| --- | --- | --- | --- | --- | --- | --- |
| CRI/CRA IPCA | < 2 anos | 30 | −0,25 | +0,21 | +0,028 | +2,97 |
| CRI/CRA IPCA | 2–4 anos | 49 | −1,52 | −2,06 | +0,023 | +17,49 |
| CRI/CRA IPCA | 4–6 anos | 22 | −2,17 | −1,76 | +0,097 | +22,59 |
| CRI/CRA IPCA | ≥ 6 anos | 15 | +1,19 | −2,61 | −0,039 | +40,06 |
| Incentivadas IPCA | < 2 anos | 84 | +0,54 | −0,66 | +0,003 | −4,20 |
| Incentivadas IPCA | 2–4 anos | 156 | −1,73 | −1,24 | +0,042 | +1,35 |
| Incentivadas IPCA | 4–6 anos | 156 | −2,15 | −2,84 | +0,108 | +11,48 |
| Incentivadas IPCA | ≥ 6 anos | 208 | −4,92 | −4,78 | +0,316 | +13,16 |
| CRI IPCA | todas | 41 | −4,12 | −3,48 | +0,110 | +0,65 |
| CRA IPCA | todas | 75 | +0,77 | −0,09 | −0,013 | +26,86 |

## CRI e CRA sem controle (só a variação do tratamento)

Sem incentivadas DI no SILO, estes grupos não têm DiD. A variação bruta é a do mercado inteiro
mais o efeito do PL, que aqui não se separam.

| Indexador (inferido) | Tipo | Duração | n | Média pb | Mediana pb | Efeito preço % |
| --- | --- | --- | --- | --- | --- | --- |
| % do DI | todos | < 2 anos | 10 | +7,66 | +0,09 | – |
| % do DI | todos | 2–4 anos | 28 | +8,25 | +1,63 | – |
| % do DI | todos | 4–6 anos | 5 | +0,43 | −0,01 | – |
| % do DI | CRA | todas | 22 | +12,52 | +11,25 | – |
| % do DI | CRI | todas | 21 | +1,64 | −0,09 | – |
| DI+ ou pré | todos | < 2 anos | 51 | +0,23 | −0,25 | −0,008 |
| DI+ ou pré | todos | 2–4 anos | 51 | +1,52 | +0,77 | −0,045 |
| DI+ ou pré | todos | 4–6 anos | 11 | +0,18 | +1,36 | −0,007 |
| DI+ ou pré | CRA | todas | 82 | +1,47 | +0,90 | −0,038 |
| DI+ ou pré | CRI | todas | 31 | −0,94 | −0,44 | +0,011 |
| DI+ (publicado) | CRI | < 2 anos | 1 | −1,83 | −1,83 | +0,009 |

Nenhum desses grupos mostra queda de taxa. Para % do DI, "pb" são centésimos de ponto do
percentual do DI.

## Excluídos

- **CRI/CRA:** 279 títulos cotados nas três sessões usadas. 6 ficam fora do evento: 5 IPCA sem
  taxa ou sem duração em 2026-12-08 ou 2026-12-09, e 1 CRA sem taxa (sem indexador inferível).
  No pré, saem mais 1 IPCA, 5 DI+ ou pré e 3 % do DI sem taxa em 2026-12-01.
- **Incentivadas:** 641 cotadas; 19 IPCA ficam fora do evento por falta de taxa ou duração.
- **Debêntures fora do controle por construção:** 566 não incentivadas, 37 sem característica
  no SILO (incentivo desconhecido) e 1 com o campo `lei_12431` nulo.

## Para ler

- **O mercado reprecificou o estoque isento?** Não na sessão de 2026-12-09. Para IPCA, o DiD é
  de +0,2 e 0,0 pb nas faixas de 2 a 6 anos (IC 95% dentro de ±3 pb), contra um limite sem repasse perto de
  −85 pb. Na faixa ≥ 6 anos, as taxas de CRI/CRA subiram 6 pb em relação ao controle, o sinal
  oposto ao esperado.
- **Quanto em pb e em % do preço?** Entre −0,8 e +6,1 pb e entre −0,36% e +0,03% do preço, por
  faixa. O limite sem repasse é de +0,8% a +5,5% do preço.
- **Onde fica entre os limites?** No repasse integral: frações do limite entre −0,07 e +0,01.
- **Já estava no preço antes de 09/12?** Na semana de 2026-12-01 a 2026-12-08, não nessa
  direção: CRI/CRA subiram de taxa em relação às incentivadas em todas as faixas. Antes de
  2026-12-01, o SILO não tem dados para responder.

## Limites

- **Uma sessão de evento.** O horário da votação de 2026-12-09 não foi verificado. Se ela
  terminou depois do fechamento usado nas taxas indicativas, a reação aparece em 2026-12-10,
  que ainda não estava no SILO.
- **Taxas indicativas são de modelo, não negócios.** Um mercado sem negócio no dia pode ficar
  sem reação na marca.
- **O controle também é isento.** Se a escassez futura de papel isento valoriza também as
  incentivadas, o DiD subestima o efeito. Mas as incentivadas IPCA também não caíram de taxa no
  evento (−2,6 pb na média, perto do movimento da curva).
- **O estoque isento ainda cresce até 2026-12-31.** Títulos integralizados até essa data seguem
  isentos, o que pode trazer emissões em dezembro e pressionar as taxas para cima.
- **Indexador inferido** para 272 dos 279 CRI/CRA (ver "Classificação").
- **Repetir** com as sessões de 2026-12-10 a 2026-12-18 quando existirem, e depois da votação no
  Senado (`--base` = sessão anterior, `--post` = sessão da votação).

## Reproduzir

Na raiz do repositório, com `POSTGRES_URL` definido (só leitura: a sessão roda
`SET default_transaction_read_only = on`, toda consulta filtra datas e tem `LIMIT`):

```bash
python -m research_examples.pl6155_repricing.study \
  --pre 2026-12-01 --base 2026-12-08 --post 2026-12-09 --pi 0.045 --tax 0.05
```

O script imprime as sessões disponíveis, o universo de debêntures, a contagem de marcas paradas
e as duas tabelas acima.
