"""Generate aggregate hashtag/emote usage reports from a CyTube chat log."""

from __future__ import annotations

import argparse
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

MESSAGE_RE = re.compile(r"^\d{2}:\d{2}:\d{2} <([^>]+)>: ?(.*)$")
# Emote names may contain Unicode letters/digits, underscores, and internal hyphens.
# Requiring a non-word boundary before # avoids treating URL fragments as emotes.
HASHTAG_RE = re.compile(r"(?<!\w)#([^\W#]+(?:-[^\W#]+)*)", re.UNICODE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rank hashtag-style emotes in a CyTube chat log.")
    parser.add_argument("log", type=Path, help="Path to the chat log")
    parser.add_argument(
        "--xlsx",
        type=Path,
        default=Path("emote-usage.xlsx"),
        help="Styled Excel output (default: emote-usage.xlsx)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("emote-usage-report.md"),
        help="Markdown report output (default: emote-usage-report.md)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=100,
        help="Number of ranked candidates in the Markdown report (default: 100)",
    )
    return parser.parse_args()


def analyze(
    log_path: Path,
) -> tuple[Counter[str], Counter[str], Counter[str], int, int, int]:
    occurrences: Counter[str] = Counter()
    messages_by_emote: Counter[str] = Counter()
    users_by_emote: dict[str, set[str]] = {}
    total_lines = 0
    parsed_messages = 0
    messages_with_emotes = 0

    with log_path.open("r", encoding="utf-8", errors="replace") as log:
        for line in log:
            total_lines += 1
            match = MESSAGE_RE.match(line.rstrip("\r\n"))
            if not match:
                continue

            parsed_messages += 1
            username, message = match.groups()
            found = [name.lower() for name in HASHTAG_RE.findall(message)]
            if not found:
                continue

            messages_with_emotes += 1
            occurrences.update(found)
            unique_in_message = set(found)
            messages_by_emote.update(unique_in_message)
            for emote in unique_in_message:
                users_by_emote.setdefault(emote, set()).add(username.casefold())

    unique_users = Counter({name: len(users) for name, users in users_by_emote.items()})
    return (
        occurrences,
        messages_by_emote,
        unique_users,
        total_lines,
        parsed_messages,
        messages_with_emotes,
    )


def ranked_rows(
    occurrences: Counter[str],
    messages_by_emote: Counter[str],
    users_by_emote: Counter[str],
) -> list[tuple[int, str, int, int, int]]:
    sorted_emotes = sorted(occurrences, key=lambda name: (-occurrences[name], name))
    return [
        (
            rank,
            f"#{name}",
            occurrences[name],
            messages_by_emote[name],
            users_by_emote[name],
        )
        for rank, name in enumerate(sorted_emotes, start=1)
    ]


def _text_cell(reference: str, value: str, style: int = 0) -> str:
    return f'<c r="{reference}" s="{style}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'


def _number_cell(reference: str, value: int | float, style: int = 0) -> str:
    return f'<c r="{reference}" s="{style}"><v>{value}</v></c>'


def write_xlsx(
    path: Path,
    log_path: Path,
    rows: list[tuple[int, str, int, int, int]],
    total_lines: int,
    parsed_messages: int,
    messages_with_emotes: int,
) -> None:
    """Write a styled, dependency-free Office Open XML workbook."""

    path.parent.mkdir(parents=True, exist_ok=True)
    total_uses = sum(row[2] for row in rows)
    coverage = messages_with_emotes / parsed_messages if parsed_messages else 0.0
    header_row = 12
    first_data_row = header_row + 1
    last_row = header_row + len(rows)

    summary_rows = [
        (5, "Log lines", total_lines, 4),
        (6, "Parsed chat messages", parsed_messages, 4),
        (7, "Messages containing candidates", messages_with_emotes, 4),
        (8, "Candidate coverage", coverage, 5),
        (9, "Candidate uses", total_uses, 4),
        (10, "Unique normalized candidates", len(rows), 4),
    ]
    sheet_rows = [
        f'<row r="1" ht="28" customHeight="1">{_text_cell("A1", "Emote Usage Report", 1)}</row>',
        f'<row r="2" ht="18" customHeight="1">'
        f"{_text_cell('A2', f'Source: {log_path.name} • case-insensitive ranking', 8)}</row>",
        f'<row r="4">{_text_cell("A4", "Summary", 6)}</row>',
    ]
    sheet_rows.extend(
        f'<row r="{row_number}">{_text_cell(f"A{row_number}", label, 2)}'
        f"{_number_cell(f'B{row_number}', value, style)}</row>"
        for row_number, label, value, style in summary_rows
    )
    headers = ("Rank", "Emote", "Uses", "Messages", "Unique users")
    sheet_rows.append(
        f'<row r="{header_row}" ht="22" customHeight="1">'
        + "".join(
            _text_cell(f"{column}{header_row}", heading, 6)
            for column, heading in zip("ABCDE", headers)
        )
        + "</row>"
    )
    sheet_rows.extend(
        f'<row r="{excel_row}">'
        f"{_number_cell(f'A{excel_row}', rank, 7)}"
        f"{_text_cell(f'B{excel_row}', emote)}"
        f"{_number_cell(f'C{excel_row}', uses, 4)}"
        f"{_number_cell(f'D{excel_row}', messages, 4)}"
        f"{_number_cell(f'E{excel_row}', users, 4)}"
        "</row>"
        for excel_row, (rank, emote, uses, messages, users) in enumerate(rows, start=first_data_row)
    )

    worksheet = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>
  <dimension ref="A1:E{last_row}"/>
  <sheetViews><sheetView workbookViewId="0" showGridLines="0">
    <pane ySplit="12" topLeftCell="A13" activePane="bottomLeft" state="frozen"/>
    <selection pane="bottomLeft" activeCell="A13" sqref="A13"/>
  </sheetView></sheetViews>
  <sheetFormatPr defaultRowHeight="15"/>
  <cols>
    <col min="1" max="1" width="10" customWidth="1"/>
    <col min="2" max="2" width="34" customWidth="1"/>
    <col min="3" max="5" width="18" customWidth="1"/>
  </cols>
  <sheetData>{"".join(sheet_rows)}</sheetData>
  <mergeCells count="2"><mergeCell ref="A1:E1"/><mergeCell ref="A4:E4"/></mergeCells>
  <conditionalFormatting sqref="C{first_data_row}:C{last_row}">
    <cfRule type="dataBar" priority="1"><dataBar>
      <cfvo type="min" val="0"/><cfvo type="max" val="0"/><color rgb="FF5B9BD5"/>
    </dataBar></cfRule>
  </conditionalFormatting>
  <pageMargins left="0.25" right="0.25" top="0.5" bottom="0.5" header="0.2" footer="0.2"/>
  <pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0"/>
  <tableParts count="1"><tablePart r:id="rId1"/></tableParts>
</worksheet>"""

    styles = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0"/>
    <numFmt numFmtId="165" formatCode="0.00%"/></numFmts>
  <fonts count="4">
    <font><sz val="11"/><name val="Calibri"/><family val="2"/></font>
    <font><b/><color rgb="FFFFFFFF"/><sz val="18"/><name val="Calibri"/></font>
    <font><b/><color rgb="FF1F4E78"/><sz val="11"/><name val="Calibri"/></font>
    <font><i/><color rgb="FF666666"/><sz val="10"/><name val="Calibri"/></font>
  </fonts>
  <fills count="4">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1F4E78"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFD9EAF7"/><bgColor indexed="64"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border><left/><right/><top/><bottom style="thin"><color rgb="FFB4C6E7"/></bottom><diagonal/></border>
  </borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="9">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0"/>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0"/>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center"/></xf>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center"/></xf>
    <xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0"/>
  </cellXfs>
  <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
  <dxfs count="0"/>
  <tableStyles count="0" defaultTableStyle="TableStyleMedium2" defaultPivotStyle="PivotStyleLight16"/>
</styleSheet>"""

    table = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 id="1" name="EmoteUsage" displayName="EmoteUsage" ref="A{header_row}:E{last_row}" totalsRowShown="0">
  <autoFilter ref="A{header_row}:E{last_row}"/>
  <tableColumns count="5">
    <tableColumn id="1" name="Rank"/><tableColumn id="2" name="Emote"/>
    <tableColumn id="3" name="Uses"/><tableColumn id="4" name="Messages"/>
    <tableColumn id="5" name="Unique users"/>
  </tableColumns>
  <tableStyleInfo name="TableStyleMedium2" showFirstColumn="0" showLastColumn="0"
    showRowStripes="1" showColumnStripes="0"/>
</table>"""

    package_files = {
        "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
  <Override PartName="/xl/tables/table1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml"/>
</Types>""",
        "_rels/.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""",
        "xl/workbook.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <bookViews><workbookView/></bookViews>
  <sheets><sheet name="Emote Usage" sheetId="1" r:id="rId1"/></sheets>
  <calcPr calcId="191029" fullCalcOnLoad="1"/>
</workbook>""",
        "xl/_rels/workbook.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>""",
        "xl/worksheets/sheet1.xml": worksheet,
        "xl/worksheets/_rels/sheet1.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/table" Target="../tables/table1.xml"/>
</Relationships>""",
        "xl/styles.xml": styles,
        "xl/tables/table1.xml": table,
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as workbook:
        for filename, content in package_files.items():
            workbook.writestr(filename, content)


def write_report(
    path: Path,
    log_path: Path,
    rows: list[tuple[int, str, int, int, int]],
    total_lines: int,
    parsed_messages: int,
    messages_with_emotes: int,
    top: int,
) -> None:
    total_uses = sum(row[2] for row in rows)
    coverage = (messages_with_emotes / parsed_messages * 100) if parsed_messages else 0.0
    displayed = rows[:top]

    lines = [
        "# Emote Usage Report",
        "",
        f"Source: `{log_path.name}`",
        "",
        "## Summary",
        "",
        f"- Log lines: {total_lines:,}",
        f"- Parsed chat messages: {parsed_messages:,}",
        f"- Messages containing candidates: {messages_with_emotes:,} ({coverage:.2f}%)",
        f"- Candidate uses: {total_uses:,}",
        f"- Unique normalized candidates: {len(rows):,}",
        "- Matching is case-insensitive; names are reported in lowercase.",
        "- Each occurrence is counted, including repeated uses in one message.",
        "",
        f"## Top {len(displayed)} Candidates",
        "",
        "| Rank | Emote | Uses | Messages | Unique users |",
        "| ---: | :--- | ---: | ---: | ---: |",
    ]
    lines.extend(
        f"| {rank} | `{emote}` | {uses:,} | {messages:,} | {users:,} |"
        for rank, emote, uses, messages, users in displayed
    )
    lines.extend(
        [
            "",
            "The complete ranking is available in the accompanying Excel workbook.",
            "Low-ranked entries may be ordinary hashtags rather than emotes.",
            "",
        ]
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    if args.top < 1:
        raise SystemExit("--top must be at least 1")
    if not args.log.is_file():
        raise SystemExit(f"Log file not found: {args.log}")

    analysis = analyze(args.log)
    occurrences, messages, users, total_lines, parsed_messages, tagged_messages = analysis
    rows = ranked_rows(occurrences, messages, users)
    write_xlsx(
        args.xlsx,
        args.log,
        rows,
        total_lines,
        parsed_messages,
        tagged_messages,
    )
    write_report(
        args.report,
        args.log,
        rows,
        total_lines,
        parsed_messages,
        tagged_messages,
        args.top,
    )
    print(f"Wrote {len(rows):,} candidates to {args.xlsx}")
    print(f"Wrote report to {args.report}")


if __name__ == "__main__":
    main()
