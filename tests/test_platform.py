import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import platform_core as platform


class ScheduleTests(unittest.TestCase):
    def test_schedule_normalizes_teams_and_kickoffs_to_utc(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schedule.csv"
            path.write_text(
                "game_id,season,game_type,week,gameday,gametime,away_team,away_score,"
                "home_team,home_score,location,stadium\n"
                "2026_01_SEA_AT_LA,2026,REG,1,2026-09-10,20:00,SEA,21,LA,17,Home,Stadium\n"
                "2026_01_SEA_AT_LA_POST,2026,POST,1,2026-09-10,20:00,SEA,21,LA,17,Home,Stadium\n",
                encoding="utf-8",
            )
            games, warnings = platform.read_schedule(path)
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["away"], "SEA")
        self.assertEqual(games[0]["home"], "LAR")
        self.assertEqual(games[0]["kickoff_utc"], "2026-09-11T00:00:00+00:00")
        self.assertFalse(warnings)

    def test_team_aliases_and_unknown_team_validation(self):
        self.assertEqual(platform.canonical_team("Seahawks"), "SEA")
        self.assertEqual(platform.canonical_team("LA"), "LAR")
        self.assertEqual(platform.canonical_team("San Francisco 49ers"), "SF")
        with self.assertRaisesRegex(ValueError, "unknown NFL team"):
            platform.canonical_team("Portland Pioneers")


class ModelTests(unittest.TestCase):
    def test_pregame_features_exclude_games_inside_24_hour_window(self):
        def game(game_id, kickoff, home, away, home_score=None, away_score=None):
            return {
                "game_id": game_id, "season": 2026, "week": 1,
                "kickoff_utc": kickoff, "home": home, "away": away, "neutral": True,
                "final_home": home_score, "final_away": away_score,
            }

        source = game("source", "2026-10-01T18:00:00+00:00", "SEA", "BUF", 40, 0)
        exactly_24h = game("target-24", "2026-10-02T18:00:00+00:00", "BUF", "SEA")
        after_24h = game("target-24h1m", "2026-10-02T18:01:00+00:00", "BUF", "SEA")
        features = platform.build_features([source, exactly_24h, after_24h])
        self.assertEqual(features["target-24"]["elo_edge"], 0.0)
        self.assertEqual(features["target-24"]["form_diff"], 0.0)
        self.assertLess(features["target-24h1m"]["form_diff"], 0.0)
        self.assertLess(features["target-24h1m"]["elo_edge"], 0.0)

    def test_metrics_and_logistic_probabilities_are_valid(self):
        rows = [([float(index % 2)], index % 2) for index in range(40)]
        model = platform._fit_logistic(rows, ["feature"])
        probability = platform.predict_probability(model, {"elo_edge": 1.0})
        self.assertGreaterEqual(probability, 0.0)
        self.assertLessEqual(probability, 1.0)
        result = platform.metrics([(0.8, 1), (0.2, 0)])
        self.assertEqual(result["accuracy"], 1.0)
        self.assertAlmostEqual(result["brier"], 0.04)


class PickImportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.connection = platform.initialize_database(self.root / "picks.sqlite")
        kickoff = datetime(2026, 12, 1, 20, 15, tzinfo=platform.EASTERN)
        self.game = {
            "game_id": "test-game", "season": 2026, "week": 15,
            "kickoff_utc": platform.iso_utc(kickoff), "kickoff_et": kickoff.isoformat(),
            "away": "SEA", "home": "BUF", "venue": "Test Field", "neutral": False,
            "final": None, "source_away": "SEA", "source_home": "BUF",
        }
        platform.sync_games(self.connection, [self.game])
        self.received = datetime(2026, 12, 1, 11, 0, tzinfo=platform.EASTERN)

    def tearDown(self):
        self.connection.close()
        self.directory.cleanup()

    def _csv(self, rows):
        path = self.root / "picks.csv"
        fields = ["game_id", "analyst", "pick", "published_at", "source_url", "source_group"]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def _row(self, **overrides):
        row = {
            "game_id": "test-game", "analyst": "Analyst One", "pick": "Seahawks, 27-21",
            "published_at": "2026-12-01T10:00:00-05:00",
            "source_url": "https://example.com/pick", "source_group": "Example outlet",
        }
        row.update(overrides)
        return row

    def test_valid_import_preserves_scores_and_creates_consensus(self):
        result = platform.import_picks(self.connection, self._csv([self._row()]), self.received)
        self.assertEqual(result["imported"], 1)
        pick = self.connection.execute("SELECT * FROM pick_revisions").fetchone()
        self.assertEqual((pick["pick_team"], pick["predicted_away"], pick["predicted_home"]), ("SEA", 27, 21))
        consensus = platform.analyst_consensus(self.connection, {
            **self.game, "kickoff_utc": self.game["kickoff_utc"],
        })
        self.assertEqual(consensus["vote_share_away"], 1.0)
        self.assertEqual(consensus["vote_share_home"], 0.0)
        self.assertEqual(consensus["groups_present"], 1)

    def test_bad_row_rejects_the_entire_batch(self):
        with self.assertRaisesRegex(ValueError, "nothing imported"):
            platform.import_picks(
                self.connection,
                self._csv([self._row(), self._row(analyst="Analyst Two", pick="Portland, 20-10")]),
                self.received,
            )
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM pick_revisions").fetchone()[0], 0)

    def test_late_import_is_rejected_and_empty_rows_are_ignored(self):
        late = datetime(2026, 12, 1, 20, 16, tzinfo=platform.EASTERN)
        with self.assertRaisesRegex(ValueError, "post-kickoff"):
            platform.import_picks(self.connection, self._csv([self._row()]), late)
        self.assertEqual(
            platform.import_picks(self.connection, self._csv([self._row(pick="")]), self.received)["imported"],
            0,
        )

    def test_reimports_append_revisions(self):
        platform.import_picks(self.connection, self._csv([self._row()]), self.received)
        platform.import_picks(
            self.connection, self._csv([self._row(pick="Bills, 24-20")]),
            datetime(2026, 12, 1, 12, 0, tzinfo=platform.EASTERN),
        )
        count = self.connection.execute("SELECT COUNT(*) FROM pick_revisions").fetchone()[0]
        self.assertEqual(count, 2)


if __name__ == "__main__":
    unittest.main()
