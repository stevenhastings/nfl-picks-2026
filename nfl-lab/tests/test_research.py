from datetime import UTC, datetime, timedelta

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")

from nfl_lab.research.experiments import paired_interval, training_rows, validate_panel
from nfl_lab.research.ledger import _testing_entries
from nfl_lab.research.panel import injured_units

FREEZE = datetime(2024, 10, 3, tzinfo=UTC)


def test_training_rejects_future_week_and_unavailable_final():
    earlier = FREEZE - timedelta(seconds=1)
    frame = pd.DataFrame([
        (2023, 20, earlier, 1),
        (2024, 4, earlier, 0),
        (2024, 4, FREEZE, 1),
        (2024, 4, FREEZE + timedelta(seconds=1), 1),
        (2024, 5, earlier, 1),
        (2024, 6, earlier, 1),
        (2025, 1, earlier, 1),
    ], columns=["season", "week", "label_at", "target"])
    assert training_rows(frame, 2024, 5, FREEZE).index.tolist() == [0, 1]
    with pytest.raises(ValueError, match="2025 holdout is sealed"):
        validate_panel(frame)
    with pytest.raises(ValueError, match="inside 2018–2024"):
        training_rows(frame, 2025, 1, FREEZE)


def test_injury_unit_counts_use_only_latest_visible_revision():
    earlier = FREEZE - timedelta(days=1)
    common = {"player_id": "one", "player_name": None, "position": "QB", "run_id": "r",
              "practice_status": None, "collected_at": earlier}
    rows = [
        {**common, "available": earlier, "report_status": "Questionable"},
        {**common, "available": FREEZE, "report_status": "Out"},
        {**common, "player_id": "two", "position": "LB", "available": earlier,
         "practice_status": "Did Not Participate In Practice", "report_status": None},
        {**common, "player_id": "three", "position": "K", "available": earlier,
         "practice_status": "Full Participation in Practice", "report_status": None},
    ]
    assert injured_units(rows, FREEZE) == (1, 1, 0)
    assert injured_units(rows, earlier) == (None, None, None)


def test_week_block_interval_preserves_pairs():
    data = pd.DataFrame({"season": [2019, 2019, 2020], "week": [1, 2, 1], "difference": [0.02] * 3})
    assert paired_interval(data, 100, 42) == pytest.approx([0.02, 0.02])


def test_seed_parser_only_reads_testing_section(tmp_path):
    ledger = tmp_path / "knowledge_ledger.md"
    ledger.write_text(
        "# Ledger\n## PROPOSED\n- H-12 Wait\n## TESTING\n"
        "| H-01 | Home field is under 3 points | Tune Elo |\n"
        "### H-02 — Add rest\n## RETIRED\n- H-99 Dropped\n",
        encoding="utf-8",
    )
    assert _testing_entries(ledger) == {
        "H-01": ("Home field is under 3 points", "Tune Elo"), "H-02": ("Add rest", ""),
    }
