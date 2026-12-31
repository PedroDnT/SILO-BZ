"""Read the three members of the daily share-buyback snapshot (#1526).

No storage or network here. The source publishes one file with every programme,
open and closed, and no version. A programme version is therefore the content of
its lines in all three members of one file. Every source row is either in an
accepted programme or in the reject list with a reason. A programme with any
doubtful row is held back whole. A row that names no single programme leaves
every programme in doubt, so storage refuses the file.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha256

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.fi_cda_bancos import checked_cnpj, unique_member
from src.parsers.field_maps import cia_recompra_intermediario, cia_recompra_programa, cia_recompra_quantidade
from src.parsers.fii_locacao import Member, member_rows
from src.parsers.mapping import coerce, map_rows, row_hash

PARSER_VERSION = 1
MEMBERS = {
    "programa": ("recompra_programa", cia_recompra_programa.FIELD_MAP),
    "quantidade": ("recompra_quantidade", cia_recompra_quantidade.FIELD_MAP),
    "intermediario": ("recompra_intermediario", cia_recompra_intermediario.FIELD_MAP),
}
# The programme member repeats the quantity member as one total per share type.
TOTALS = {"ORDINÁRIAS": "quantidade_acoes_ordinarias", "PREFERENCIAIS": "quantidade_acoes_preferenciais"}
_ID = re.compile(r"[1-9][0-9]{0,8}")
_COUNT = re.compile(r"[0-9]{1,38}")


@dataclass
class Programme:
    id: int
    rows: dict[str, list[dict]]

    @property
    def head(self) -> dict:
        return self.rows["programa"][0]

    @property
    def content_sha256(self) -> str:
        """Row order is not a published field, multiplicity is."""
        parts = []
        for kind in MEMBERS:
            parts += [kind, *sorted(row["row_hash"] for row in self.rows[kind])]
        return sha256("\n".join(parts).encode()).hexdigest()


@dataclass
class Reject:
    kind: str
    source_record: int
    row_hash: str
    reason: str
    id_programa: int | None = None


@dataclass
class Snapshot:
    members: dict[str, Member] = field(default_factory=dict)
    programmes: dict[int, Programme] = field(default_factory=dict)
    rejects: list[Reject] = field(default_factory=list)

    @property
    def unattributed(self) -> int:
        """Rejects that name no single programme. Any programme could be the incomplete one."""
        return sum(r.id_programa is None for r in self.rejects)


def member_name(kind: str) -> str:
    return DatasetConfig.CIA_ABERTA_DATASETS[MEMBERS[kind][0]]["csv_name_pattern"]


def _counts(row: dict, names: tuple) -> bool:
    """Whole shares only, never through float. False when a cell is malformed."""
    valid = True
    for name in names:
        value = row[name]
        ok = value is None or bool(_COUNT.fullmatch(value))
        row[name] = int(value) if value and ok else None
        valid &= ok
    return valid


def _typed(kind: str, filed: dict) -> tuple[dict, str | None]:
    """The typed row and the first reason to hold its programme. Never a guess."""
    row = {k: v for k, v in filed.items() if not k.endswith("_as_filed")}
    if kind == "programa":
        # Check the whole identifier before any digit is stripped (#1515).
        row["cnpj"] = checked_cnpj(filed["company_as_filed"])
        for name in ("data_deliberacao", "data_final_prazo"):
            row[name] = coerce(filed[name], "iso_date")
        if row["cnpj"] is None:
            return row, "invalid_company_identifier"
        if row["data_deliberacao"] is None:
            return row, "invalid_decision_date"
        if filed["data_final_prazo"] and row["data_final_prazo"] is None:
            return row, "invalid_deadline"
        if not _counts(row, tuple(TOTALS.values())):
            return row, "malformed_quantity"
    elif kind == "quantidade":
        if not _counts(row, ("quantidade_circulacao", "quantidade_operacao")):
            return row, "malformed_quantity"
        if row["quantidade_operacao"] is None:
            return row, "missing_authorised_quantity"
        if row["tipo_acao"] not in TOTALS:
            return row, "unknown_share_type"
    else:
        # A broker is a company. Keep the line, never a possible CPF or its name.
        row["cnpj_intermediario"] = checked_cnpj(filed["intermediary_as_filed"])
        if row["cnpj_intermediario"] is None:
            row["intermediario"] = None
    return row, None


def _totals_agree(rows: dict[str, list[dict]]) -> bool:
    """A blank total means no quantity line of that type. Zero does not mean blank."""
    for share_type, name in TOTALS.items():
        filed = [row["quantidade_operacao"] for row in rows["quantidade"] if row["tipo_acao"] == share_type]
        if rows["programa"][0][name] != (sum(filed) if filed else None):
            return False
    return True


def read(archive) -> Snapshot:
    """Parse exactly the three members. Any structural fault raises, nothing is partial."""
    result = Snapshot()
    found: dict[int, dict[str, list[dict]]] = defaultdict(lambda: {k: [] for k in MEMBERS})
    faults: dict[int, str] = {}
    for kind, (doc_type, field_map) in MEMBERS.items():
        name, payload = unique_member(archive, member_name(kind))
        records = member_rows(payload, f"cia_aberta/{doc_type}", field_map)
        number = 0
        for number, (_, filed, _) in enumerate(map_rows(records, field_map), 1):
            row, reason = _typed(kind, filed)
            row.update(row_hash=row_hash(filed), source_record=number, reason=reason)
            identifier = filed["programme_as_filed"] or ""
            if not _ID.fullmatch(identifier):
                result.rejects.append(Reject(kind, number, row["row_hash"], "invalid_programme_identifier"))
                continue
            row["id_programa"] = int(identifier)
            if reason:
                faults.setdefault(row["id_programa"], reason)
            found[row["id_programa"]][kind].append(row)
        result.members[kind] = Member(name, sha256(payload).hexdigest(), len(payload), number)
    for key, rows in found.items():
        heads = len(rows["programa"])
        if heads == 1 and key not in faults and _totals_agree(rows):
            result.programmes[key] = Programme(key, rows)
            continue
        # No programme line, or two: the lines cannot be tied to one true parent.
        lost = "programme_line_absent" if not heads else "duplicate_programme_identifier" if heads > 1 else None
        held = lost or ("held_with_programme" if key in faults else "totals_disagree")
        result.rejects += [
            Reject(kind, row["source_record"], row["row_hash"], lost or row["reason"] or held,
                   None if lost else key)
            for kind in MEMBERS for row in rows[kind]
        ]
    return result


def evidence(parsed: Snapshot, archive_sha256: str) -> dict:
    """Aggregates only. This is the receipt a reviewer pins before a load."""
    programmes = parsed.programmes.values()
    members = {}
    for kind, member in parsed.members.items():
        members[kind] = {
            "name": member.name, "sha256": member.sha256, "bytes": member.bytes,
            "source_rows": member.source_rows,
            "accepted_rows": sum(len(p.rows[kind]) for p in programmes),
            "rejected_rows": dict(sorted(Counter(r.reason for r in parsed.rejects if r.kind == kind).items())),
        }
    decided = sorted(p.head["data_deliberacao"].isoformat() for p in programmes)
    return {
        "parser_version": PARSER_VERSION, "archive_sha256": archive_sha256,
        "programmes": len(programmes), "unattributed_rows": parsed.unattributed,
        "first_decision_date": decided[0] if decided else None,
        "last_decision_date": decided[-1] if decided else None,
        "status_as_filed": dict(sorted(Counter(str(p.head["situacao"]) for p in programmes).items())),
        "programmes_without_quantity": sum(not p.rows["quantidade"] for p in programmes),
        "programmes_without_intermediary": sum(not p.rows["intermediario"] for p in programmes),
        "unresolved_intermediaries": sum(row["cnpj_intermediario"] is None
                                         for p in programmes for row in p.rows["intermediario"]),
        "members": members,
    }
