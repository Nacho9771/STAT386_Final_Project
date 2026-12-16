"""Content-screening and historical comparisons use synthetic fixtures only."""
from datetime import date
from pathlib import Path
from contextlib import redirect_stdout
import csv
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from stat386_final_project.acquire import AcquisitionError, Snapshot, save_json
from stat386_final_project.clean import screen_content
from archive.history import add_months, parse_monthly, post_peak, collect_history



class HistoryTests(unittest.TestCase):
    def html(self, rows):
        return ('<script>ignore()</script><table class="common-table"><tr><th>Month</th>'
                '<th>Avg. Players</th><th>Gain</th><th>% Gain</th><th>Peak Players</th></tr>'
                + ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in row) + '</tr>' for row in rows)
                + '</table>')

    def test_parser_excludes_rolling_and_current_months_and_preserves_zero(self):
        rows = parse_monthly(self.html([
            ["Last 30 Days", "99", "-", "-", "100"],
            ["November 2026", "99", "-", "-", "100"],
            ["October 2026", "0", "-", "-", "0"],
            ["September 2026", "1,234.50", "-", "-", "2,000"],
            ["August 2026", "-", "-", "-", "3"]]), as_of=date(2026, 11, 27))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["average_ccu"], None)
        self.assertEqual(rows[-1]["average_ccu"], 0)
        self.assertEqual(rows[1]["peak_ccu"], 2000)

    def test_parser_rejects_duplicates_and_inconsistent_counts(self):
        row = ["January 2026", "3", "-", "-", "2"]
        with self.assertRaises(AcquisitionError):
            parse_monthly(self.html([row]), as_of=date(2026, 11, 27))
        row[1] = "1"
        with self.assertRaises(AcquisitionError):
            parse_monthly(self.html([row, row]), as_of=date(2026, 11, 27))
        with self.assertRaises(AcquisitionError):
            parse_monthly('<html>No table</html>', as_of=date(2026, 11, 27))

    def test_calendar_months_ties_gaps_zeros_and_censoring(self):
        self.assertEqual(add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        rows = [{"appid": 1, "month": "2026-08-01", "average_ccu": 5., "peak_ccu": 10},
                {"appid": 1, "month": "2026-09-01", "average_ccu": 4., "peak_ccu": 10},
                {"appid": 1, "month": "2026-10-01", "average_ccu": 0., "peak_ccu": 0}]
        result = post_peak(rows, [1, 2], as_of=date(2026, 11, 27))
        self.assertEqual(result[0]["observed_peak_month"], "2026-08-01")
        self.assertEqual(result[0]["peak_month_ties"], 2)
        self.assertEqual(result[0]["average_ccu_ratio"], 0.8)
        self.assertEqual(result[1]["peak_ccu_ratio"], 0.)
        self.assertEqual(result[2]["status"], "not_yet_observable")
        self.assertEqual(result[5]["status"], "no_history")
        gap = post_peak(rows[:1], [1], as_of=date(2026, 11, 27))[0]
        self.assertEqual(gap["status"], "missing_month")
        self.assertIsNone(gap["average_ccu_ratio"])

    def test_all_zero_baseline_has_no_ratio_and_duplicate_keys_fail(self):
        rows = [{"appid": 1, "month": "2026-08-01", "average_ccu": 0., "peak_ccu": 0},
                {"appid": 1, "month": "2026-09-01", "average_ccu": 0., "peak_ccu": 0}]
        self.assertIsNone(post_peak(rows, [1], as_of=date(2026, 11, 27))[0]["peak_ccu_ratio"])
        with self.assertRaises(ValueError):
            post_peak(rows + rows[:1], [1], as_of=date(2026, 11, 27))

    def seed_history(self, root, appids):
        (root / 'supporting').mkdir()
        with (root / 'supporting/study_games.csv').open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=['appid'])
            writer.writeheader()
            writer.writerows({'appid': a} for a in appids)
        save_json(root / 'source_summaries/steamcharts/42.json', {
            'source': 'steamcharts_monthly', 'url': 'https://steamcharts.com/app/42',
            'params': {}, 'collected_at': '2026-11-27T12:00:00+00:00',
            'payload': {'appid': 42, 'months': [{'month': '2026-01-01', 'average_ccu': 2., 'peak_ccu': 4}]}})

    def test_failed_game_is_cached_without_losing_other_histories(self):
        html = self.html([['January 2026', '1', '-', '-', '2']])
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()):
            root = Path(temporary)
            self.seed_history(root, [1, 2, 42])
            def get(client, source, url, **kwargs):
                if source == 'history_rules':
                    raise AcquisitionError('absent robots file', http_status=404)
                if source == 'steamcharts_health':
                    return Snapshot({'html': html}, '2026-11-27T12:00:00+00:00', 'test')
                if url.endswith('/1'):
                    raise AcquisitionError('game-specific error', http_status=500)
                return Snapshot({'html': '<a href="https://store.steampowered.com/app/2/">Store</a>' + html},
                                '2026-11-27T12:00:00+00:00', 'test')
            with patch('archive.history.SteamClient.get', new=get):
                result = collect_history(root, offline=False)
            self.assertEqual(result['status_counts'], {'http_500': 1, 'observed': 2})
            self.assertEqual(result['monthly_rows'], 2)
            with patch('archive.history.SteamClient.get', side_effect=AssertionError('No new requests')):
                replay = collect_history(root, offline=False)
            self.assertEqual(replay['status_counts'], result['status_counts'])
            self.assertEqual(replay['monthly_rows'], 2)

    def test_control_failure_stops_and_preserves_partial_results(self):
        html = self.html([['January 2026', '1', '-', '-', '2']])
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()):
            root = Path(temporary)
            self.seed_history(root, [1, 2, 3, 4, 5, 42])
            calls = []
            def get(client, source, url, **kwargs):
                if source == 'history_rules':
                    raise AcquisitionError('absent robots file', http_status=404)
                if source == 'steamcharts_health':
                    calls.append(source)
                    if len(calls) == 1:
                        return Snapshot({'html': html}, '2026-11-27T12:00:00+00:00', 'test')
                raise AcquisitionError('server error', http_status=500)
            with patch('archive.history.SteamClient.get', new=get), patch('archive.history.time.monotonic', side_effect=[0, 61]):
                with self.assertRaises(AcquisitionError):
                    collect_history(root, offline=False)
            report = json.loads((root / 'archive/player_history/coverage.json').read_text(encoding='utf-8'))
            self.assertEqual(report['monthly_rows'], 1)
            self.assertEqual(report['status_counts']['http_500'], 3)
            self.assertEqual(report['status_counts']['not_collected'], 2)
            self.assertIsNotNone(report['stop_reason'])

    def test_rate_limit_stops_without_trying_another_game(self):
        html = self.html([['January 2026', '1', '-', '-', '2']])
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()):
            root = Path(temporary)
            self.seed_history(root, [1, 2, 42])
            game_requests = []
            def get(client, source, url, **kwargs):
                if source == 'history_rules':
                    raise AcquisitionError('absent robots file', http_status=404)
                if source == 'steamcharts_health':
                    return Snapshot({'html': html}, '2026-11-27T12:00:00+00:00', 'test')
                game_requests.append(url)
                raise AcquisitionError('rate limited', http_status=429)
            with patch('archive.history.SteamClient.get', new=get):
                with self.assertRaises(AcquisitionError):
                    collect_history(root, offline=False)
            self.assertEqual(len(game_requests), 1)
            report = json.loads((root / 'archive/player_history/coverage.json').read_text(encoding='utf-8'))
            self.assertEqual(report['status_counts']['http_429'], 1)
            self.assertEqual(report['status_counts']['not_collected'], 1)
            self.assertEqual(report['monthly_rows'], 1)

