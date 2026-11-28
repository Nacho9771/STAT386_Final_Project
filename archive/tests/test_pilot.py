"""Tests for the retired access pilot."""
import unittest
from stat386_final_project.acquire import Snapshot
from archive.pilot import SearchResults, discover_candidates

class PilotTests(unittest.TestCase):
    def test_search_parser_ignores_bundles_and_decodes_names(self):
        parser = SearchResults()
        parser.feed('<a class="search_result_row" data-ds-appid="42"><span class="title">A &amp; B</span></a>'
                    '<a class="search_result_row" data-ds-appid="1,2"><span class="title">Bundle</span></a>')
        self.assertEqual(parser.records, [{"appid": 42, "name": "A & B"}])


    def test_empty_listings_fall_back_without_sampling_top_owners(self):
        class FakeClient:
            def get(self, source, url, params):
                if source == "steamspy_listing":
                    payload = {}
                elif source == "steamspy_catalog":
                    payload = {"999": {"appid": 999, "name": "Popular game"}}
                else:
                    payload = {"success": 1, "total_count": 1,
                               "results_html": '<a class="search_result_row" data-ds-appid="42"><span class="title">Test</span></a>'}
                return Snapshot(payload, "2026-11-21T00:00:00+00:00", source)
        candidates, diagnostics = discover_candidates(FakeClient(), search_pages=1)
        self.assertEqual([c["appid"] for c in candidates], [42])
        self.assertFalse(diagnostics["bulk_probe"]["used_for_sampling"])

