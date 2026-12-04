import argparse
import json
from datetime import date
from zoneinfo import ZoneInfo

import pytest

from google_health_api.cli.commands import DATATYPE_COMMANDS
from google_health_api.cli.main import build_parser as build_cli_parser
from examples.export_health_data import (
    build_cli_command,
    build_parser as build_export_parser,
    day_bounds,
    main,
    parse_list_output,
    parse_date,
    parse_rollup_output,
)


def test_parse_date_accepts_local_day_offsets(monkeypatch) -> None:
    class FixedDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 3)

    monkeypatch.setattr("examples.export_health_data.date", FixedDate)

    assert parse_date("0") == date(2026, 12, 3)
    assert parse_date("-1") == date(2026, 12, 2)
    assert parse_date("-2") == date(2026, 12, 1)
    args = build_export_parser().parse_args(
        ["--date", "-1", "--output-folder", "export"]
    )
    assert args.date == date(2026, 12, 2)


def test_parse_date_rejects_positive_offsets() -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_date("1")


def test_day_bounds_respect_timezone_daylight_saving() -> None:
    start, end = day_bounds(date(2026, 3, 29), ZoneInfo("Europe/Paris"))

    assert start.isoformat() == "2026-03-29T00:00:00+01:00"
    assert end.isoformat() == "2026-03-30T00:00:00+02:00"


def test_build_cli_command_uses_rollup_for_rollup_only_type() -> None:
    target_day = date(2026, 12, 3)
    start, end = day_bounds(target_day, ZoneInfo("UTC"))

    command = build_cli_command(
        "google-health-cli",
        "total-calories",
        target_day,
        start,
        end,
        1000,
    )

    assert command == [
        "google-health-cli",
        "--output",
        "json",
        "total-calories",
        "rollup",
        "--start-date",
        "2026-12-03",
        "--end-date",
        "2026-12-04",
    ]


def test_build_cli_command_caps_sleep_page_size() -> None:
    target_day = date(2026, 12, 3)
    start, end = day_bounds(target_day, ZoneInfo("UTC"))

    command = build_cli_command(
        "google-health-cli",
        "sleep",
        target_day,
        start,
        end,
        1000,
    )
    params = json.loads(command[command.index("--params") + 1])

    assert params["pageSize"] == 25
    assert params["startTime"] == start.isoformat()
    assert params["endTime"] == end.isoformat()


def test_build_cli_command_is_accepted_for_every_data_type() -> None:
    target_day = date(2026, 12, 3)
    start, end = day_bounds(target_day, ZoneInfo("UTC"))
    parser = build_cli_parser()

    for data_type in DATATYPE_COMMANDS:
        command = build_cli_command(
            "google-health-cli",
            data_type,
            target_day,
            start,
            end,
            1000,
        )
        parser.parse_args(command[1:])


def test_parse_list_output_keeps_records_before_error() -> None:
    output = (
        '{"name":"point-1"}\n'
        '{\n  "error": {\n    "status": "INTERNAL",\n    "message": "API failed"\n  }\n}'
    )

    records, error = parse_list_output(output)

    assert records == [{"name": "point-1"}]
    assert error is not None
    assert error["status"] == "INTERNAL"


def test_parse_rollup_output_extracts_data_points() -> None:
    output = json.dumps({"rollupDataPoints": [{"totalCalories": {"calories": 500}}]})

    records, error = parse_rollup_output(output)

    assert records == [{"totalCalories": {"calories": 500}}]
    assert error is None


def test_main_writes_partial_results_and_errors(tmp_path, monkeypatch, capsys) -> None:
    def fake_run_cli_command(_command, data_type, _environment, _timeout):
        assert _command[0] == "fake-cli"
        assert _environment
        assert _timeout > 0
        if data_type == "sleep":
            return [{"name": "sleep-point"}], {
                "status": "INTERNAL",
                "message": "API failed",
            }
        return [{"name": data_type}], None

    monkeypatch.setattr(
        "examples.export_health_data.run_cli_command",
        fake_run_cli_command,
    )
    monkeypatch.setattr(
        "examples.export_health_data.shutil.which",
        lambda executable: executable,
    )
    monkeypatch.setattr(
        "examples.export_health_data.get_localzone",
        lambda: ZoneInfo("Europe/Paris"),
    )
    output_folder = tmp_path / "export"

    result = main(
        [
            "--date",
            "2026-12-03",
            "--output-folder",
            str(output_folder),
            "--cli",
            "fake-cli",
        ]
    )
    date_folder = output_folder / "2026-12-03"
    sleep_file = date_folder / "google_health_data_2026-12-03_sleep.json"
    payload = json.loads(sleep_file.read_text(encoding="utf-8"))
    terminal_output = capsys.readouterr().out

    assert result == 1
    assert f"[1/{len(DATATYPE_COMMANDS)}] Querying steps..." in terminal_output
    sleep_index = list(DATATYPE_COMMANDS).index("sleep") + 1
    assert (
        f"[{sleep_index}/{len(DATATYPE_COMMANDS)}] sleep: completed with errors, "
        "1 record"
    ) in terminal_output
    assert "sleep-point" not in terminal_output
    assert {path.name for path in date_folder.glob("*.json")} == {
        f"google_health_data_2026-12-03_{data_type}.json"
        for data_type in DATATYPE_COMMANDS
    }
    assert not (date_folder / "google_health_data_2026-12-03.json").exists()
    assert date_folder.is_dir()
    assert payload["date"] == "2026-12-03"
    assert payload["timezone"] == "Europe/Paris"
    assert payload["interval"]["start"] == "2026-12-03T00:00:00+01:00"
    assert payload["dataType"] == "sleep"
    assert payload["data"] == [{"name": "sleep-point"}]
    assert payload["error"]["status"] == "INTERNAL"
    steps_payload = json.loads(
        (date_folder / "google_health_data_2026-12-03_steps.json").read_text(
            encoding="utf-8"
        )
    )
    assert steps_payload["dataType"] == "steps"
    assert steps_payload["data"] == [{"name": "steps"}]
    assert "error" not in steps_payload


def test_main_checks_all_type_files_before_exporting(tmp_path, monkeypatch) -> None:
    output_folder = tmp_path / "export"
    date_folder = output_folder / "2026-12-03"
    date_folder.mkdir(parents=True)
    existing_file = date_folder / "google_health_data_2026-12-03_sleep.json"
    existing_file.write_text("existing export", encoding="utf-8")

    monkeypatch.setattr(
        "examples.export_health_data.run_cli_command",
        lambda *_args: pytest.fail("CLI should not run when an export already exists"),
    )
    monkeypatch.setattr(
        "examples.export_health_data.shutil.which",
        lambda executable: executable,
    )
    monkeypatch.setattr(
        "examples.export_health_data.get_localzone",
        lambda: ZoneInfo("UTC"),
    )

    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "--date",
                "2026-12-03",
                "--output-folder",
                str(output_folder),
                "--cli",
                "fake-cli",
            ]
        )

    assert exc_info.value.code == 2
    assert existing_file.read_text(encoding="utf-8") == "existing export"
