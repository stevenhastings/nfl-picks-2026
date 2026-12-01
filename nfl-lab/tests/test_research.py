from datetime import UTC, datetime, timedelta

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")

from nfl_lab.research.experiments import paired_interval, training_rows, validate_panel
from nfl_lab.hypotheses import testing_entries as parse_testing_entries
from nfl_lab.research.ledger import append_rejections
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
        "| H-02 | Add rest | Look at Thursday games |\n## RETIRED\n| H-99 | Dropped | Evidence |\n",
        encoding="utf-8",
    )
    assert parse_testing_entries(ledger) == {
        "H-01": ("Home field is under 3 points", "Tune Elo"), "H-02": ("Add rest", "Look at Thursday games"),
    }

def test_injury_sensitivity_uses_last_dated_revision_when_estimate_is_excluded():
    earlier = FREEZE - timedelta(days=2)
    common = {"player_id": "one", "player_name": None, "position": "QB", "run_id": "r",
              "practice_status": None, "collected_at": earlier}
    rows = [
        {**common, "available": earlier, "report_status": None, "as_of_method": "report_date"},
        {**common, "available": FREEZE-timedelta(seconds=1), "report_status": "Out", "as_of_method": "estimated"},
    ]
    assert injured_units(rows, FREEZE) == (1, 0, 0)
    assert injured_units(rows, FREEZE, include_estimated=False) == (0, 0, 0)


def test_rejected_candidates_append_only_to_retired_section(tmp_path):
    ledger = tmp_path / "knowledge_ledger.md"
    original = "# Ledger\n## TESTING\n| H-01 | Working | Method |\n\n## RETIRED beliefs\n| ID | Belief | Reason | Evidence | Date |\n\n## Team notes\nNotes\n"
    ledger.write_text(original, encoding="utf-8")
    outcomes = {"candidate": {"verdict": "rejected", "qualifying_seasons": []},
                "weather": {"verdict": "unassessable"}}
    results = pd.DataFrame([
        {"season": "all", "model": "candidate", "games": 12, "brier_vs_market": .02, "log_loss_vs_market": .03}
    ])
    append_rejections(ledger, "run123", outcomes, results)
    actual = ledger.read_text(encoding="utf-8")
    append_rejections(ledger, "run123", outcomes, results)
    assert actual == ledger.read_text(encoding="utf-8")
    assert actual.split("## RETIRED")[0] == original.split("## RETIRED")[0]
    assert actual.split("## Team notes")[1] == original.split("## Team notes")[1]
    assert "Δ Brier +0.02000" in actual and "weather" not in actual
