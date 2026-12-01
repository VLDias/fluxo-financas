#!/usr/bin/env python3
"""Extrai as tabelas oficiais de INSS e IRRF do gov.br para um JSON versionado.

Sem dependências externas: usa apenas a biblioteca padrão para funcionar no
GitHub Actions sem instalação. O script falha de forma explícita quando o layout
das páginas muda ou quando INSS e Receita ainda não estão no mesmo ano.

Uso:
    python3 tools/tax_tables/update_tables.py
    python3 tools/tax_tables/update_tables.py --check
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
import urllib.request
from decimal import Decimal, ROUND_HALF_UP
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

INSS_URL = (
    "https://www.gov.br/inss/pt-br/direitos-e-deveres/"
    "inscricao-e-contribuicao/tabela-de-contribuicao-mensal"
)
RFB_INDEX_URL = (
    "https://www.gov.br/receitafederal/pt-br/assuntos/"
    "meu-imposto-de-renda/tabelas"
)
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "app/src/main/assets/tax_tables.json"

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/122 Safari/537.36"


class TableCollector(HTMLParser):
    """Coleta linhas e células de todas as tabelas HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            if self._table is None:
                self._table = []
            self._depth += 1
        elif self._table is not None and tag == "tr":
            self._row = []
        elif self._table is not None and tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if self._table is not None and tag in ("td", "th") and self._cell is not None:
            text = re.sub(r"\s+", " ", unescape("".join(self._cell))).strip()
            if self._row is None:
                self._row = []
            self._row.append(text)
            self._cell = None
        elif self._table is not None and tag == "tr" and self._row is not None:
            if any(self._row):
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self._depth -= 1
            if self._depth == 0:
                self.tables.append(self._table)
                self._table = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def fetch(url: str, attempts: int = 3) -> str:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"},
            )
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - retry any network error
            last = exc
            time.sleep(3 + attempt * 3)
    raise RuntimeError(f"Falha ao baixar {url}: {last}")


def html_text(html: str) -> str:
    without_tags = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    without_tags = re.sub(r"<[^>]+>", " ", without_tags)
    return re.sub(r"\s+", " ", unescape(without_tags)).strip()


def money_values(text: str) -> list[int]:
    values = re.findall(r"R\$\s*([\d.]+,\d{2})", text)
    if not values:
        values = re.findall(r"([\d.]+,\d{2})", text)
    if not values:
        raise ValueError(f"Valor em reais não encontrado em: {text!r}")
    result = []
    for value in values:
        normalized = value.replace(".", "").replace(",", ".")
        result.append(int((Decimal(normalized) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))
    return result


def money_to_cents(text: str) -> int:
    return money_values(text)[0]


def max_money_cents(text: str) -> int:
    return max(money_values(text))


def rate_to_bp(text: str) -> int:
    match = re.search(r"(\d+(?:,\d+)?)\s*%", text)
    if not match:
        if "-" in text or text.strip() == "":
            return 0
        raise ValueError(f"Alíquota não encontrada em: {text!r}")
    return int((Decimal(match.group(1).replace(",", ".")) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def first_decimal(text: str) -> Decimal:
    match = re.search(r"(\d+(?:\.\d+)?(?:,\d+)?)", text)
    if not match:
        raise ValueError(f"Número não encontrado em: {text!r}")
    return Decimal(match.group(1).replace(".", "").replace(",", "."))


def _decimal_slope(text: str) -> float:
    raw = re.search(r"([\d]+(?:[.,][\d]+)?)\s*x\s*rendimentos", text, re.I).group(1)
    normalized = raw.replace(".", "").replace(",", ".") if "," in raw else raw
    return float(normalized)


def find_year(text: str) -> int:
    patterns = [
        r"Tributação de\s*(\d{4})",
        r"A partir de janeiro de\s*(\d{4})",
        r"janeiro de\s*(\d{4})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I)
        if match:
            year = int(match.group(1))
            if 2000 <= year <= 2100:
                return year
    raise ValueError("Ano da tabela não encontrado na página")


def table_matches(table: list[list[str]], *words: str) -> bool:
    if not table:
        return False
    head = " ".join(table[0]).lower()
    return all(word.lower() in head for word in words)


def parse_inss(html: str) -> tuple[int, list[dict]]:
    text = html_text(html)
    year = find_year(text)
    parser = TableCollector()
    parser.feed(html)

    candidates = []
    for table in parser.tables:
        if not table_matches(table, "salário de contribuição", "alíquota"):
            continue
        rows = table[1:]
        if len(rows) < 4:
            continue
        brackets = []
        try:
            for row in rows[:4]:
                cap = max_money_cents(row[0])
                rate = rate_to_bp(row[1])
                brackets.append({"upToCents": cap, "rateBp": rate})
        except Exception:
            continue
        if len(brackets) == 4 and all(brackets[i]["upToCents"] < brackets[i + 1]["upToCents"] for i in range(3)):
            candidates.append(brackets)

    if not candidates:
        raise ValueError("Tabela progressiva do INSS não encontrada")
    brackets = max(candidates, key=lambda b: b[-1]["upToCents"])
    return year, brackets


def parse_irrf(html: str) -> tuple[int, list[dict], int, int, dict]:
    text = html_text(html)
    year = find_year(text)

    dependent = re.search(r"Dedução mensal por dependente:\s*R\$\s*([\d.]+,\d{2})", text, re.I)
    simplified = re.search(r"Limite mensal de desconto simplificado:\s*R\$\s*([\d.]+,\d{2})", text, re.I)
    if not dependent or not simplified:
        raise ValueError("Dedução por dependente ou limite simplificado não encontrados")

    parser = TableCollector()
    parser.feed(html)

    monthly: list[list[str]] | None = None
    for table in parser.tables:
        if not table_matches(table, "base de cálculo", "alíquota", "dedução"):
            continue
        rows = table[1:]
        if len(rows) != 5:
            continue
        try:
            first_cap = money_to_cents(rows[0][0])
        except Exception:
            continue
        if 100_000 <= first_cap <= 1_000_000:  # tabela mensal, não anual
            monthly = rows
            break
    if monthly is None:
        raise ValueError("Tabela mensal do IRRF não encontrada")

    brackets: list[dict] = []
    for index, row in enumerate(monthly):
        cells = row + [""] * (3 - len(row))
        cap = None if index == len(monthly) - 1 else max_money_cents(cells[0])
        rate = rate_to_bp(cells[1])
        deduction = money_to_cents(cells[2]) if re.search(r"R\$", cells[2]) else 0
        brackets.append({"upToCents": cap, "rateBp": rate, "deductionCents": deduction})

    reduction_table: list[list[str]] | None = None
    for table in parser.tables:
        if not table_matches(table, "rendimentos tributáveis", "redução"):
            continue
        rows = table[1:]
        if len(rows) < 2:
            continue
        try:
            threshold = money_to_cents(rows[0][0])
        except Exception:
            continue
        if 100_000 <= threshold <= 1_000_000:
            reduction_table = rows
            break
    if reduction_table is None:
        raise ValueError("Tabela de redução mensal do IRRF não encontrada")

    row1, row2 = reduction_table[0], reduction_table[1]
    reduction = {
        "capCents": money_to_cents(row1[1]),
        "thresholdCents": max_money_cents(row1[0]),
        "zeroAtCents": max_money_cents(row2[0]),
        "interceptCents": money_to_cents(row2[1]),
        "slope": _decimal_slope(row2[1]),
    }

    return (
        year,
        brackets,
        money_to_cents(dependent.group(1)),
        money_to_cents(simplified.group(1)),
        reduction,
    )


def validate_table(year: int, table: dict) -> None:
    inss = table["inss"]
    irrf = table["irrf"]
    if len(inss) != 4:
        raise ValueError(f"{year}: esperava 4 faixas de INSS, encontrei {len(inss)}")
    if len(irrf) != 5:
        raise ValueError(f"{year}: esperava 5 faixas de IRRF, encontrei {len(irrf)}")
    for previous, current in zip(inss, inss[1:]):
        if current["upToCents"] <= previous["upToCents"]:
            raise ValueError(f"{year}: faixas de INSS fora de ordem")
        if current["rateBp"] < previous["rateBp"]:
            raise ValueError(f"{year}: alíquotas de INSS fora de ordem")
    if irrf[-1]["upToCents"] is not None:
        raise ValueError(f"{year}: a última faixa do IRRF deve ser sem teto")
    for previous, current in zip(irrf, irrf[1:-1]):
        if current["upToCents"] is None or current["upToCents"] <= previous["upToCents"]:
            raise ValueError(f"{year}: faixas de IRRF fora de ordem")
    reduction = table["reduction"]
    if not (0 < reduction["thresholdCents"] < reduction["zeroAtCents"]):
        raise ValueError(f"{year}: faixa de redução do IRRF inválida")
    if reduction["capCents"] <= 0 or reduction["interceptCents"] <= 0 or reduction["slope"] <= 0:
        raise ValueError(f"{year}: parâmetros de redução inválidos")
    if table["dependentDeductionCents"] <= 0 or table["simplifiedLimitCents"] <= 0:
        raise ValueError(f"{year}: deduções inválidas")


def latest_rfb_year() -> int:
    index = fetch(RFB_INDEX_URL)
    years = [int(match) for match in re.findall(r"/tabelas/(\d{4})", index)]
    if not years:
        raise ValueError("Não encontrei links de tabelas anuais na página da Receita")
    return max(years)


def build_table() -> dict:
    rfb_year = latest_rfb_year()
    rfb_url = (
        "https://www.gov.br/receitafederal/pt-br/assuntos/"
        f"meu-imposto-de-renda/tabelas/{rfb_year}"
    )
    inss_html = fetch(INSS_URL)
    rfb_html = fetch(rfb_url)
    inss_year, inss = parse_inss(inss_html)
    irrf_year, irrf, dependent, simplified, reduction = parse_irrf(rfb_html)
    if inss_year != irrf_year:
        raise ValueError(
            f"INSS está em {inss_year} e IRRF em {irrf_year}; aguarde a publicação conjunta"
        )
    table = {
        "year": inss_year,
        "inss": inss,
        "irrf": irrf,
        "dependentDeductionCents": dependent,
        "simplifiedLimitCents": simplified,
        "reduction": reduction,
    }
    validate_table(inss_year, table)
    return table


def load_existing(path: Path) -> dict:
    if not path.exists():
        return {"schemaVersion": 1, "tables": []}
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="não grava; sai 2 se houver mudança")
    args = parser.parse_args(list(argv) if argv is not None else None)

    table = build_table()
    existing = load_existing(args.output)
    tables = {int(item["year"]): item for item in existing.get("tables", [])}
    previous = copy.deepcopy(tables.get(table["year"]))
    tables[table["year"]] = table
    payload = {
        "schemaVersion": 1,
        "sources": {
            "inss": INSS_URL,
            "irrf": (
                "https://www.gov.br/receitafederal/pt-br/assuntos/"
                f"meu-imposto-de-renda/tabelas/{table['year']}"
            ),
        },
        "tables": [tables[year] for year in sorted(tables)],
    }

    changed = previous != table or args.output.exists() is False
    if not changed:
        print(f"Tabela {table['year']} sem mudanças.")
        return 0

    print(f"Tabela {table['year']} atualizada:")
    print(json.dumps(table, ensure_ascii=False, indent=2))
    if args.check:
        return 2

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Gravado em {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
