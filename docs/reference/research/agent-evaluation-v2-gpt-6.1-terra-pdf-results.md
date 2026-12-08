# MCP v2 research evaluation

Run: 2026-12-08T18:57:51.918605-03:00 (Brasília). Model: gpt-6.1-terra.
Same questions as the historical gpt-5-mini baseline, with a changed model. Differences reflect the full run configuration.
No v2 rubric score until independent review. The original baseline remains 2/12.
Estimated spend this run: $1.462500; cumulative: $10.102889.

| Case | V1 run | V1 technical classification | V1 rubric pass | V2 run | V2 technical classification | V2 rubric |
| --- | --- | --- | --- | --- | --- | --- |
| Q4 | completed | tool_contract_failure | False | error | technical_error | manual review required |

## Q4: error

How much area was reported vacant for the Via Parque Shopping FII property in its March 2025 filing?

{"catalog_discovered":false,"tools_inspected":true,"discovery_before_data":false,"coverage_attempted":false,"data_calls":0,"substantive_accuracy":"manual_review_required"}

AuthenticationError

Stopped after a model error or missing usage; the whole-case reserve is retained for unknown billed cost.

## Nota da tentativa de 08/12/2026

As quatro verificações do MCP passaram. A primeira requisição de Q4 retornou
`AuthenticationError`. Uma consulta posterior aos metadados do modelo
confirmou a rejeição da chave configurada, com HTTP 401 e código
`invalid_api_key`. Q4 ficou sem resposta e sem uso de tokens observado.
O executor manteve US$ 1,462500 como reserva conservadora no ledger.
Q5 não chegou a ser executada. A nota histórica de 6/12 é de outra rodada.
