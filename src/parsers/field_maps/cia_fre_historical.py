"""CIA_ABERTA FRE historical members (#1512, group A): 25 members of the yearly
FRE ZIP that the source stopped publishing in 2016, 2022 or 2023.

One table-driven module instead of 25 files: ``MEMBERS`` maps each ``cvm_config``
doc_type to a ``Member`` with the attributes of the other FRE field maps
(``TABLE``, ``FIELD_MAP``, ``INTEGERS``, ...).

Source CSV: fre_cia_aberta_<member>_{YYYY}.csv (latin-1, ; delimited), 2010 to
            ``LAST_YEAR``. Each header is identical in every archive that has the
            member (checked 2026-12-29).
Target:     cvm_fre_<member> (migration 126). A stored column is its source
            header in lower case.

Row keys, after the document (cnpj_companhia, id_documento, versao)
------------------------------------------------------------------
Checked on every row of every archive, 2010 to 2023 (944,732 rows):

* A row id that never repeats within a document: capital_social_aumento,
  _reducao and _desdobramento, politica_negociacao, plano_recompra.
* A combination that never repeats and is never empty: the stake and the year
  end (participacao_sociedade_valorizacao_acao), the year end and the account
  (informacao_financeira), the year end (distribuicao_dividendos), the id and
  the share class (capital_social_desdobramento_classe_acao and
  capital_social_reducao_classe_acao).
* historico_emissor has one row per document: the document is the whole key.
* The others have no natural key: the source repeats whole lines, or the only
  unique combination has empty cells (auditor_responsavel: CPF and start date).
  They use ``ordinal``, as the other FRE members with no row id do: the row's
  1-based position within its document in source order, before any drop.

Personal data
-------------
Only auditor_responsavel has any. As in the other FRE members, the CPF is stored
as text, only with 11 digits and valid check digits (owner decision, 2026-12-18,
#1470), and the name as filed. Its address, phone, fax and e-mail columns are
not mapped (``unmapped``), like the contact columns of the company registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

DOC_KEY = ("cnpj_companhia", "id_documento", "versao")
ORDINAL = ("ordinal",)

_DOCUMENT_HEADERS = ("CNPJ_Companhia", "Data_Referencia", "Versao", "ID_Documento")


@dataclass(frozen=True)
class Member:
    """One member: its table, years, row key and columns.

    ``columns`` holds the headers after ID_Documento, each ``Header`` (text) or
    ``Header:kind`` with kind ``id``, ``num``, ``date``, ``datetime`` (a date
    published with a midnight time), ``cpf`` or ``key`` (text of a row key, read
    verbatim).
    """

    name: str
    LAST_YEAR: int
    label: str
    columns: str
    ROW_KEY: Tuple[str, ...] = ORDINAL
    unmapped: Tuple[str, ...] = ()

    FIRST_YEAR = 2010

    @property
    def TABLE(self) -> str:
        return f"cvm_fre_{self.name}"

    @property
    def CONFLICT(self) -> Tuple[str, ...]:
        return DOC_KEY + self.ROW_KEY

    def specs(self) -> Tuple[Tuple[str, str], ...]:
        """(source header, kind) of every column after the document key."""
        return tuple(
            (header, kind or "text")
            for header, _, kind in (token.partition(":") for token in self.columns.split())
        )

    def _of_kind(self, *kinds: str) -> Tuple[str, ...]:
        return tuple(header.lower() for header, kind in self.specs() if kind in kinds)

    @property
    def INTEGERS(self) -> Tuple[str, ...]:
        return ("id_documento",) + self._of_kind("id")

    @property
    def NUMBERS(self) -> Tuple[str, ...]:
        return self._of_kind("num")

    @property
    def DATES(self) -> Tuple[str, ...]:
        return self._of_kind("date", "datetime")

    @property
    def DATETIME_HEADERS(self) -> Tuple[str, ...]:
        return tuple(header for header, kind in self.specs() if kind == "datetime")

    @property
    def DOCUMENTS(self) -> Tuple[Tuple[str, Optional[str], Optional[str], Optional[str]], ...]:
        """(source cell, person-type column, CNPJ column, CPF column)."""
        return tuple((f"{col}_doc", None, None, col) for col in self._of_kind("cpf"))

    @property
    def FIELD_MAP(self) -> dict:
        out = {
            "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
            **{h.lower(): ([h], "verbatim_text") for h in _DOCUMENT_HEADERS[1:]},
        }
        for header, kind in self.specs():
            column = f"{header.lower()}_doc" if kind == "cpf" else header.lower()
            out[column] = ([header], "text" if kind == "text" else "verbatim_text")
        return out


_YEAR = "Data_Inicio_Exercicio_Social:date Data_Fim_Exercicio_Social:date"
_CLASS = "Tipo_Classe_Acao_Preferencial"

MEMBERS: Dict[str, Member] = {f"fre_{m.name}": m for m in (
    Member(
        "participacao_sociedade_valorizacao_acao", 2023,
        "change in value of, and dividends from, each stake per year end",
        "Nome_Companhia ID_Sociedade:id Data_Encerramento:date Variacao_Percentual_Valor_Contabil:num"
        " Variacao_Percentual_Valor_Mercado:num Valor_Montante_Dividendos_Recebidos:num",
        ROW_KEY=("id_sociedade", "data_encerramento"),
    ),
    Member(
        "ativo_intangivel", 2023,
        "intangible assets: trademarks, patents, concessions and licences, with duration and loss events",
        "Nome_Companhia Tipo_Ativo Descricao_Ativo Duracao Evento_Perda_Direito Consequencia_Perda_Direito",
    ),
    Member(
        "informacao_financeira", 2023,
        "selected financial information per fiscal year",
        f"Nome_Companhia {_YEAR} Codigo_Conta:key Descricao_Conta Valor:num Informacao_Financeira"
        " Tipo_Moeda Escala_Moeda",
        ROW_KEY=("data_fim_exercicio_social", "codigo_conta"),
    ),
    Member(
        "ativo_imobilizado", 2023,
        "relevant fixed assets by place and form of ownership",
        "Nome_Companhia Descricao_Bem_Ativo Pais UF Municipio Tipo_Propriedade",
    ),
    Member(
        "volume_valor_mobiliario", 2023,
        "volume traded and price range of each security per quarter",
        f"Nome_Companhia {_YEAR} Data_Fim_Trimestre:date Valor_Mobiliario Mercado_Valor_Mobiliario"
        " Entidade_Administradora_Mercado Especie_Acao Classe_Acao_Preferencial"
        " Descricao_Outro_Valor_Mobiliario Valor_Volume_Negociado:num Valor_Maior_Cotacao:num"
        " Valor_Menor_Cotacao:num Escala_Cotacao Valor_Cotacao_Media:num",
    ),
    Member(
        "distribuicao_dividendos_classe_acao", 2023,
        "dividends and interest on equity per share class and payment date",
        f"Nome_Companhia {_YEAR} Especie_Acao Classe_Acao Dividendo_Distribuido Montante:num"
        " Data_Pagamento_Dividendo:date",
    ),
    Member(
        "capital_social_aumento", 2023,
        "capital increases: date, amount, shares issued, price and form of payment",
        "Nome_Companhia ID_Capital_Social_Aumento:id Data_Deliberacao:date Orgao_Deliberacao_Aumento"
        " Data_Emissao:date Valor_Total_Emissao:num Tipo_Subscricao Quantidade_Acoes_Ordinarias:num"
        " Quantidade_Acoes_Preferenciais:num Quantidade_Total_Acoes:num Subscricao_Capital_Anterior:num"
        " Fator_Cotacao Preco_Emissao:num Criterio_Determinacao_Preco_Emissao Forma_Integralizacao",
        ROW_KEY=("id_capital_social_aumento",),
    ),
    Member(
        "auditor_responsavel", 2023,
        "technical partner of the independent auditor, CPF stored, no contact data",
        "Nome_Companhia ID_Auditor:id Data_Inicio_Responsavel_Tecnico:date"
        " Data_Fim_Responsavel_Tecnico:date Responsavel_Tecnico CPF_Responsavel_Tecnico:cpf",
        unmapped=("Logradouro", "Complemento", "Bairro", "Cidade", "Sigla_UF", "UF", "Pais", "CEP",
                  "DDI_Telefone", "DDD_Telefone", "Telefone", "Fax", "Email"),
    ),
    Member(
        "distribuicao_dividendos", 2023,
        "net income, dividends and retained earnings per fiscal year",
        f"Nome_Companhia {_YEAR} Lucro_Liquido_Ajustado:num Taxa_Retorno_Patrimonio_Liquido_Emissor:num"
        " Lucro_Liquido_Retido:num Dividendo_Distribuido_Lucro_Liquido_Ajustado:num"
        " Dividendo_Distribuido_Total:num Data_Aprovacao_Retencao:date",
        ROW_KEY=("data_fim_exercicio_social",),
    ),
    Member(
        "obrigacao", 2023,
        "debt by type, guarantee and maturity band",
        f"Nome_Companhia {_YEAR} Tipo_Obrigacao Tipo_Garantia Descricao_Outras_Garantias"
        " Divida_Inferior_1_Ano:num Divida_1a3Anos:num Divida_3a5Anos:num Divida_Superior_5Anos:num"
        " Divida_Total:num Observacao",
    ),
    Member(
        "grupo_economico_reestruturacao", 2016,
        "corporate restructurings of the economic group",
        "Nome_Companhia Data_Operacao:date Descricao_Operacao Evento_Societario",
    ),
    Member(
        "direito_acao", 2023,
        "rights of each share class: tag along, dividends, vote, conversion and redemption",
        "Nome_Companhia Especie_Acao Classe_Acao_Preferencial Percentual_Tag_Along:num Direito_Dividendo"
        " Direito_Voto Conversibilidade Descricao_Voto_Restrito"
        " Condicao_Conversibilidade_Efeito_Capital_Social Direito_Reembolso_Capital Restricao_Circulacao"
        " Caracteristicas_Reembolso_Capital Descricao_Restricao_Circulacao Resgatavel"
        " Hipotese_Resgate_Formula_Calculo Condicao_Alteracao_Direitos Outras_Caracteristicas_Relevantes",
    ),
    Member(  # the only member with no Nome_Companhia
        "endividamento", 2023,
        "total liabilities and debt ratios per fiscal year",
        f"{_YEAR} Passivo:num Indice_Endividamento:num Tipo_Indice Descricao_Outro_Indice",
    ),
    Member(
        "politica_negociacao_cargo", 2023,
        "positions bound by each securities trading policy",
        "Nome_Companhia ID_Politica:id Cargo_Pessoa_Vinculada",
    ),
    Member(
        "historico_emissor", 2023,
        "issuer history: incorporation, country, duration and registration",
        "Nome_Companhia Data_Constituicao_Emissor:date Forma_Constituicao_Emissor"
        " Sigla_Pais_Constituicao_Emissor Pais_Constituicao_Emissor Prazo_Duracao_Emissor:date"
        " Data_Registro_Emissor:date Requisicao_Registro_Emissor",
        ROW_KEY=(),
    ),
    Member(
        "valor_mobiliario_tesouraria_ultimo_exercicio", 2016,
        "securities held in treasury at the last year end",
        f"Nome_Companhia Valor_Mobiliario Especie_Acao {_CLASS} Descricao_Valor_Mobiliario"
        " Quantidade_Valor_Mobiliario:num Valor_Preco_Medio:num Data_Aquisicao:date"
        " Percentual_Circulacao:num Escala_Cotacao",
    ),
    Member(
        "valor_mobiliario_tesouraria_movimentacao", 2023,
        "treasury securities: opening balance, purchases, sales, cancellations and closing balance",
        f"Nome_Companhia {_YEAR} Valor_Mobiliario Especie_Acao {_CLASS} Descricao_Valor_Mobiliario"
        " Escala_Cotacao Quantidade_Inicial:num Valor_Total_Inicial:num Valor_Preco_Medio_Inicial:num"
        " Quantidade_Adquirida:num Valor_Total_Adquirido:num Valor_Preco_Medio_Adquirido:num"
        " Quantidade_Alienada:num Valor_Total_Alienado:num Valor_Preco_Medio_Alienado:num"
        " Quantidade_Cancelada:num Valor_Total_Cancelado:num Valor_Preco_Medio_Cancelado:num"
        " Quantidade_Final:num Valor_Total_Final:num Valor_Preco_Medio_Final:num"
        " Percentual_Relacao_Valores_Mobiliarios_Circulacao:num",
    ),
    Member(
        "politica_negociacao", 2023,
        "securities trading policies: approval, main features and blackout rules",
        "Nome_Companhia ID_Politica:id Data_Aprovacao:datetime Orgao_Aprovacao Principais_Caracteristicas"
        " Vedacao_Procedimentos_Fiscalizacao",
        ROW_KEY=("id_politica",),
    ),
    Member(
        "plano_recompra_classe_acao", 2023,
        "share buyback plans per share class: planned and bought",
        f"Nome_Companhia ID_Plano_Recompra:id Especie_Acao {_CLASS} Quantidade_Adquirida:num"
        " Escala_Cotacao Quantidade_Prevista:num Valor_Preco_Medio:num Percentual_Previsto:num"
        " Percentual_Adquirido:num",
    ),
    Member(
        "plano_recompra", 2023,
        "share buyback plans: decision, period and reserves available",
        "Nome_Companhia ID_Plano_Recompra:id Data_Deliberacao:date Data_Inicio_Recompra:date"
        " Data_Fim_Recompra:date Valor_Reserva_Disponivel_Recompra:num Outras_Caracteristicas_Importantes",
        ROW_KEY=("id_plano_recompra",),
    ),
    Member(
        "capital_social_desdobramento", 2023,
        "stock splits, reverse splits and bonus shares: share counts before and after",
        "Nome_Companhia ID_Capital_Social_Desdobramento:id Data_Aprovacao:date Tipo_Evento"
        " Quantidade_Acoes_Ordinarias_Antes_Aprovacao:num Quantidade_Acoes_Preferenciais_Antes_Aprovacao:num"
        " Quantidade_Total_Acoes_Antes_Aprovacao:num Quantidade_Acoes_Ordinarias_Depois_Aprovacao:num"
        " Quantidade_Acoes_Preferenciais_Depois_Aprovacao:num Quantidade_Total_Acoes_Depois_Aprovacao:num",
        ROW_KEY=("id_capital_social_desdobramento",),
    ),
    Member(  # three whole lines repeat (2017, 2020, 2021), so no natural key
        "capital_social_aumento_classe_acao", 2022,
        "capital increases per preferred share class",
        f"Nome_Companhia ID_Capital_Social_Aumento:id {_CLASS} Quantidade_Acoes:num",
    ),
    Member(
        "capital_social_reducao", 2023,
        "capital reductions: date, amount, shares cancelled and reason",
        "Nome_Companhia ID_Capital_Social_Reducao:id Data_Deliberacao:date Data_Reducao:date"
        " Valor_Total_Reducao:num Quantidade_Acoes_Ordinarias:num Quantidade_Acoes_Preferenciais:num"
        " Quantidade_Total_Acoes:num Reducao_Capital_Anterior:num Valor_Restituido_Por_Acao:num"
        " Forma_Restituicao Razao_Reducao",
        ROW_KEY=("id_capital_social_reducao",),
    ),
    Member(
        "capital_social_desdobramento_classe_acao", 2022,
        "stock splits, reverse splits and bonus shares per preferred share class",
        f"Nome_Companhia ID_Capital_Social_Desdobramento:id {_CLASS}:key"
        " Quantidade_Acoes_Antes_Aprovacao:num Quantidade_Acoes_Depois_Aprovacao:num",
        ROW_KEY=("id_capital_social_desdobramento", "tipo_classe_acao_preferencial"),
    ),
    Member(
        "capital_social_reducao_classe_acao", 2022,
        "capital reductions per preferred share class",
        f"Nome_Companhia ID_Capital_Social_Reducao:id {_CLASS}:key Quantidade_Acoes:num",
        ROW_KEY=("id_capital_social_reducao", "tipo_classe_acao_preferencial"),
    ),
)}
