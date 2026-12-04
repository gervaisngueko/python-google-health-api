"""Export Google Health CLI data for one local calendar day to a JSON file."""

import argparse
import json
import os
import shutil
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from google_health_api.cli.commands import DATATYPE_COMMANDS
from google_health_api.model import DATATYPES
from tzlocal import get_localzone

DEFAULT_PAGE_SIZE = 1000
LIMITED_PAGE_SIZE_TYPES = {"exercise", "sleep"}


def parse_date(value: str) -> date:
    """Parse an ISO date or a day offset from the local date for argparse."""
    value = value.strip()
    try:
        day_offset = int(value)
    except ValueError:
        try:
            return date.fromisoformat(value)
        except ValueError as err:
            raise argparse.ArgumentTypeError(
                "Date must use YYYY-MM-DD format or a day offset such as 0 or -1."
            ) from err
    if day_offset > 0:
        raise argparse.ArgumentTypeError("Day offset must be 0 or a negative integer.")
    try:
        return date.today() + timedelta(days=day_offset)
    except OverflowError as err:
        raise argparse.ArgumentTypeError("Day offset is out of range.") from err


def parse_positive_int(value: str) -> int:
    """Parse a positive integer for argparse."""
    try:
        parsed = int(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError("Value must be a positive integer.") from err
    if parsed < 1:
        raise argparse.ArgumentTypeError("Value must be a positive integer.")
    return parsed


def day_bounds(target_day: date, timezone: ZoneInfo) -> tuple[datetime, datetime]:
    """Return the timezone-aware start and exclusive end of a calendar day."""
    next_day = target_day + timedelta(days=1)
    return (
        datetime.combine(target_day, time.min, tzinfo=timezone),
        datetime.combine(next_day, time.min, tzinfo=timezone),
    )


def build_cli_command(
    cli: str,
    data_type: str,
    target_day: date,
    start_time: datetime,
    end_time: datetime,
    page_size: int,
) -> list[str]:
    """Build the CLI command for a single data type."""
    definition = DATATYPES[data_type]
    if definition.payload_cls is None:
        if definition.rollup_cls is None:
            raise ValueError(f"{data_type} has no listable payload or rollup.")
        return [
            cli,
            "--output",
            "json",
            data_type,
            "rollup",
            "--start-date",
            target_day.isoformat(),
            "--end-date",
            (target_day + timedelta(days=1)).isoformat(),
        ]

    if data_type in LIMITED_PAGE_SIZE_TYPES:
        page_size = min(page_size, 25)
    params = json.dumps(
        {
            "startTime": start_time.isoformat(),
            "endTime": end_time.isoformat(),
            "pageSize": page_size,
        }
    )
    return [
        cli,
        "--output",
        "json",
        "--params",
        params,
        data_type,
        "list",
        "--all",
    ]


def parse_list_output(
    output: str,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Parse CLI NDJSON, retaining any records printed before an API error."""
    records: list[dict[str, Any]] = []
    lines = output.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == "{":
            try:
                payload = json.loads("\n".join(lines[index:]))
            except json.JSONDecodeError:
                return records, {
                    "status": "INVALID_JSON",
                    "message": "CLI returned malformed error JSON.",
                }
            if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
                return records, payload["error"]
            return records, {
                "status": "INVALID_OUTPUT",
                "message": "CLI returned unexpected multi-line JSON.",
            }

        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as err:
            return records, {
                "status": "INVALID_JSON",
                "message": f"CLI returned invalid NDJSON: {err.msg}",
            }
        if not isinstance(payload, dict):
            return records, {
                "status": "INVALID_OUTPUT",
                "message": "CLI returned a non-object data point.",
            }
        if isinstance(payload.get("error"), dict):
            return records, payload["error"]
        records.append(payload)
    return records, None


def parse_rollup_output(
    output: str,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Parse the CLI's JSON response for rollup-only data types."""
    try:
        payload = json.loads(output)
    except json.JSONDecodeError as err:
        return [], {
            "status": "INVALID_JSON",
            "message": f"CLI returned invalid rollup JSON: {err.msg}",
        }
    if not isinstance(payload, dict):
        return [], {
            "status": "INVALID_OUTPUT",
            "message": "CLI returned a non-object rollup response.",
        }
    if isinstance(payload.get("error"), dict):
        return [], payload["error"]
    records = payload.get("rollupDataPoints")
    if not isinstance(records, list):
        return [], {
            "status": "INVALID_OUTPUT",
            "message": "CLI response is missing rollupDataPoints.",
        }
    return records, None


def run_cli_command(
    command: list[str],
    data_type: str,
    environment: dict[str, str],
    timeout: int,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Run one CLI query without printing its health-data output."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            encoding="utf-8",
            env=environment,
            errors="replace",
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return [], {
            "status": "TIMEOUT",
            "message": f"CLI query exceeded {timeout} seconds.",
        }

    rollup_only = DATATYPES[data_type].payload_cls is None
    if rollup_only:
        records, error = parse_rollup_output(result.stdout)
    else:
        records, error = parse_list_output(result.stdout)

    if result.returncode != 0 and error is None:
        error = {
            "status": "CLI_ERROR",
            "message": result.stderr.strip()
            or f"CLI exited with status {result.returncode}.",
        }
    return records, error


def build_parser() -> argparse.ArgumentParser:
    """Create the exporter argument parser."""
    parser = argparse.ArgumentParser(
        description="Export all Google Health CLI data types for one day to JSON."
    )
    parser.add_argument(
        "--date",
        required=True,
        type=parse_date,
        help="Day to export (YYYY-MM-DD or local day offset: 0=today, -1=yesterday).",
    )
    parser.add_argument(
        "--output-folder",
        required=True,
        type=Path,
        help="Folder where the JSON export will be written.",
    )
    parser.add_argument(
        "--timezone",
        help="IANA timezone for the calendar day (default: machine's local timezone).",
    )
    parser.add_argument(
        "--token-file",
        type=Path,
        help="OAuth token.json path; defaults to GOOGLE_HEALTH_CLI_TOKEN_FILE or ./token.json.",
    )
    parser.add_argument(
        "--cli",
        help="CLI executable path; defaults to google-health-cli on PATH.",
    )
    parser.add_argument(
        "--page-size",
        default=DEFAULT_PAGE_SIZE,
        type=parse_positive_int,
        help="Page size for data point queries (default: 1000).",
    )
    parser.add_argument(
        "--timeout",
        default=300,
        type=parse_positive_int,
        help="Timeout in seconds for each data type (default: 300).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing export for the same date.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Export CLI results to a single JSON file."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        timezone = ZoneInfo(args.timezone) if args.timezone else get_localzone()
    except ZoneInfoNotFoundError:
        if args.timezone:
            parser.error(f"Unknown timezone: {args.timezone}")
        parser.error("Could not determine the machine's local timezone.")
    timezone_name = timezone.key

    cli = shutil.which(args.cli or "google-health-cli")
    if not cli:
        parser.error(
            f"{args.cli or 'google-health-cli'} was not found; install it or pass --cli."
        )

    output_folder = args.output_folder.expanduser()
    date_folder = output_folder / args.date.isoformat()
    output_files = {
        data_type: date_folder
        / f"google_health_data_{args.date.isoformat()}_{data_type}.json"
        for data_type in DATATYPE_COMMANDS
    }
    existing_files = [path for path in output_files.values() if path.exists()]
    if existing_files and not args.overwrite:
        parser.error(
            f"{existing_files[0]} exists; pass --overwrite to replace existing exports."
        )

    environment = os.environ.copy()
    if args.token_file:
        environment["GOOGLE_HEALTH_CLI_TOKEN_FILE"] = str(
            args.token_file.expanduser().resolve()
        )

    start_time, end_time = day_bounds(args.date, timezone)
    data: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, dict[str, Any]] = {}
    total_types = len(DATATYPE_COMMANDS)
    print(
        f"Exporting {total_types} data types for {args.date.isoformat()} "
        f"({timezone_name})",
        flush=True,
    )
    for index, data_type in enumerate(DATATYPE_COMMANDS, start=1):
        print(f"[{index}/{total_types}] Querying {data_type}...", flush=True)
        command = build_cli_command(
            cli,
            data_type,
            args.date,
            start_time,
            end_time,
            args.page_size,
        )
        records, error = run_cli_command(
            command,
            data_type,
            environment,
            args.timeout,
        )
        data[data_type] = records
        if error is not None:
            errors[data_type] = error
        status = "completed with errors" if error is not None else "completed"
        record_label = "record" if len(records) == 1 else "records"
        print(
            f"[{index}/{total_types}] {data_type}: {status}, "
            f"{len(records)} {record_label}",
            flush=True,
        )

    date_folder.mkdir(parents=True, exist_ok=True)
    for data_type, records in data.items():
        payload = {
            "date": args.date.isoformat(),
            "timezone": timezone_name,
            "interval": {
                "start": start_time.isoformat(),
                "endExclusive": end_time.isoformat(),
            },
            "dataType": data_type,
            "data": records,
        }
        if data_type in errors:
            payload["error"] = errors[data_type]
        output_files[data_type].write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    record_count = sum(len(records) for records in data.values())
    print(
        f"Wrote {record_count} records across {len(output_files)} files "
        f"to {date_folder}"
    )
    if errors:
        print(
            f"{len(errors)} of {len(data)} data types failed or returned partial results: "
            + ", ".join(sorted(errors))
        )
        return 1
    print(f"Exported all {len(data)} CLI data types successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
