"""Reconcile annual CSV gaps with the actual, later FRE submission.

The index alone is insufficient. A successor must also occur in the capital
member of the same archive. Its native filing must identify the same company,
date and edition. Keep native field names, order and codes. In particular, the
security code in the XML is not a security label from the CSV dictionary.
"""
from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from zipfile import ZipFile

from src.parsers.streaming import RAGGED_ROW, iter_zip_csv_rows
from src.parsers.validation import DataValidator

HOLDERS = "fre_titular_valor_mobiliario"
MARKETS = "fre_mercado_estrangeiro"
CLASSES = "fre_posicao_acionaria_classe_acao"
SUPPORTED = {HOLDERS, MARKETS, CLASSES}
_VALIDATOR = DataValidator()
_COUNTERS = {"NumeroTitularesPessoaFisica", "NumeroTitularesPessoaJuridica",
             "NumeroTitularesInvestidorInstitucional"}
_MARKET = {"ValorMobiliario", "IdentificacaoValorMobiliario", "Pais", "MercadoValorMobiliario"}
_MAX_XML = 96 * 1024 * 1024


def _check(ok, reason):
    if not ok:
        raise ValueError(f"FRE native section: {reason}")


def _positive(value):
    _check(re.fullmatch(r"[0-9]+", value or "") and int(value) > 0, "invalid edition or document")
    return int(value)


def archive_rows(archive, name):
    with ZipFile(io.BytesIO(archive)) as z:
        _check(z.namelist().count(name) == 1, f"expected one {name}")
    return iter_zip_csv_rows(archive, name, encoding="latin-1", separator=";",
                             quote_none=True, flag_ragged=True)


def _key(row, index):
    if index:
        company, ref, doc, version = "CNPJ_CIA", "DT_REFER", "ID_DOC", "VERSAO"
    else:
        company, ref, doc, version = "CNPJ_Companhia", "Data_Referencia", "ID_Documento", "Versao"
    cnpj = re.sub(r"[./-]", "", row[company])
    _check(not row.get(RAGGED_ROW) and _VALIDATOR.validate_field(company, cnpj, "cnpj")[0],
           "invalid archive row")
    return cnpj, _positive(row[doc]), _positive(row[version]), date.fromisoformat(row[ref])


def successors(archive, missing, as_of):
    """Require an unambiguous, published, strictly later version per missing document."""
    _check(len(missing) == len(set(missing)), "duplicate stored key")
    years = {ref.year for _, _, _, ref in missing}
    _check(len(years) == 1, "expected one year")
    year = years.pop()
    companies = {key[0] for key in missing}
    index = {}
    ids = set()
    for row in archive_rows(archive, f"fre_cia_aberta_{year}.csv"):
        # Index IDs identify documents globally, including other companies.
        doc = _positive(row.get("ID_DOC"))
        _check(not row.get(RAGGED_ROW) and doc not in ids, "invalid or duplicate index row")
        ids.add(doc)
        if re.sub(r"[./-]", "", row["CNPJ_CIA"]) not in companies:
            continue
        key = _key(row, True)
        _check(_VALIDATOR.validate_field("data_referencia", key[3].isoformat(), "date")[0]
               and _VALIDATOR.validate_field("dt_receb", row["DT_RECEB"], "date")[0],
               "invalid reference or publication date")
        _check(key not in index and re.fullmatch(r"[0-9]{6}", row["CD_CVM"]), "ambiguous identity")
        index[key] = (row["CD_CVM"], date.fromisoformat(row["DT_RECEB"]))
    anchors = {_key(row, False) for row in archive_rows(archive, f"fre_cia_aberta_capital_social_{year}.csv")
               if re.sub(r"[./-]", "", row["CNPJ_Companhia"]) in companies}
    found = {}
    for old in missing:
        _check(old in index, f"missing predecessor {old[1]}")
        code, received = index[old]
        siblings = [k for k in index if k[0] == old[0] and k[3] == old[3]]
        newest = max(k[2] for k in siblings)
        latest = [k for k in siblings if k[2] == newest]
        _check(len(latest) == 1 and newest > old[2], f"no unique successor for {old[1]}")
        target = latest[0]
        new_code, published = index[target]
        _check(new_code == code and received <= published <= as_of and target in anchors
               and old not in anchors, f"unconfirmed successor for {old[1]}")
        found[target] = index[target]
    return found


def _one(parent, path):
    matches = parent.findall(path)
    _check(len(matches) == 1, f"missing or repeated {path}")
    return matches[0]


def _native_rows(form, kind):
    if kind == CLASSES:
        # A class breakdown is optional. Accept its withdrawal only when
        # actual shareholder positions survive and *none* has a class entry.
        group = _one(form, "ControleGrupoEconomico")
        positions = group.findall("PosicaoAcionaria")
        _check(positions and not group.findall(".//DetalhamentoPorClassesAcoes"),
               "missing parent positions or class rows still present")
        for position in positions:
            details = _one(position, "DetalhamentoAcoes")
            for field in ("QtdAcoesOrdinaria", "QtdAcoesPreferenciais"):
                qty = _one(details, field)
                _check(not len(qty) and re.fullmatch(r"[0-9]+", (qty.text or "").strip()),
                       "invalid position quantity")
            owner = _one(position, "NumeroIdentificadorAcionista")
            _check(not len(owner) and (owner.text or "").strip(), "unidentified position")
            _check(not any("Classe" in child.tag for child in position.iter()), "unknown class details")
        return []
    sections = {HOLDERS: "NumTitularesValoresMobiliarios", MARKETS: "NegociacaoMercadoEstrangeiro"}
    _check(kind in sections, "unsupported member")
    section = _one(form, "CapitalSocialValoresMobiliarios/" + sections[kind])
    rows = []
    for item in section:
        if item.tag == "Justificava":
            continue
        _check(item.tag == "ValoresMobiliarios", "unexpected security entry")
        row = {el.tag: (el.text or "").strip() for el in item}
        _check(len(row) == len(item) and not any(len(el) for el in item), "mixed or duplicate fields")
        if kind == HOLDERS:
            _check(set(row) == _COUNTERS | {"ValorMobiliario"}, "changed holder fields")
            _positive(row["ValorMobiliario"])
            for key in _COUNTERS:
                _check(re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)", row[key]),
                       "invalid holder count")
        else:
            _check(all(row.get(k) for k in _MARKET), "incomplete foreign listing")
            _positive(row["Pais"])
            if row.get("Percentual"):
                _check(re.fullmatch(r"[0-9]+(?:,[0-9]+)?", row["Percentual"]), "invalid share")
            for field in ("DataAdmissao", "DataInicioListagem"):
                if row.get(field):
                    datetime.strptime(row[field], "%d/%m/%Y")
        rows.append(row)
    _check(rows, "no security rows")
    return rows


def extract_section(body, kind, key, code):
    cnpj, _, version, ref = key
    filename = f"{code}FRE{ref:%d-%m-%Y}v{version}.xml"
    with ZipFile(io.BytesIO(body)) as z:
        members = [m for m in z.infolist() if "FRE" in m.filename.upper() and m.filename.lower().endswith(".xml")]
        _check(len(members) == 1 and members[0].filename == filename and members[0].file_size <= _MAX_XML,
               "unexpected native document")
        raw = z.read(members[0])
    _check(b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper() and b"\x00" not in raw,
           "unsupported XML declaration")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Some submissions declare UTF-8 and carry Latin-1 bytes.
        text = raw.decode("latin-1")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("FRE native section: malformed XML") from exc
    _check(root.tag == "XmlFormularioReferencia" and _one(root, "DadosEmpresa/CnpjEmpresa").text == cnpj
           and _one(root, "DadosEmpresa/CodigoCvm").text == code
           and _positive(_one(root, "Documento/VersaoDocumento").text) == version
           and _one(root, "DadosFRE/DataReferencia").text == ref.strftime("%d/%m/%Y"),
           "filing identity mismatch")
    return _native_rows(_one(root, "DadosFRE/Formulario"), kind), hashlib.sha256(raw).hexdigest()
