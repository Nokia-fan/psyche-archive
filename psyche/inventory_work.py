"""Apply the supplied inventory procedure using a verified text-file skill.

The ordering and deduplication rules are implemented here for this record
format. The skill supplies the file operations.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from psyche.text_file_learning import SKILL_ID, TextFileSkill, execution_trace


@dataclass(frozen=True)
class InventoryWorkSpec:
    source: str
    destination: str
    delimiter: str | None = None
    header: str | None = None


@dataclass(frozen=True)
class InventoryRecord:
    number: int
    identifier: str
    item: str
    source_line: int
    text: str


def inventory_lines(source_text: str, spec: InventoryWorkSpec) -> tuple[int, list[str]]:
    if spec.delimiter == "" or spec.delimiter is not None and (
        "\n" in spec.delimiter or "\r" in spec.delimiter
    ):
        raise ValueError("Inventory delimiter must be nonempty and fit on one line")
    lines = re.split(r"\r\n|\r|\n", source_text.removeprefix("\ufeff"))
    first_record = 1
    if spec.header is not None:
        if not lines or lines[0] != spec.header:
            raise ValueError("Inventory header does not match the work specification")
        lines = lines[1:]
        first_record += 1
    return first_record, lines


def parse_inventory_row(line_number: int, line: str, spec: InventoryWorkSpec) -> InventoryRecord | None:
    if not line.strip():
        return None
    fields = line.split(maxsplit=1) if spec.delimiter is None else line.split(spec.delimiter, 1)
    identifier, item = (field.strip() for field in fields) if len(fields) == 2 else ("", "")
    if re.fullmatch(r"[0-9]+", identifier) is None or not item:
        raise ValueError(f"Invalid inventory record on source line {line_number}")
    return InventoryRecord(int(identifier), identifier, item, line_number, line)


def check_inventory_duplicate(record: InventoryRecord, previous_item: str, previous_line: int) -> None:
    if previous_item != record.item:
        raise ValueError(
            f"Conflicting items for inventory number {record.identifier} on source lines "
            f"{previous_line} and {record.source_line}"
        )


def parse_inventory(source_text: str, spec: InventoryWorkSpec) -> list[InventoryRecord]:
    """Keep the first equivalent row for each number and reject conflicting items."""
    first_record, lines = inventory_lines(source_text, spec)
    records: dict[int, InventoryRecord] = {}
    for line_number, line in enumerate(lines, start=first_record):
        record = parse_inventory_row(line_number, line, spec)
        if record is None:
            continue
        previous = records.get(record.number)
        if previous is None:
            records[record.number] = record
        else:
            check_inventory_duplicate(record, previous.item, previous.source_line)
    return sorted(records.values(), key=lambda record: record.number)


def execute_inventory_work(skill: TextFileSkill, spec: InventoryWorkSpec) -> dict:
    """Read, derive the expected result, create exclusively if absent, then read back."""
    if spec.source.casefold() == spec.destination.casefold():
        raise ValueError("The source and destination must be distinct files")

    start = len(skill.runner.history)
    attempts = []
    records = []
    output_text = None
    readback_text = None
    manifest = skill.store.get_skill(SKILL_ID)
    missing_code = manifest.verification.get("missing_read_exit_code") if manifest else None

    def perform(action, name, content=None):
        step = skill.execute(action, name, content)
        attempts.append({"action": action, "name": name, "exit_code": step.exit_code})
        return step

    def result(status, error=None):
        return {
            "status": status,
            "error": error,
            "verified": status in {"created", "already_complete"},
            "records": [asdict(record) for record in records],
            "output_text": output_text,
            "readback_text": readback_text,
            "operation_cost": len(attempts),
            "operations": attempts,
            "steps": execution_trace(skill.runner)[start:],
        }

    source = perform("read", spec.source)
    if source.exit_code != 0:
        return result("source_unreadable", source.stderr)
    try:
        records = parse_inventory(source.stdout, spec)
    except ValueError as error:
        return result("invalid_inventory", str(error))

    rows = [spec.header] if spec.header is not None else []
    rows.extend(record.text for record in records)
    output_text = "".join(row + "\n" for row in rows)
    initial = perform("read", spec.destination)
    if initial.exit_code == 0 and initial.stdout != output_text:
        readback_text = initial.stdout
        return result("destination_conflict", "Destination already contains different text")
    if initial.exit_code not in (0, missing_code):
        return result("destination_conflict", initial.stderr)

    created = False
    if initial.exit_code == missing_code:
        created = perform("create", spec.destination, output_text).exit_code == 0

    readback = perform("read", spec.destination)
    if readback.exit_code == 0:
        readback_text = readback.stdout
        if readback_text == output_text:
            return result("created" if created else "already_complete")
        return result("destination_conflict", "Destination read-back contains different text")
    if not created and initial.exit_code == missing_code and readback.exit_code != missing_code:
        return result("destination_conflict", readback.stderr)
    return result("verification_failed", readback.stderr)
