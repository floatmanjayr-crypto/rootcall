"""Turn an exported contact list into (name, phone) pairs.

Accepts what people can actually get out of their phones and address books:
  - vCard (.vcf) from iPhone/iCloud, Android and Google Contacts
  - CSV from Google Contacts, Outlook or a spreadsheet (with or without a header row)
  - plain pasted text, one contact per line ("Mom 407 555 0100", "Mom, (407) 555-0100")
Phone numbers are returned as typed; the caller normalizes and validates them.
"""
import csv
import io
import re

MAX_TEXT_CHARS = 2_000_000
PHONE_RE = re.compile(r"\+?\(?\d[\d\s().\-]{7,}\d")
NAME_HEADER_RE = re.compile(r"name", re.I)
PHONE_HEADER_RE = re.compile(r"phone|mobile|tel|cell", re.I)
NOT_VALUE_RE = re.compile(r"type|label", re.I)


def parse_contacts(text: str) -> list[tuple[str, str]]:
    text = (text or "")[:MAX_TEXT_CHARS].replace("\r\n", "\n").replace("\r", "\n")
    if "BEGIN:VCARD" in text.upper():
        return _parse_vcf(text)
    return _parse_rows(text)


def _parse_vcf(text: str) -> list[tuple[str, str]]:
    # Long vCard lines are folded: a continuation starts with a space or tab.
    text = re.sub(r"\n[ \t]", "", text)
    found = []
    for card in re.split(r"(?i)BEGIN:VCARD", text)[1:]:
        name, phones = "", []
        for line in card.split("\n"):
            key, _, value = line.partition(":")
            field = key.split(";")[0].strip().upper()
            if field == "FN" and not name:
                name = value.strip()
            elif field == "N" and not name:
                family, given = (value.split(";") + ["", ""])[:2]
                name = f"{given} {family}".strip()
            elif field == "TEL" or field.endswith(".TEL"):
                phones.append(value.strip())
        found.extend((name, phone) for phone in phones)
    return found


def _parse_rows(text: str) -> list[tuple[str, str]]:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return []
    delimiter = "\t" if "\t" in lines[0] else (";" if lines[0].count(";") > lines[0].count(",") else ",")
    rows = list(csv.reader(lines, delimiter=delimiter))
    header = None
    if rows and not any(PHONE_RE.search(cell) for cell in rows[0]) and any(
            PHONE_HEADER_RE.search(cell) for cell in rows[0]):
        header, rows = rows[0], rows[1:]
    found = []
    for row in rows:
        if header:
            found.extend(_row_with_header(header, row))
        else:
            found.extend(_row_without_header(row))
    return found


def _row_with_header(header: list[str], row: list[str]) -> list[tuple[str, str]]:
    cells = dict(enumerate(row))
    parts = [cells.get(i, "").strip() for i, h in enumerate(header)
             if NAME_HEADER_RE.search(h) and not PHONE_HEADER_RE.search(h)]
    name = " ".join(p for p in parts if p).strip()
    phones = []
    for i, h in enumerate(header):
        if PHONE_HEADER_RE.search(h) and not NOT_VALUE_RE.search(h):
            # Google exports several numbers in one cell, separated by " ::: ".
            for chunk in re.split(r"\s*:::\s*|;(?=\s*\+?\d)", cells.get(i, "")):
                if chunk.strip():
                    phones.append(chunk.strip())
    return [(name, p) for p in phones]


def _row_without_header(row: list[str]) -> list[tuple[str, str]]:
    phones, name = [], ""
    for cell in row:
        cell = cell.strip()
        match = PHONE_RE.search(cell)
        if match:
            phones.append(match.group(0).strip())
            leftover = (cell[:match.start()] + " " + cell[match.end():]).strip(" -:,;|")
            name = name or leftover
        elif cell and not name:
            name = cell
    return [(name, p) for p in phones]
