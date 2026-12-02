"""Dependency-free OpenXML writer for the MARK 2 forensic Excel report.

The packaged Windows terminal must be able to export a valid .xlsx without an
Office installation or optional Python packages.  This module writes the small
OOXML subset required for styled, filterable and auditable workbooks.
"""

from __future__ import annotations

import json
import math
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from xml.sax.saxutils import escape


@dataclass(frozen=True)
class Column:
    key: str
    title: str
    kind: str = "text"  # text | int | number | money | date | bool
    width: float = 16.0


@dataclass(frozen=True)
class Sheet:
    name: str
    title: str
    columns: Sequence[Column]
    rows: Sequence[Mapping[str, Any]]


INVALID_SHEET = re.compile(r"[\\/*?:\[\]]")


def _xml_text(value: Any) -> str:
    text = str(value if value is not None else "")
    # XML 1.0 excludes most C0 controls.
    text = "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 32)
    return escape(text)


def _col_name(index: int) -> str:
    out = ""
    number = index
    while number:
        number, remainder = divmod(number - 1, 26)
        out = chr(65 + remainder) + out
    return out


def _excel_serial(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    epoch = datetime(1899, 12, 30, tzinfo=timezone.utc)
    return (dt - epoch).total_seconds() / 86400.0


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _cell(ref: str, value: Any, kind: str = "text", *, style: int | None = None) -> str:
    if value is None or value == "":
        return f'<c r="{ref}" s="{style or 5}"/>'
    if kind == "date":
        serial = _excel_serial(value)
        if serial is not None:
            return f'<c r="{ref}" s="9"><v>{serial:.12g}</v></c>'
    if kind in ("int", "number", "money"):
        number = _number(value)
        if number is not None:
            sid = 6 if kind == "int" else 8 if kind == "money" else 7
            return f'<c r="{ref}" s="{sid}"><v>{number:.15g}</v></c>'
    if kind == "bool":
        return f'<c r="{ref}" s="5" t="inlineStr"><is><t>{"Да" if bool(value) else "Нет"}</t></is></c>'
    return f'<c r="{ref}" s="{style or 5}" t="inlineStr"><is><t>{_xml_text(value)}</t></is></c>'


def _formula_cell(ref: str, formula: str, cached: Any, kind: str = "number") -> str:
    sid = 8 if kind == "money" else 6 if kind == "int" else 7
    value = _number(cached) or 0.0
    return f'<c r="{ref}" s="{sid}"><f>{_xml_text(formula)}</f><v>{value:.15g}</v></c>'


def _sheet_xml(sheet: Sheet, subtitle: str) -> str:
    columns = list(sheet.columns) or [Column("value", "Значение")]
    last_col = _col_name(len(columns))
    rows_xml: list[str] = []
    rows_xml.append(
        f'<row r="1" ht="27" customHeight="1">{_cell("A1", sheet.title, style=1)}</row>'
    )
    rows_xml.append(f'<row r="2" ht="22" customHeight="1">{_cell("A2", subtitle, style=3)}</row>')
    header_cells = "".join(_cell(f"{_col_name(i)}3", column.title, style=4) for i, column in enumerate(columns, 1))
    rows_xml.append(f'<row r="3" ht="25" customHeight="1">{header_cells}</row>')
    for row_number, row in enumerate(sheet.rows, 4):
        cells = "".join(
            _cell(f"{_col_name(i)}{row_number}", row.get(column.key), column.kind)
            for i, column in enumerate(columns, 1)
        )
        rows_xml.append(f'<row r="{row_number}">{cells}</row>')
    last_row = max(3, len(sheet.rows) + 3)
    widths = "".join(
        f'<col min="{i}" max="{i}" width="{max(8.0, min(60.0, column.width))}" customWidth="1"/>'
        for i, column in enumerate(columns, 1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetPr><outlinePr summaryBelow="1" summaryRight="1"/></sheetPr>'
        '<sheetViews><sheetView showGridLines="0" workbookViewId="0">'
        '<pane ySplit="3" topLeftCell="A4" activePane="bottomLeft" state="frozen"/>'
        '<selection pane="bottomLeft" activeCell="A4" sqref="A4"/>'
        '</sheetView></sheetViews>'
        f'<cols>{widths}</cols><sheetData>{"".join(rows_xml)}</sheetData>'
        f'<mergeCells count="2"><mergeCell ref="A1:{last_col}1"/><mergeCell ref="A2:{last_col}2"/></mergeCells>'
        f'<autoFilter ref="A3:{last_col}{last_row}"/>'
        f'<dimension ref="A1:{last_col}{last_row}"/>'
        '<pageMargins left="0.35" right="0.35" top="0.6" bottom="0.6" header="0.25" footer="0.25"/>'
        '<pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0"/>'
        '</worksheet>'
    )


def _summary_sheet_xml(meta: Mapping[str, Any], subtitle: str) -> str:
    real_count = int(meta.get("real_trades", 0) or 0)
    shadow_count = int(meta.get("shadow_episodes", 0) or 0)
    real_last = max(4, real_count + 3)
    shadow_last = max(4, shadow_count + 3)
    real_net = float(meta.get("real_net_profit", 0) or 0)
    shadow_r = float(meta.get("shadow_net_r", 0) or 0)
    rows: list[str] = [
        f'<row r="1" ht="30" customHeight="1">{_cell("A1", "MARK 2 PRO · SHADOW И АУДИТ", style=1)}</row>',
        f'<row r="2" ht="22" customHeight="1">{_cell("A2", subtitle, style=3)}</row>',
        f'<row r="4">{_cell("A4", "Показатель", style=4)}{_cell("B4", "Значение", style=4)}{_cell("C4", "Пояснение", style=4)}</row>',
        f'<row r="5">{_cell("A5", "Закрытые REAL-сделки")}{_formula_cell("B5", f"COUNTA('REAL сделки'!A4:A{real_last})", real_count, "int")}{_cell("C5", "Подтверждённая история брокера за выбранный период")}</row>',
        f'<row r="6">{_cell("A6", "REAL Net P/L")}{_formula_cell("B6", f"SUM('REAL сделки'!N4:N{real_last})", real_net, "money")}{_cell("C6", "Profit + commission + swap")}</row>',
        f'<row r="7">{_cell("A7", "Shadow-эпизоды")}{_formula_cell("B7", f"COUNTA('SHADOW эпизоды'!A4:A{shadow_last})", shadow_count, "int")}{_cell("C7", "Все виртуальные эпизоды в периоде")}</row>',
        f'<row r="8">{_cell("A8", "Shadow Net R")}{_formula_cell("B8", f"SUM('SHADOW эпизоды'!S4:S{shadow_last})", shadow_r)}{_cell("C8", "Суммарный результат закрытых виртуальных сделок в R")}</row>',
        f'<row r="9">{_cell("A9", "Заблокированные сигналы")}{_cell("B9", meta.get("blocked_signals", 0), "int")}{_cell("C9", "PIE и/или Global Risk Kernel")}</row>',
        f'<row r="10">{_cell("A10", "Проблемы сверки")}{_cell("B10", meta.get("reconciliation_issues", 0), "int")}{_cell("C10", "Дубли, потерянные заявки и несовпадения")}</row>',
        f'<row r="12">{_cell("A12", "Дата формирования UTC", style=2)}{_cell("B12", str(meta.get("generated_utc") or "").replace("T", " ")[:19] + " UTC")}</row>',
        f'<row r="13">{_cell("A13", "Версия", style=2)}{_cell("B13", meta.get("version"))}</row>',
        f'<row r="14">{_cell("A14", "Период", style=2)}{_cell("B14", meta.get("period_label"))}</row>',
        f'<row r="15">{_cell("A15", "Состав REAL", style=2)}{_cell("B15", "Только MARK 2" if meta.get("terminal_only") else "Все сделки брокера")}</row>',
        f'<row r="17">{_cell("A17", "Важно", style=2)}{_cell("B17", "Исторические результаты не гарантируют будущую доходность.")}</row>',
    ]
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView showGridLines="0" workbookViewId="0"><pane ySplit="4" topLeftCell="A5" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        '<cols><col min="1" max="1" width="30" customWidth="1"/><col min="2" max="2" width="28" customWidth="1"/><col min="3" max="3" width="58" customWidth="1"/></cols>'
        f'<sheetData>{"".join(rows)}</sheetData>'
        '<mergeCells count="2"><mergeCell ref="A1:C1"/><mergeCell ref="A2:C2"/></mergeCells>'
        '<dimension ref="A1:C17"/><pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" header="0.25" footer="0.25"/>'
        '</worksheet>'
    )


def _styles_xml() -> str:
    return '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="4"><numFmt numFmtId="164" formatCode="# ##0.0000;[Red]-# ##0.0000;–"/><numFmt numFmtId="165" formatCode="# ##0.00;[Red]-# ##0.00;–"/><numFmt numFmtId="166" formatCode="dd.mm.yyyy hh:mm:ss"/><numFmt numFmtId="167" formatCode="0.00%"/></numFmts>
<fonts count="3"><font><sz val="10"/><name val="Segoe UI"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="15"/><name val="Segoe UI"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="10"/><name val="Segoe UI"/></font></fonts>
<fills count="5"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF0A1322"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FF0D5FD1"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFEAF2FF"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border><border><left style="thin"><color rgb="FFD8E2F0"/></left><right style="thin"><color rgb="FFD8E2F0"/></right><top style="thin"><color rgb="FFD8E2F0"/></top><bottom style="thin"><color rgb="FFD8E2F0"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="10">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFill="1" applyBorder="1" applyFont="1"><alignment vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="4" borderId="0" xfId="0" applyFill="1"><alignment vertical="center"/></xf>
<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"><alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="1" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"><alignment horizontal="right"/></xf>
<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"><alignment horizontal="right"/></xf>
<xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"><alignment horizontal="right"/></xf>
<xf numFmtId="166" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"><alignment horizontal="left"/></xf>
</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
<dxfs count="0"/><tableStyles count="0" defaultTableStyle="TableStyleMedium2" defaultPivotStyle="PivotStyleLight16"/>
</styleSheet>'''


def write_workbook(
    output_path: str | Path,
    *,
    meta: Mapping[str, Any],
    sheets: Sequence[Sheet],
) -> Path:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    safe_sheets = list(sheets)
    all_names = ["Сводка"] + [INVALID_SHEET.sub("_", s.name)[:31] for s in safe_sheets]
    if len(set(all_names)) != len(all_names):
        raise ValueError("Названия листов Excel должны быть уникальными")
    subtitle = (
        f"Период UTC: {meta.get('period_label', '—')} · "
        f"{'только сделки MARK 2' if meta.get('terminal_only') else 'все сделки брокера'}"
    )
    sheet_xml = [_summary_sheet_xml(meta, subtitle)] + [_sheet_xml(s, subtitle) for s in safe_sheets]
    sheets_nodes = "".join(
        f'<sheet name="{_xml_text(name)}" sheetId="{i}" r:id="rId{i}"/>'
        for i, name in enumerate(all_names, 1)
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<bookViews><workbookView xWindow="0" yWindow="0" windowWidth="24000" windowHeight="12000"/></bookViews>'
        f'<sheets>{sheets_nodes}</sheets><calcPr calcId="191029" fullCalcOnLoad="1" forceFullCalc="1"/></workbook>'
    )
    rels = "".join(
        f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(all_names) + 1)
    )
    rels += f'<Relationship Id="rId{len(all_names)+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{rels}</Relationships>'
    )
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(all_names) + 1)
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        f'{overrides}</Types>'
    )
    root_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>'''
    generated = _xml_text(meta.get("generated_utc") or datetime.now(timezone.utc).isoformat())
    core = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>MARK 2 PRO Shadow &amp; Audit</dc:title><dc:creator>by from Herman Batts</dc:creator><cp:lastModifiedBy>MARK 2 PRO</cp:lastModifiedBy><dcterms:created xsi:type="dcterms:W3CDTF">{generated}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{generated}</dcterms:modified></cp:coreProperties>'''
    vector = "".join(f'<vt:lpstr>{_xml_text(name)}</vt:lpstr>' for name in all_names)
    app = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><Application>MARK 2 PRO</Application><DocSecurity>0</DocSecurity><ScaleCrop>false</ScaleCrop><HeadingPairs><vt:vector size="2" baseType="variant"><vt:variant><vt:lpstr>Листы</vt:lpstr></vt:variant><vt:variant><vt:i4>{len(all_names)}</vt:i4></vt:variant></vt:vector></HeadingPairs><TitlesOfParts><vt:vector size="{len(all_names)}" baseType="lpstr">{vector}</vt:vector></TitlesOfParts><Company>TechnoInvest · by from Herman Batts</Company><AppVersion>10.3</AppVersion></Properties>'''
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("docProps/core.xml", core)
        archive.writestr("docProps/app.xml", app)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        archive.writestr("xl/styles.xml", _styles_xml())
        for index, xml in enumerate(sheet_xml, 1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", xml)
    return output


def json_value(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return str(value if value is not None else "")
