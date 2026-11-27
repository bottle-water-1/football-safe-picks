"""Phase 2 checks: calibration is fitted only on out-of-sample forecasts."""

from __future__ import annotations

from dataclasses import replace

import pytest

from engine.analysis.calibration import (
    CalibrationRecord,
    CalibrationTable,
    apply_calibration,
    fit_all_calibrations,
    fit_calibration,
)
from engine.config import Config


def _records() -> list[CalibrationRecord]:
    # Validation rows are walk-forward out-of-sample: the model predicted 0.80
    # but only 60% landed, the overconfidence seen in the V1 backtest.
    rows = [
        CalibrationRecord(
            market="double_chance", selection="1X", probability=0.80,
            won=index < 24, split="validation",
        )
        for index in range(40)
    ]
    rows += [
        CalibrationRecord(
            market="double_chance", selection="1X", probability=0.80,
            won=True, split="holdout",
        )
        for _ in range(20)
    ]
    rows += [
        CalibrationRecord(
            market="double_chance", selection="1X", probability=0.80,
            won=True, split="in_sample",
        )
        for _ in range(20)
    ]
    return rows


def test_calibration_ignores_holdout_and_in_sample_rows() -> None:
    config = Config(calibration_min_n=10)
    rows = _records()
    table = fit_calibration(rows, "double_chance", config=config)
    snapshot = table.as_dict()

    assert table.n_samples == 40  # only the 40 validation forecasts
    assert table.fit_on == "walk_forward_out_of_sample"
    assert table.apply(0.80) == pytest.approx(0.60, abs=0.01)
    assert table.apply(0.80) < 0.80  # corrects overconfidence, never inflates it

    # Flipping the test/training labels cannot move a table that never used them.
    changed = [
        replace(row, won=not row.won) if row.split in {"holdout", "in_sample"} else row
        for row in rows
    ]
    assert fit_calibration(changed, "double_chance", config=config).as_dict() == snapshot

    # Changing an out-of-sample result must move the table and its version.
    oos_changed = [
        replace(row, won=not row.won) if row.split == "validation" else row
        for row in rows
    ]
    updated = fit_calibration(oos_changed, "double_chance", config=config)
    assert updated.as_dict() != snapshot
    assert updated.version != table.version
    assert fit_calibration(_records(), "double_chance", config=config).version == table.version


def test_calibration_is_monotonic_and_per_market() -> None:
    config = Config(calibration_min_n=2)
    rows = [
        CalibrationRecord(market="totals", selection="over_1.5", probability=0.70, won=False, split="validation"),
        CalibrationRecord(market="totals", selection="over_1.5", probability=0.70, won=False, split="validation"),
        CalibrationRecord(market="totals", selection="over_1.5", probability=0.90, won=True, split="validation"),
        CalibrationRecord(market="totals", selection="over_1.5", probability=0.90, won=True, split="validation"),
        CalibrationRecord(market="dnb", selection="1_DNB", probability=0.85, won=True, split="validation"),
        CalibrationRecord(market="dnb", selection="1_DNB", probability=0.85, won=True, split="validation"),
    ]
    tables = fit_all_calibrations(rows, config=config)
    assert set(tables) == {"totals", "dnb"}
    assert tables["totals"].apply(0.70) <= tables["totals"].apply(0.80) <= tables["totals"].apply(0.90)
    assert apply_calibration(0.90, tables["totals"]) == pytest.approx(tables["totals"].apply(0.90))
    assert all(isinstance(table, CalibrationTable) for table in tables.values())


def test_calibration_refuses_too_few_oos_rows() -> None:
    config = Config(calibration_min_n=10)
    rows = [
        CalibrationRecord(market="totals", selection="over_1.5", probability=0.8, won=True, split="validation")
        for _ in range(9)
    ]
    rows += [
        CalibrationRecord(market="totals", selection="over_1.5", probability=0.8, won=False, split="holdout")
        for _ in range(100)
    ]
    with pytest.raises(ValueError, match="Not enough out-of-sample"):
        fit_calibration(rows, "totals", config=config)
