"""
Unit and integration tests for read_bt.py (Echo SLSL Bluetooth Data Collector)

Executes software-only validation for:
- Three-sensor packet parsing (thumb,index,middle) and modular 5-sensor parsing
- Rejection of malformed, incomplete, empty, and wrong-length packets
- CSV initialization, header safety, incompatible-file protection, and appending
- Background serial thread consumption and buffering behavior
- Recording start/stop isolation (ensuring idle buffer packets are discarded)
"""

import csv
from pathlib import Path
import queue
import tempfile
import time
from typing import List, Optional
import pytest

from read_bt import (
    DEFAULT_CSV_PATH,
    parse_sensor_line,
    format_csv_record,
    format_reading_display,
    ensure_csv_file,
    BluetoothDataCollector,
    CSV_HEADER_1_SENSOR,
    CSV_HEADER_3_SENSORS,
    CSV_HEADER_5_SENSORS,
)


class MockSerial:
    """
    Simulates a serial connection (pyserial interface) for software-only tests.
    """

    def __init__(self, incoming_lines: Optional[List[str]] = None):
        self.queue = queue.Queue()
        self.reset_buffer_called = False
        self.closed = False
        if incoming_lines:
            for line in incoming_lines:
                self.queue.put(line.encode("utf-8"))

    def put_line(self, line: str) -> None:
        self.queue.put((line + "\n").encode("utf-8"))

    def readline(self) -> bytes:
        try:
            return self.queue.get(timeout=0.1)
        except queue.Empty:
            return b""

    def reset_input_buffer(self) -> None:
        self.reset_buffer_called = True
        # Drain any unread bytes currently waiting in the simulated buffer
        while not self.queue.empty():
            try:
                self.queue.get_nowait()
            except queue.Empty:
                break

    def close(self) -> None:
        self.closed = True


# =====================================================================
# 1. Packet Parsing Tests
# =====================================================================

def test_parse_sensor_line_three_sensors():
    assert parse_sensor_line("1520,1430,1610") == [1520, 1430, 1610]
    assert parse_sensor_line("1520,1430,1610\r\n") == [1520, 1430, 1610]
    assert parse_sensor_line("  1520 , 1430 , 1610  \n") == [1520, 1430, 1610]
    assert parse_sensor_line("0,0,0") == [0, 0, 0]
    assert parse_sensor_line("26400,19800,15200") == [26400, 19800, 15200]
    assert parse_sensor_line("-1,1430,1610") == [-1, 1430, 1610]


def test_parse_sensor_line_rejects_wrong_sensor_count():
    assert parse_sensor_line("1480") is None
    assert parse_sensor_line("1480,1320") is None
    assert parse_sensor_line("1480,1320,1500,1210") is None
    assert parse_sensor_line("1480,1320,1500,1210,1400") is None


def test_parse_sensor_line_modular_five_sensors():
    line = "1480,1320,1500,1210,1400"
    expected = [1480, 1320, 1500, 1210, 1400]
    assert parse_sensor_line(line, expected_count=5) == expected
    assert (
        parse_sensor_line(" 1480, 1320, 1500, 1210, 1400 \r\n", expected_count=5)
        == expected
    )


def test_parse_sensor_line_malformed_and_empty():
    assert parse_sensor_line("") is None
    assert parse_sensor_line("   \r\n") is None
    assert parse_sensor_line("abc") is None
    assert parse_sensor_line("1520,corrupt,1610") is None
    assert parse_sensor_line("1520,14.85,1610") is None
    assert parse_sensor_line(",,,") is None
    assert parse_sensor_line("1520,,1610") is None
    assert parse_sensor_line("1520,1430,") is None
    assert parse_sensor_line(",1430,1610") is None
    assert parse_sensor_line("1_520,1430,1610") is None


# =====================================================================
# 2. Record Formatting & Display Tests
# =====================================================================

def test_format_csv_record_three_sensors():
    record = format_csv_record(
        timestamp="2026-10-17T12:00:00",
        user_id="P01",
        session_id="S01",
        sign_label="Hello",
        repetition=1,
        values=[1520, 1430, 1610],
        expected_count=3,
    )
    assert record == [
        "2026-10-17T12:00:00",
        "P01",
        "S01",
        "Hello",
        "1",
        "1520",
        "1430",
        "1610",
    ]
    assert len(record) == len(CSV_HEADER_3_SENSORS)
    assert CSV_HEADER_3_SENSORS == [
        "timestamp",
        "user_id",
        "session_id",
        "sign_label",
        "repetition",
        "thumb",
        "index",
        "middle",
    ]


def test_format_csv_record_modular_five_sensors():
    values = [1480, 1320, 1500, 1210, 1400]
    record = format_csv_record(
        timestamp="2026-10-17T12:00:00",
        user_id="P01",
        session_id="S01",
        sign_label="Water",
        repetition=2,
        values=values,
        expected_count=5,
    )
    assert record == [
        "2026-10-17T12:00:00",
        "P01",
        "S01",
        "Water",
        "2",
        "1480",
        "1320",
        "1500",
        "1210",
        "1400",
    ]
    assert len(record) == len(CSV_HEADER_5_SENSORS)


def test_format_csv_record_rejects_mismatched_expected_count():
    with pytest.raises(ValueError):
        format_csv_record(
            timestamp="2026-10-17T12:00:00",
            user_id="P01",
            session_id="S01",
            sign_label="Hello",
            repetition=1,
            values=[1520, 1430],
            expected_count=3,
        )


def test_format_reading_display_three_sensors():
    assert format_reading_display(None) == "Waiting for data..."
    assert (
        format_reading_display([1520, 1430, 1610])
        == "Thumb=1520, Index=1430, Middle=1610"
    )


# =====================================================================
# 3. CSV File Management & Append Preservation Tests
# =====================================================================

def test_default_csv_path_targets_three_sensors_dataset():
    assert DEFAULT_CSV_PATH.parts[-3:] == ("data", "raw", "training_data_3sensors.csv")


def test_ensure_csv_file_creates_dir_and_header():
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "data" / "raw" / "training_data_3sensors.csv"
        assert not csv_path.exists()

        resolved_path = ensure_csv_file(csv_path)

        assert resolved_path == csv_path
        assert csv_path.exists()
        with open(csv_path, mode="r", encoding="utf-8") as f:
            reader = list(csv.reader(f))
            assert len(reader) == 1
            assert reader[0] == CSV_HEADER_3_SENSORS


def test_ensure_csv_file_preserves_existing_data():
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "training_data_3sensors.csv"
        ensure_csv_file(csv_path)
        with open(csv_path, mode="a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                ["2026-10-17T12:00:00", "P01", "S01", "Hello", "1", "1520", "1430", "1610"]
            )

        resolved_path = ensure_csv_file(csv_path)
        assert resolved_path == csv_path

        with open(csv_path, mode="r", encoding="utf-8") as f:
            reader = list(csv.reader(f))
            assert len(reader) == 2
            assert reader[0] == CSV_HEADER_3_SENSORS
            assert reader[1][3] == "Hello"
            assert reader[1][5:] == ["1520", "1430", "1610"]


def test_ensure_csv_file_protects_incompatible_existing_file(capsys):
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "training_data_3sensors.csv"
        existing_rows = [
            CSV_HEADER_1_SENSOR,
            ["2026-10-17T12:00:00", "P01", "S01", "Hello", "1", "1450"],
        ]
        with open(csv_path, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerows(existing_rows)

        resolved_path = ensure_csv_file(csv_path)
        captured = capsys.readouterr()

        assert "incompatible header" in captured.out.lower()
        assert resolved_path != csv_path
        assert resolved_path.parent == csv_path.parent
        assert resolved_path.exists()

        # Original file must remain completely untouched
        with open(csv_path, mode="r", encoding="utf-8") as f:
            assert list(csv.reader(f)) == existing_rows

        # Safe alternative file must have the 3-sensor header
        with open(resolved_path, mode="r", encoding="utf-8") as f:
            alt_rows = list(csv.reader(f))
            assert alt_rows == [CSV_HEADER_3_SENSORS]


# =====================================================================
# 4. Collector Streaming, Recording Control, and Buffer Isolation
# =====================================================================

def test_collector_buffering_and_recording_isolation():
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "training_data_3sensors.csv"
        mock_serial = MockSerial()

        collector = BluetoothDataCollector(
            port="MOCK_PORT", csv_path=csv_path, serial_instance=mock_serial
        )
        collector.start()

        # Step 1: Send samples while recording is IDLE (not active)
        for line in ["1000,1100,1200", "1010,1110,1210", "1020,1120,1220"]:
            mock_serial.put_line(line)

        time.sleep(0.3)
        status = collector.get_status()
        assert status["total_received"] == 3
        assert status["latest_reading"] == [1020, 1120, 1220]

        # Verify CSV has NO data rows yet (only header)
        with open(csv_path, mode="r", encoding="utf-8") as f:
            rows = list(csv.reader(f))
            assert len(rows) == 1
            assert rows[0] == CSV_HEADER_3_SENSORS

        # Step 2: Start recording repetition 1
        collector.start_recording(
            user_id="P01", session_id="S01", sign_label="Hello", repetition=1
        )
        assert mock_serial.reset_buffer_called is True

        active_packets = [
            "1520,1430,1610",
            "1525,1435,1615",
            "1530,1440,1620",
            "1535,1445,1625",
        ]
        for line in active_packets:
            mock_serial.put_line(line)

        time.sleep(0.3)
        saved_count = collector.stop_recording()
        assert saved_count == 4

        # Step 3: Send samples after recording stopped
        for line in ["2000,2100,2200", "2010,2110,2210"]:
            mock_serial.put_line(line)

        time.sleep(0.2)
        collector.stop()

        # Step 4: Verify CSV contents
        with open(csv_path, mode="r", encoding="utf-8") as f:
            rows = list(csv.reader(f))
            assert len(rows) == 5  # 1 header + 4 recorded samples
            assert rows[0] == CSV_HEADER_3_SENSORS
            expected_sensor_triples = [
                ["1520", "1430", "1610"],
                ["1525", "1435", "1615"],
                ["1530", "1440", "1620"],
                ["1535", "1445", "1625"],
            ]
            for r in rows[1:]:
                assert r[1] == "P01"
                assert r[2] == "S01"
                assert r[3] == "Hello"
                assert r[4] == "1"
                assert r[5:8] in expected_sensor_triples


def test_collector_ignores_malformed_and_wrong_length_lines_during_recording():
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "training_data_3sensors.csv"
        mock_serial = MockSerial()

        collector = BluetoothDataCollector(
            port="MOCK_PORT", csv_path=csv_path, serial_instance=mock_serial
        )
        collector.start()

        collector.start_recording(
            user_id="P02", session_id="S01", sign_label="Yes", repetition=1
        )

        mock_serial.put_line("1500,1400,1300")
        mock_serial.put_line("1500")                  # 1 sensor (wrong length)
        mock_serial.put_line("1500,1400")             # 2 sensors (wrong length)
        mock_serial.put_line("1500,1400,1300,1200")   # 4 sensors (wrong length)
        mock_serial.put_line("1500,,1300")            # incomplete token
        mock_serial.put_line("corrupt_line")
        mock_serial.put_line("")
        mock_serial.put_line("   ")
        mock_serial.put_line("1510,1410,1310")

        time.sleep(0.3)
        saved_count = collector.stop_recording()
        collector.stop()

        assert saved_count == 2
        with open(csv_path, mode="r", encoding="utf-8") as f:
            rows = list(csv.reader(f))
            assert len(rows) == 3  # header + 2 valid rows
            assert rows[1][5:8] == ["1500", "1400", "1300"]
            assert rows[2][5:8] == ["1510", "1410", "1310"]


def test_collector_multiple_repetitions_append_correctly():
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "training_data_3sensors.csv"
        mock_serial = MockSerial()

        collector = BluetoothDataCollector(
            port="MOCK_PORT", csv_path=csv_path, serial_instance=mock_serial
        )
        collector.start()

        # Repetition 1
        collector.start_recording("P01", "S01", "Me", 1)
        mock_serial.put_line("1200,1300,1400")
        mock_serial.put_line("1205,1305,1405")
        time.sleep(0.2)
        assert collector.stop_recording() == 2

        # Repetition 2
        collector.start_recording("P01", "S01", "Me", 2)
        mock_serial.put_line("1210,1310,1410")
        mock_serial.put_line("1215,1315,1415")
        mock_serial.put_line("1220,1320,1420")
        time.sleep(0.2)
        assert collector.stop_recording() == 3

        collector.stop()

        with open(csv_path, mode="r", encoding="utf-8") as f:
            rows = list(csv.reader(f))
            assert len(rows) == 6  # header + 2 + 3 rows
            reps = [r[4] for r in rows[1:]]
            assert reps == ["1", "1", "2", "2", "2"]
            assert [r[5:8] for r in rows[1:]] == [
                ["1200", "1300", "1400"],
                ["1205", "1305", "1405"],
                ["1210", "1310", "1410"],
                ["1215", "1315", "1415"],
                ["1220", "1320", "1420"],
            ]


def test_collector_redirects_away_from_incompatible_csv():
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "training_data_3sensors.csv"
        original_rows = [
            CSV_HEADER_5_SENSORS,
            ["2026-10-17T12:00:00", "P01", "S01", "Help", "1", "1", "2", "3", "4", "5"],
        ]
        with open(csv_path, mode="w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(original_rows)

        mock_serial = MockSerial()
        collector = BluetoothDataCollector(
            port="MOCK_PORT", csv_path=csv_path, serial_instance=mock_serial
        )
        collector.start()
        collector.start_recording("P01", "S01", "Help", 1)
        mock_serial.put_line("1520,1430,1610")
        time.sleep(0.2)
        saved_count = collector.stop_recording()
        collector.stop()

        assert saved_count == 1
        assert collector.csv_path != csv_path

        # Original incompatible file is untouched
        with open(csv_path, mode="r", encoding="utf-8") as f:
            assert list(csv.reader(f)) == original_rows

        # New data was recorded into the safe alternative file
        with open(collector.csv_path, mode="r", encoding="utf-8") as f:
            alt_rows = list(csv.reader(f))
            assert len(alt_rows) == 2
            assert alt_rows[0] == CSV_HEADER_3_SENSORS
            assert alt_rows[1][5:8] == ["1520", "1430", "1610"]

