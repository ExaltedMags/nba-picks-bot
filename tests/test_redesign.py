"""Sheet parsing, tier rules, title counts and the redesigned email."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import render_report
import scrape_picks
import summarize

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return json.load(fh)


def raw_pick(selection, tier="lean", **kw):
    base = dict(game="Heat vs 76ers", game_key="76ers|Heat", selection=selection, market="other",
                odds=None, units=None, book=None, line_note=None, tier=tier, headline=False,
                stated_bet=False, condition=None, reasoning="A real reason.", sheet_index=None)
    base.update(kw)
    return base


class SheetParsingTests(unittest.TestCase):
    def test_nov25_wordpress_sheet_parses_all_six_plays(self):
        html = fixture("gbs_sheet_2026-11-25.json")[0]["content"]["rendered"]
        plays = scrape_picks.parse_sheet_html(html)
        self.assertEqual(len(plays), 6)
        self.assertEqual(plays[0], {"selection": "Davion Mitchell Over 14.5 Points", "units": 0.6,
                                    "odds": "-105", "book": "Fanatics", "parlay": False})
        self.assertEqual(plays[2]["selection"], "Parlay: Kevin Durant Over 19.5 Points + Rockets ML")
        self.assertTrue(plays[2]["parlay"])
        self.assertEqual(plays[3]["odds"], "+106")
        self.assertEqual(plays[5]["selection"], "Mikel Brown Jr. Over 14.5 Points")

    def test_legend_hashtags_and_promos_are_not_plays(self):
        for line in ("#RideoftheDay at the bottom of the page",
                     "✅ = Win | ❌ = Loss | \U0001f17f️ = Push/Void",
                     "Sign up for Sleeper and use code GUYBOSTON"):
            self.assertIsNone(scrape_picks.parse_sheet_line(line), line)

    def test_line_variants(self):
        p = scrape_picks.parse_sheet_line("Heat ML (1 unit, −110 DraftKings)❌")
        self.assertEqual((p["selection"], p["units"], p["odds"], p["book"]), ("Heat ML", 1.0, "-110", "DraftKings"))
        p = scrape_picks.parse_sheet_line(
            "VJ Edgecombe Over 4.5 Assists (0.5 units, -111 NoVig) Reason(s) why I played this: "
            "https://www.instagram.com/p/abc/")
        self.assertEqual((p["selection"], p["units"], p["odds"], p["book"]),
                         ("VJ Edgecombe Over 4.5 Assists", 0.5, "-111", "NoVig"))
        p = scrape_picks.parse_sheet_line("Spurs -2.5")
        self.assertEqual((p["selection"], p["units"], p["odds"]), ("Spurs -2.5", None, None))

    def test_wordpress_api_url_uses_post_slug(self):
        self.assertEqual(
            scrape_picks._wp_api_url("https://guybostonsports.com/nba-picks-today-11-25-2026/"),
            "https://guybostonsports.com/wp-json/wp/v2/posts?slug=nba-picks-today-11-25-2026&_fields=title,content",
        )

    def test_fetch_prefers_wordpress_and_numbers_lines_for_the_model(self):
        posts = fixture("gbs_sheet_2026-11-25.json")
        resp = SimpleNamespace(status_code=200, json=lambda: posts)
        with patch.object(scrape_picks.requests, "get", return_value=resp), patch.object(
            scrape_picks, "scrape_picks_page"
        ) as jina:
            sheet = scrape_picks.fetch_picks_sheet("https://guybostonsports.com/x/")
        jina.assert_not_called()
        self.assertEqual(sheet["source"], "wordpress")
        self.assertEqual(len(sheet["plays"]), 6)
        self.assertTrue(sheet["text"].startswith("[0] Davion Mitchell Over 14.5 Points (0.6 units, -105, Fanatics)"))

    def test_fetch_falls_back_to_jina_when_wordpress_fails(self):
        resp = SimpleNamespace(status_code=500, json=lambda: [])
        jina_text = "Plays:\n* Heat ML (0.5 units, +120 FanDuel)\n* Nav link"
        with patch.object(scrape_picks.requests, "get", return_value=resp), patch.object(
            scrape_picks.time, "sleep"
        ), patch.object(scrape_picks, "scrape_picks_page", return_value=jina_text):
            sheet = scrape_picks.fetch_picks_sheet("https://guybostonsports.com/x/")
        self.assertEqual(sheet["source"], "jina")
        self.assertEqual([p["selection"] for p in sheet["plays"]], ["Heat ML"])

    def test_sheet_without_plays_yet_is_reported_empty(self):
        resp = SimpleNamespace(status_code=200, json=lambda: [{"content": {"rendered": "<p>Plays soon</p>"}}])
        with patch.object(scrape_picks.requests, "get", return_value=resp):
            sheet = scrape_picks.fetch_picks_sheet("https://guybostonsports.com/x/")
        self.assertEqual((sheet["plays"], sheet["text"], sheet["source"]), ([], None, "wordpress"))


class HeadlineCountTests(unittest.TestCase):
    def test_titles(self):
        cases = {
            "My 3 Best NBA Player Prop Bets Today 25th November": 3,
            "Top 5 NBA Picks Tonight": 5,
            "My three best bets for Friday": 3,
            "NBA Picks Today 11/25/2026 | NBA Best Bets, Predictions": None,
            "Best Bets Wednesday November 25 2026": None,
        }
        for title, expected in cases.items():
            self.assertEqual(summarize.headline_count(title), expected, title)


class TierRuleTests(unittest.TestCase):
    sheet = [
        {"selection": "Davion Mitchell Over 14.5 Points", "units": 0.6, "odds": "-105", "book": "Fanatics", "parlay": False},
        {"selection": "Jalen Brunson Over 24.5 Points", "units": 0.5, "odds": "-138", "book": "NoVig", "parlay": False},
    ]

    def test_sheet_is_final(self):
        picks = [
            raw_pick("Davian Mitchel Over 14.5 Points", tier="lean", sheet_index=0),
            raw_pick("Heat ML", tier="play"),
            raw_pick("Over 238.5", tier="watch"),
        ]
        out = summarize.apply_tier_rules(picks, self.sheet)
        by_sel = {p["selection"]: p for p in out}
        mitchell = by_sel["Davion Mitchell Over 14.5 Points"]  # sheet spelling wins
        self.assertEqual((mitchell["tier"], mitchell["origin"], mitchell["units"], mitchell["odds"], mitchell["book"]),
                         ("play", "sheet", 0.6, "-105", "Fanatics"))
        self.assertEqual(by_sel["Heat ML"]["tier"], "lean")  # a "play" not on the sheet
        self.assertEqual(by_sel["Over 238.5"]["tier"], "watch")
        brunson = by_sel["Jalen Brunson Over 24.5 Points"]  # missed by the model, still shown
        self.assertEqual((brunson["tier"], brunson["origin"], brunson["game"]), ("play", "sheet-only", "Other picks"))
        self.assertEqual([p["selection"] for p in out][:2],
                         ["Davion Mitchell Over 14.5 Points", "Jalen Brunson Over 24.5 Points"])

    def test_sheet_match_by_name_and_one_entry_per_line(self):
        picks = [
            raw_pick("Jalen Brunson Over 24.5 Points", tier="watch", reasoning=None),
            raw_pick("Jalen Brunson over 24.5 points", tier="lean", sheet_index=1),
        ]
        out = summarize.apply_tier_rules(picks, self.sheet)
        brunson = [p for p in out if "Brunson" in p["selection"]]
        self.assertEqual(len(brunson), 1)
        self.assertEqual(brunson[0]["origin"], "sheet-only")  # no reasoning given in the video

    def test_without_sheet_headline_and_stated_bets_are_plays(self):
        picks = [
            raw_pick("Kyle Kuzma Over 2.5 Assists", tier="lean", headline=True),
            raw_pick("Heat ML", tier="watch", stated_bet=True),
            raw_pick("Over 238.5", tier="lean"),
        ]
        out = {p["selection"]: p for p in summarize.apply_tier_rules(picks)}
        self.assertEqual((out["Kyle Kuzma Over 2.5 Assists"]["tier"], out["Kyle Kuzma Over 2.5 Assists"]["origin"]), ("play", "best"))
        self.assertEqual((out["Heat ML"]["tier"], out["Heat ML"]["origin"]), ("play", "stated"))
        self.assertEqual(out["Over 238.5"]["tier"], "lean")

    def test_duplicate_keeps_stronger_tier(self):
        picks = [raw_pick("Over 238.5", tier="watch"), raw_pick("Over 238.5", tier="lean")]
        out = summarize.apply_tier_rules(picks)
        self.assertEqual([p["tier"] for p in out], ["lean"])

    def test_one_name_per_game(self):
        picks = [raw_pick("Heat ML", game="Heat vs 76ers"), raw_pick("Over 238.5", game="76ers vs Heat")]
        self.assertEqual({p["game"] for p in summarize.apply_tier_rules(picks)}, {"Heat vs 76ers"})

    def test_game_key_is_order_independent(self):
        self.assertEqual(summarize._game("Heat", "76ers")[1], summarize._game("76ers", "Heat")[1])
        self.assertEqual(summarize._game("Unknown", "Unknown"), ("Other picks", "~other"))


def model_pick(selection, headline=False, tier="lean"):
    return {"team_a": "Bucks", "team_b": "Nets", "market": "player_prop", "selection": selection,
            "odds": None, "units": None, "book": None, "line_note": None, "tier": tier,
            "headline": headline, "stated_bet": False, "condition": None,
            "reasoning": "Reason.", "sheet_index": None}


def response(picks):
    return SimpleNamespace(text=json.dumps({"no_picks_stated": False, "picks": picks}))


class HeadlineRetryTests(unittest.TestCase):
    title = "My 3 Best NBA Player Prop Bets Today"

    def run_with(self, responses):
        client = Mock()
        client.models.generate_content.side_effect = responses
        with patch.object(summarize.genai, "Client", return_value=client), patch.object(summarize.time, "sleep"):
            result = summarize.summarize_with_gemini("transcript", None, "Daft", self.title)
        return result, client

    def test_wrong_headline_count_is_asked_once_more(self):
        two = [model_pick("A", True), model_pick("B", True), model_pick("C")]
        three = [model_pick("A", True), model_pick("B", True), model_pick("C", True)]
        result, client = self.run_with([response(two), response(three)])
        self.assertEqual(client.models.generate_content.call_count, 2)
        self.assertIn("Mark exactly 3", client.models.generate_content.call_args.kwargs["contents"])
        self.assertEqual(sum(p["tier"] == "play" for p in result["picks"]), 3)
        self.assertIsNone(result["note"])
        self.assertEqual(result["headline_expected"], 3)

    def test_still_wrong_after_retry_is_sent_with_a_note(self):
        two = [model_pick("A", True), model_pick("B", True)]
        result, client = self.run_with([response(two), response(two)])
        self.assertEqual(client.models.generate_content.call_count, 2)
        self.assertEqual(result["note"], "The title promises 3 best bets; 2 could be identified.")

    def test_title_count_is_in_the_request(self):
        three = [model_pick(x, True) for x in "ABC"]
        _, client = self.run_with([response(three)])
        self.assertIn("The title promises 3 headline bets", client.models.generate_content.call_args.kwargs["contents"])


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture("report_2026-11-25.json")
        self.results = self.data["results"]

    def test_subject_counts(self):
        self.assertEqual(render_report.build_subject(self.results, "Nov 25"), "NBA picks, Nov 25: 9 plays, 22 leans")

    def test_html_puts_plays_first_and_labels_every_tier(self):
        html = render_report.render_html(self.results, [("X", "No fresh video found for today.")],
                                         self.data["date_str"], self.data["ts_str"])
        self.assertLess(html.index("Tonight’s plays"), html.index("Guy Boston Sports"))
        for label in ("Plays · 6", "Leans · 11", "Watching · 7", "Plays · 3",
                      "One of the 3 best bets in the title", "On the final sheet",
                      "Open final sheet", "Not included today", "−105"):
            self.assertIn(label, html)
        # Gmail strips <style>; everything must be inline.
        self.assertNotIn("<style", html)
        # The old low-contrast grey is only ever a border, never text.
        self.assertNotIn("color:#94a3b8", html)

    def test_text_matches_html_order(self):
        text = render_report.render_text(self.results, None, self.data["date_str"], self.data["ts_str"])
        self.assertLess(text.index("TONIGHT'S PLAYS (9)"), text.index("GUY BOSTON SPORTS"))
        self.assertIn("LEANS (11)", text)
        self.assertIn("Only if Wembanyama plays", text)

    def test_user_text_is_escaped(self):
        result = dict(self.results[1])
        result["summary"] = dict(result["summary"], picks=[dict(result["summary"]["picks"][0], selection="<b>x</b>")])
        html = render_report.render_html([result], None, "d", "t")
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)
        self.assertNotIn("<b>x</b>", html)

    def test_cross_game_parlay_is_labelled_multiple_games(self):
        pick = {"game": "Other picks", "game_key": "~other", "market": "parlay", "selection": "Parlay: A + B",
                "tier": "play", "origin": "sheet", "odds": "-102", "units": 0.5}
        result = {"channel_name": "GBS", "video": {"title": "T", "url": "https://y"}, "summary": {"picks": [pick]}}
        html = render_report.render_html([result], None, "d", "t")
        self.assertIn("Multiple games", html)
        self.assertNotIn("Other picks", html)

    def test_no_plays_and_unposted_sheet(self):
        result = {"channel_name": "GBS", "video": {"title": "T", "url": "https://y"},
                  "picks_url": "https://s", "sheet": {"url": "https://s", "plays": []},
                  "summary": {"picks": [], "no_picks": True}}
        html = render_report.render_html([result], None, "d", "t")
        self.assertIn("No committed plays tonight", html)
        self.assertIn("The final sheet listed no plays when this ran.", html)
        self.assertIn(render_report.NO_PICKS_MESSAGE, html)
        self.assertEqual(render_report.build_subject([result], "Nov 25"), "NBA picks, Nov 25: 0 plays, 0 leans")


if __name__ == "__main__":
    unittest.main()
