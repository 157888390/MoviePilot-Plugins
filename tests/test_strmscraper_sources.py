"""Embedded StrmScraper host-source fallback tests; run with the standard-library unittest runner."""
from pathlib import Path
import os
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET


import test_strmscraper_completion as integration
PLUGIN = types.SimpleNamespace(HostEnricher=integration.Engine.process.__globals__["HostEnricher"],
                               NfoDocument=integration.Doc)
HostEnricher = PLUGIN.HostEnricher
NfoDocument = PLUGIN.NfoDocument
GLOBALS = HostEnricher.__init__.__globals__
MediaInfo = GLOBALS["MediaInfo"]
MediaSource = GLOBALS["MediaSource"]
MediaType = GLOBALS["MediaType"]


class Provider:
    def __init__(self, source, candidate=None, xml=None, error=None):
        self.auxiliary_media_source = MediaSource(source)
        self.candidate = candidate
        self.xml = xml
        self.error = error
        self.requests = []
        self.render_requests = []

    def get_media_auxiliary_info(self, **kwargs):
        self.requests.append(kwargs)
        if self.error:
            raise self.error
        return [self.candidate] if self.candidate else []

    def metadata_nfo(self, **kwargs):
        self.render_requests.append(kwargs)
        return self.xml


def candidate(source="douban", **values):
    fields = {"type": MediaType.MOVIE, "title": "Interstellar", "year": "2014",
              "media_source": MediaSource(source), "media_id": "1889243"}
    fields.update(values)
    return MediaInfo(**fields)


class HostSourceTests(unittest.TestCase):
    def setUp(self):
        self.identity = {"title": "Interstellar", "year": "2014", "tmdb_id": 157336,
                         "source_ids": {"themoviedb": "157336"}}
        self.primary = Mock(available=True)
        self.primary.enrich.return_value = ({"title": "Primary title"}, 157336)

    def enrich(self, providers, missing=None, identity=None, kind="movie"):
        return HostEnricher(primary=self.primary, providers=lambda: providers).enrich_fields(
            kind, self.identity if identity is None else identity,
            ["title", "plot", "mpaa"] if missing is None else missing)

    def test_secondary_fills_only_primary_gaps_and_tracks_provenance(self):
        provider = Provider("douban", candidate(overview="Secondary plot", content_rating="PG-13"))
        result = self.enrich([provider])
        self.assertEqual(result.updates, {"title": "Primary title", "plot": "Secondary plot", "mpaa": "PG-13"})
        self.assertEqual(result.field_sources, {"title": "themoviedb", "plot": "douban", "mpaa": "douban"})
        self.assertEqual(result.unresolved, [])
        self.assertEqual(result.tmdb_id, 157336)

    def test_third_source_fills_remaining_fields_in_order(self):
        first = Provider("douban", candidate(overview="First plot"))
        second = Provider("imdb", candidate("imdb", overview="Other plot", content_rating="PG-13"))
        result = self.enrich([first, second])
        self.assertEqual(result.updates["plot"], "First plot")
        self.assertEqual(result.field_sources["mpaa"], "imdb")

    def test_source_failure_does_not_prevent_next_source(self):
        broken = Provider("douban", error=TimeoutError("controlled timeout"))
        good = Provider("imdb", candidate("imdb", overview="Recovered"))
        self.assertEqual(self.enrich([broken, good], ["plot"]).updates, {"plot": "Recovered"})

    def test_stops_when_requested_fields_are_complete(self):
        provider = Provider("douban", candidate())
        result = self.enrich([provider], ["title"])
        self.assertEqual(result.unresolved, [])
        self.assertEqual(provider.requests, [])

    def test_no_missing_fields_means_no_queries(self):
        provider = Provider("douban", candidate())
        self.enrich([provider], [])
        self.primary.enrich.assert_not_called()
        self.assertEqual(provider.requests, [])

    def test_conflicting_cross_source_id_is_rejected(self):
        provider = Provider("douban", candidate(tmdb_id=999, overview="Wrong"))
        self.assertEqual(self.enrich([provider], ["plot"]).unresolved, ["plot"])

    def test_matching_id_allows_translated_title_without_year(self):
        provider = Provider("douban", candidate(title="星际穿越", year=None, tmdb_id=157336, overview="中文简介"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {"plot": "中文简介"})

    def test_same_title_different_year_is_rejected(self):
        provider = Provider("douban", candidate(year="2020", overview="Remake"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {})

    def test_title_alone_without_year_or_shared_id_is_insufficient(self):
        provider = Provider("douban", candidate(year=None, overview="Uncertain"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {})

    def test_original_title_alias_and_year_can_match(self):
        provider = Provider("douban", candidate(title="星际穿越", original_title="Interstellar", overview="中文简介"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {"plot": "中文简介"})

    def test_wrong_media_type_is_rejected(self):
        provider = Provider("douban", candidate(type=MediaType.TV, overview="Show plot"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {})

    def test_unexpected_provider_source_is_rejected(self):
        provider = Provider("douban", candidate("imdb", overview="Wrong source"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {})

    def test_provider_receives_its_own_native_id_not_tmdb_id(self):
        identity = {**self.identity, "source_ids": {"themoviedb": "157336", "douban": "1889243"}}
        provider = Provider("douban", candidate(overview="Matched"))
        self.enrich([provider], ["plot"], identity)
        lookup = provider.requests[0]["mediainfo"]
        self.assertEqual(lookup.media_source, MediaSource.Douban)
        self.assertEqual(lookup.media_id, "1889243")
        self.assertEqual(str(lookup.tmdb_id), "157336")

    def test_blank_primary_value_does_not_block_secondary(self):
        self.primary.enrich.return_value = ({"plot": "Unknown"}, 157336)
        provider = Provider("douban", candidate(overview="Useful plot"))
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {"plot": "Useful plot"})

    def test_host_nfo_projection_provides_genres_and_cast(self):
        provider = Provider("douban", candidate(),
                            "<movie><genre>Drama</genre><actor><name>A</name><role>Lead</role></actor></movie>")
        result = self.enrich([provider], ["genre", "actor"])
        self.assertEqual(result.updates, {"genre": ["Drama"], "actor": [{"name": "A", "role": "Lead"}]})
        self.assertEqual(provider.render_requests[0]["mediainfo"].scrape_source, "douban")
        self.assertFalse(hasattr(provider.candidate, "scrape_source") and provider.candidate.scrape_source)

    def test_episode_never_uses_show_overview_or_runtime(self):
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("douban", candidate(type=MediaType.TV, title="Show", year="2008", overview="Show plot", runtime=45),
                            "<tvshow><plot>Show plot</plot><runtime>45</runtime></tvshow>")
        identity = {"showtitle": "Show", "season": "2", "episode": "1", "show": {"title": "Show", "year": "2008"}}
        result = self.enrich([provider], ["plot", "runtime", "showtitle"], identity, "episode")
        self.assertEqual(result.updates, {"showtitle": "Show"})
        self.assertEqual(result.unresolved, ["plot", "runtime"])

    def test_season_response_is_skipped_without_warning_and_next_source_supplies_plot(self):
        self.primary.enrich.return_value = ({}, None)
        season = Provider("douban", candidate(type=MediaType.TV, title="Show", year="2008"),
                          "<season><plot>Season plot</plot><seasonnumber>2</seasonnumber></season>")
        episode = Provider("imdb", candidate("imdb", type=MediaType.TV, title="Show", year="2008"),
                           "<episodedetails><season>2</season><episode>1</episode><plot>Episode plot</plot></episodedetails>")
        identity = {"showtitle": "Show", "season": "2", "episode": "1", "show": {"title": "Show", "year": "2008"}}
        with patch.object(GLOBALS["logger"], "warn") as warn:
            result = self.enrich([season, episode], ["plot"], identity, "episode")
        self.assertEqual(result.updates, {"plot": "Episode plot"})
        self.assertEqual(result.field_sources, {"plot": "imdb"})
        warn.assert_not_called()

    def test_generic_episode_wrapper_cannot_use_show_synopsis(self):
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("imdb", candidate("imdb", type=MediaType.TV, title="Show", year="2008", overview="Show plot"),
                            "<episodedetails><season>2</season><episode>1</episode><plot> Show   plot </plot></episodedetails>")
        identity = {"showtitle": "Show", "season": "2", "episode": "1", "show": {"title": "Show", "year": "2008"}}
        self.assertEqual(self.enrich([provider], ["plot"], identity, "episode").unresolved, ["plot"])

    def test_synopsis_request_stops_after_primary_and_ignores_optional_gaps(self):
        self.primary.enrich.return_value = ({"plot": "Real episode synopsis"}, None)
        provider = Provider("douban", candidate())
        result = self.enrich([provider], ["plot"])
        self.assertEqual(result.updates, {"plot": "Real episode synopsis"})
        self.assertEqual(provider.requests, [])

    def test_exact_episode_xml_is_accepted_including_specials(self):
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("imdb", candidate("imdb", type=MediaType.TV, title="Show", year="2008"),
                            "<episodedetails><season>0</season><episode>1</episode><plot>Special plot</plot></episodedetails>")
        identity = {"showtitle": "Show", "season": "0", "episode": "1", "show": {"title": "Show", "year": "2008"}}
        self.assertEqual(self.enrich([provider], ["plot"], identity, "episode").updates, {"plot": "Special plot"})
        self.assertEqual(provider.render_requests[0]["season"], 0)

    def test_wrong_episode_xml_is_rejected(self):
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("imdb", candidate("imdb", type=MediaType.TV, title="Show", year="2008"),
                            "<episodedetails><season>2</season><episode>2</episode><plot>Wrong</plot></episodedetails>")
        identity = {"showtitle": "Show", "season": "2", "episode": "1", "show": {"title": "Show", "year": "2008"}}
        self.assertEqual(self.enrich([provider], ["plot"], identity, "episode").updates, {})

    def test_no_primary_source_can_still_use_host_provider(self):
        self.primary.available = False
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("douban", candidate(overview="Fallback plot"))
        enricher = HostEnricher(primary=self.primary, providers=lambda: [provider])
        self.assertTrue(enricher.available)
        self.assertEqual(enricher.enrich("movie", self.identity, ["plot"]), ({"plot": "Fallback plot"}, None))

    def test_enabled_sources_follow_host_configuration(self):
        a, b, disabled = Provider("douban"), Provider("imdb"), Provider("bangumi")
        manager = Mock()
        manager.get_running_modules.return_value = [a, disabled, b]
        with patch.dict(GLOBALS, {"settings": types.SimpleNamespace(SEARCH_SOURCE="imdb,douban"),
                                  "ModuleManager": lambda: manager}):
            self.assertEqual(GLOBALS["get_host_providers"](), [b, a])

    def test_repeated_provider_is_queried_once(self):
        provider = Provider("douban", candidate())
        self.enrich([provider, provider], ["plot"])
        self.assertEqual(len(provider.requests), 1)

    def test_primary_failure_and_all_empty_sources_leave_unresolved(self):
        self.primary.enrich.return_value = ({}, None)
        self.assertEqual(self.enrich([Provider("douban", candidate())], ["plot"]).unresolved, ["plot"])

    def test_placeholder_write_is_replaced_and_second_pass_is_stable(self):
        provider = Provider("douban", candidate(overview="Useful plot"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "movie.nfo"
            path.write_text('<movie><title>Interstellar</title><year>2014</year><plot>Unknown</plot></movie>', encoding="utf-8")
            doc = NfoDocument(path)
            result = self.enrich([provider], ["plot"])
            doc.apply(result.updates, backup=True)
            self.assertEqual(ET.parse(path).findtext("plot"), "Useful plot")
            self.assertEqual(len(ET.parse(path).findall("plot")), 1)
            self.assertEqual(NfoDocument(path).apply(result.updates, backup=False), (0, ""))

    def test_malformed_source_xml_does_not_abort_next_provider(self):
        bad = Provider("douban", candidate(), "<movie>")
        good = Provider("imdb", candidate("imdb", overview="Recovered"))
        self.assertEqual(self.enrich([bad, good], ["plot"]).updates, {"plot": "Recovered"})

    def test_namespaced_host_xml_can_supply_fields(self):
        provider = Provider("douban", candidate(), '<movie xmlns="urn:kodi"><plot>Namespaced plot</plot></movie>')
        self.assertEqual(self.enrich([provider], ["plot"]).updates, {"plot": "Namespaced plot"})

    def test_engine_process_applies_fallback_and_keeps_existing_title(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "movie.nfo"
            path.write_text('<movie><title>Custom</title><year>2014</year><uniqueid type="tmdb">157336</uniqueid></movie>', encoding="utf-8")
            provider = Provider("douban", candidate(tmdb_id=157336, overview="Fallback plot"))
            self.primary.enrich.return_value = ({}, 157336)
            store = {}
            engine = integration.Engine(store.get, lambda key, value: store.__setitem__(key, value),
                                        enricher=HostEnricher(primary=self.primary, providers=lambda: [provider]))
            result = engine.process(path)
            self.assertEqual(result["sources"].get("plot"), "douban")
            self.assertEqual(NfoDocument(path).identity()["title"], "Custom")
            self.assertEqual(NfoDocument(path).values()["plot"], "Fallback plot")

    def test_preexisting_valid_duplicate_is_never_overwritten(self):
        doc = NfoDocument.from_xml("<movie><plot>Unknown</plot><plot>User supplied plot</plot></movie>")
        self.assertEqual(doc.values()["plot"], "User supplied plot")
        self.assertNotIn("plot", doc.missing_fields())

    def test_invalid_season_is_not_used_for_host_lookup(self):
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("imdb", candidate("imdb", type=MediaType.TV, title="Show", year="2008"))
        identity = {"showtitle": "Show", "season": "invalid", "episode": "1", "show": {"title": "Show", "year": "2008"}}
        self.assertEqual(self.enrich([provider], ["plot"], identity, "episode").updates, {})

    def test_conflicting_episode_id_from_rendered_nfo_is_rejected(self):
        self.primary.enrich.return_value = ({}, None)
        provider = Provider("imdb", candidate("imdb", type=MediaType.TV, title="Show", year="2008"),
                            '<episodedetails><season>2</season><episode>1</episode><uniqueid type="tmdb">999</uniqueid><plot>Wrong ID</plot></episodedetails>')
        identity = {"showtitle": "Show", "season": "2", "episode": "1", "tmdb_id": 62085,
                    "show": {"title": "Show", "year": "2008"}}
        self.assertEqual(self.enrich([provider], ["plot"], identity, "episode").updates, {})

    def test_parent_show_identity_keeps_episode_id_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Season 2").mkdir()
            (root / "tvshow.nfo").write_text('<tvshow><title>Show</title><year>2008</year><uniqueid type="tmdb">1396</uniqueid></tvshow>')
            episode = root / "Season 2" / "episode.nfo"
            episode.write_text('<episodedetails><season>2</season><episode>1</episode><uniqueid type="tmdb">62085</uniqueid></episodedetails>')
            identity = NfoDocument(episode).identity()
            self.assertEqual(identity["tmdb_id"], 62085)
            self.assertEqual(identity["show"]["tmdb_id"], 1396)
            seed = HostEnricher._seed("episode", identity, 62085)
            self.assertEqual(str(seed.tmdb_id), "1396")


if __name__ == "__main__":
    unittest.main(verbosity=2)
