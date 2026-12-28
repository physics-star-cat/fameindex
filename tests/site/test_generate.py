"""
Tests for the static site generator.

Validates that:
- Generated HTML is valid and complete
- All pages include required meta tags
- Structured data (JSON-LD) is present and valid
- No scoring data leaks into page source
"""

import json
import os
import importlib.util
from unittest.mock import patch, MagicMock

# Import site/build modules by file path to avoid collision with Python's
# built-in 'site' module.
_project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_build_dir = os.path.join(_project_root, "site", "build")

import sys

_gen_spec = importlib.util.spec_from_file_location(
    "site_build_generate", os.path.join(_build_dir, "generate.py"))
generate_mod = importlib.util.module_from_spec(_gen_spec)
sys.modules["site_build_generate"] = generate_mod
_gen_spec.loader.exec_module(generate_mod)

_schema_spec = importlib.util.spec_from_file_location(
    "site_build_schema", os.path.join(_build_dir, "schema.py"))
schema_mod = importlib.util.module_from_spec(_schema_spec)
sys.modules["site_build_schema"] = schema_mod
_schema_spec.loader.exec_module(schema_mod)

build_ranking_page = generate_mod.build_ranking_page
build_person_page = generate_mod.build_person_page
build_week_page = generate_mod.build_week_page
build_blog_page = generate_mod.build_blog_page
person_schema = schema_mod.person_schema
ranking_schema = schema_mod.ranking_schema
blog_post_schema = schema_mod.blog_post_schema


def _mock_score(person_id, name, slug, fame_score, rank, momentum=0.0,
                category="musician", week="2026-W04"):
    """Create a mock Score object."""
    person = MagicMock()
    person.name = name
    person.slug = slug
    person.category = category
    person.id = person_id

    score = MagicMock()
    score.person_id = person_id
    score.person = person
    score.fame_score = fame_score
    score.rank = rank
    score.momentum = momentum
    score.week = week
    # The template compares sentiment numerically, so it must be a real number.
    # Leaving it as a bare MagicMock raised "'>' not supported between instances
    # of 'MagicMock' and 'int'" — a fixture gap, not a template fault.
    score.sentiment = 0.0
    score.sentiment_polarity = 0.0
    score.controversy_index = 0.0
    score.dim_search = 50.0
    score.dim_news = 40.0
    score.dim_social = 30.0
    score.dim_cultural = 20.0
    score.dim_institutional = 10.0
    return score


class TestBuildRankingPage:
    @patch("site_build_generate.get_scores_for_week")
    def test_html_is_complete(self, mock_scores):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
            _mock_score(2, "Bob", "bob", 72.0, 2),
        ]
        html = build_ranking_page("2026-W04")
        assert "<!DOCTYPE html>" in html
        assert "<html" in html
        assert "</html>" in html
        assert "<head>" in html
        assert "<body" in html

    @patch("site_build_generate.get_scores_for_week")
    def test_meta_tags_present(self, mock_scores):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
        ]
        html = build_ranking_page("2026-W04")
        assert '<meta name="description"' in html
        assert '<link rel="canonical"' in html
        assert "<title>" in html

    @patch("site_build_generate.get_scores_for_week")
    def test_contains_ranking_data(self, mock_scores):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
            _mock_score(2, "Bob", "bob", 72.0, 2),
        ]
        html = build_ranking_page("2026-W04")
        assert "Alice" in html
        assert "Bob" in html
        assert "/person/alice" in html

    @patch("site_build_generate.get_scores_for_week")
    def test_structured_data_valid(self, mock_scores):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
        ]
        html = build_ranking_page("2026-W04")
        assert "application/ld+json" in html
        # Extract JSON-LD
        start = html.index('application/ld+json">') + len('application/ld+json">')
        end = html.index("</script>", start)
        data = json.loads(html[start:end])
        assert data["@type"] == "ItemList"
        assert data["numberOfItems"] == 1

    @patch("site_build_generate.get_scores_for_week")
    def test_no_scoring_leak(self, mock_scores):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
        ]
        html = build_ranking_page("2026-W04")
        # Dimension weights should never appear in output
        assert "0.30" not in html or "dim_search" not in html
        assert "DIMENSION_WEIGHTS" not in html


class TestBuildPersonPage:
    @patch("site_build_generate.get_person_history")
    def test_renders_person_profile(self, mock_history):
        mock_history.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1, momentum=3.2, week="2026-W04"),
            _mock_score(1, "Alice", "alice", 81.8, 2, momentum=1.0, week="2026-W03"),
        ]
        html = build_person_page(1)
        assert "Alice" in html
        assert "85.0" in html
        assert "FAME SCORE" in html
        assert "RECENT MONTHS" in html

    @patch("site_build_generate.get_person_history")
    def test_empty_history_returns_empty(self, mock_history):
        mock_history.return_value = []
        html = build_person_page(1)
        assert html == ""

    @patch("site_build_generate.get_person_history")
    def test_has_person_schema(self, mock_history):
        mock_history.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1, week="2026-W04"),
        ]
        html = build_person_page(1)
        assert "application/ld+json" in html
        start = html.index('application/ld+json">') + len('application/ld+json">')
        end = html.index("</script>", start)
        data = json.loads(html[start:end])
        assert data["@type"] == "Person"
        assert data["name"] == "Alice"


class TestBuildWeekPage:
    @patch("site_build_generate.get_all_scored_weeks")
    @patch("site_build_generate.biggest_movers")
    @patch("site_build_generate.get_scores_for_week")
    def test_renders_week_snapshot(self, mock_scores, mock_movers, mock_weeks):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
        ]
        mock_movers.return_value = {"climbers": [], "fallers": []}
        mock_weeks.return_value = ["2026-W04", "2026-W03"]

        html = build_week_page("2026-W04")
        assert "WEEK 2026-W04" in html
        assert "NUMBER ONE" in html
        assert "Alice" in html

    @patch("site_build_generate.get_all_scored_weeks")
    @patch("site_build_generate.biggest_movers")
    @patch("site_build_generate.get_scores_for_week")
    def test_has_week_navigation(self, mock_scores, mock_movers, mock_weeks):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1),
        ]
        mock_movers.return_value = {"climbers": [], "fallers": []}
        mock_weeks.return_value = ["2026-W05", "2026-W04", "2026-W03"]

        html = build_week_page("2026-W04")
        assert "/week/2026-W03" in html  # previous
        assert "/week/2026-W05" in html  # next


class TestBuildBlogPage:
    @patch("site_build_generate.get_all_blog_posts")
    @patch("site_build_generate.get_blog_post")
    def test_renders_blog_post(self, mock_post, mock_all):
        post = MagicMock()
        post.title = "Fame Index — Week 2026-W04: Alice Reigns"
        post.content = "<p>Alice holds the top spot.</p>"
        post.week = "2026-W04"
        mock_post.return_value = post
        mock_all.return_value = [post]

        html = build_blog_page("2026-W04")
        assert "Alice holds the top spot" in html
        # Legacy stored titles are re-rendered outcome-first with a human date.
        assert "<title>Alice Tops the Fame Index, Week of 19 January 2026</title>" in html
        assert "2026-W04:" not in html

    @patch("site_build_generate.get_all_blog_posts")
    @patch("site_build_generate.get_blog_post")
    def test_monthly_post_title_and_description(self, mock_post, mock_all):
        post = MagicMock()
        post.title = "Fame Index — 2026-M09: Ed Sheeran Reigns, Olaf Scholz Ascends"
        post.content = (
            "<h3>Number One</h3>\n<p>Ed Sheeran (82).</p>\n"
            "<h3>Biggest Climbers</h3>\n<ul>\n<li>Olaf Scholz up 26.</li>\n</ul>\n"
            "<h3>Fastest Fallers</h3>\n<ul>\n<li>Ana de Armas down 17.</li>\n</ul>"
        )
        post.week = "2026-M09"
        mock_post.return_value = post
        mock_all.return_value = [post]

        html = build_blog_page("2026-M09")
        import re
        title = re.search(r"<title>(.*?)</title>", html).group(1)
        desc = re.search(r'<meta name="description" content="(.*?)">', html).group(1)
        assert title == "Ed Sheeran Tops the Fame Index, September 2026"
        assert len(title) <= 60
        assert desc.startswith("Ed Sheeran is No. 1 in the Fame Index for September 2026.")
        assert "Olaf Scholz" in desc and "Ana de Armas" in desc
        assert len(desc) <= 155
        assert "2026-M09" not in title + desc
        assert '<link rel="canonical" href="https://fameindex.net/blog/2026-M09">' in html

    @patch("site_build_generate.get_blog_post")
    def test_no_post_returns_empty(self, mock_post):
        mock_post.return_value = None
        html = build_blog_page("2026-W04")
        assert html == ""


class TestSchemaFunctions:
    def test_person_schema_produces_valid_json(self):
        result = person_schema({
            "name": "Alice", "slug": "alice",
            "category": "musician", "score": 85.0,
        })
        assert "application/ld+json" in result
        data = json.loads(result.split(">", 1)[1].rsplit("<", 1)[0])
        assert data["@context"] == "https://schema.org"
        assert data["@type"] == "Person"

    def test_ranking_schema_produces_valid_json(self):
        rankings = [
            {"name": "Alice", "slug": "alice", "rank": 1, "score": 85.0},
            {"name": "Bob", "slug": "bob", "rank": 2, "score": 72.0},
        ]
        result = ranking_schema(rankings, "2026-W04")
        data = json.loads(result.split(">", 1)[1].rsplit("<", 1)[0])
        assert data["@type"] == "ItemList"
        assert len(data["itemListElement"]) == 2

    def test_blog_post_schema_produces_valid_json(self):
        result = blog_post_schema({
            "title": "Test Post", "week": "2026-W04",
            "date": "2026-01-19", "summary": "A test.",
        })
        data = json.loads(result.split(">", 1)[1].rsplit("<", 1)[0])
        assert data["@type"] == "BlogPosting"
        assert data["headline"] == "Test Post"


class TestPeriodPathsAgree:
    """
    The page writer and the sitemap must resolve a period to the same place.

    They were computed separately and drifted: pages were written to /month/
    while the sitemap advertised /week/, so every monthly URL in the sitemap
    pointed at a 404. Nothing raised — the build succeeded and the sitemap was
    simply wrong, which is how this class of bug survives.
    """

    def test_page_path_and_url_agree(self):
        from site_build_generate import period_path, period_url
        for period in ["2026-M07", "2026-Q2", "2026-W13"]:
            assert period_path(period) == period_url(period).strip("/") + "/index.html"

    def test_each_period_type_gets_its_own_folder(self):
        from site_build_generate import period_folder
        assert period_folder("2026-M07") == "month"
        assert period_folder("2026-Q2") == "quarter"
        assert period_folder("2026-W13") == "week"


class TestSitemapMatchesCanonical:
    """
    vercel.json sets trailingSlash: false, so a slashed sitemap URL is a
    redirect. Every sitemap URL must be the canonical, slash-free form.
    """

    def test_no_trailing_slashes(self, tmp_path, monkeypatch):
        monkeypatch.setattr(generate_mod, "OUTPUT_DIR", str(tmp_path))
        person = MagicMock(); person.slug = "alice"
        post = MagicMock(); post.week = "2026-M09"
        generate_mod.build_sitemap("2026-M09", [person], [post], ["2026-M09", "2026-W13"])
        import re
        locs = re.findall(r"<loc>(.*?)</loc>", (tmp_path / "sitemap.xml").read_text())
        assert "https://fameindex.net/" in locs  # the root keeps its slash
        assert "https://fameindex.net/month/2026-M09" in locs
        assert "https://fameindex.net/person/alice" in locs
        assert "https://fameindex.net/blog/2026-M09" in locs
        assert [u for u in locs if u.endswith("/") and u != "https://fameindex.net/"] == []


class TestMainHeading:
    """Each page has exactly one h1, and it names the page's own subject."""

    @staticmethod
    def _h1s(html):
        import re
        return re.findall(r"<h1[^>]*>(.*?)</h1>", html, re.S)

    @patch("site_build_generate.get_person_history")
    def test_person(self, mock_history):
        mock_history.return_value = [_mock_score(1, "Alice", "alice", 85.0, 1)]
        assert self._h1s(build_person_page(1)) == ["Alice"]

    @patch("site_build_generate.get_scores_for_week")
    def test_rankings(self, mock_scores):
        mock_scores.return_value = [_mock_score(1, "Alice", "alice", 85.0, 1, category="actor")]
        mock_scores.return_value[0].person.region = "uk"
        assert self._h1s(generate_mod.build_category_page("2026-M09", "actor")) == ["MOST FAMOUS ACTORS"]
        assert self._h1s(generate_mod.build_region_page("2026-M09", "uk")) == ["MOST FAMOUS PEOPLE IN THE UK"]
        assert len(self._h1s(build_ranking_page("2026-M09"))) == 1


class TestListSchemaNamesItsPage:
    """The ItemList on a ranking page gives that page as its URL and says what it ranks."""

    @staticmethod
    def _page(html):
        import re
        canonical = re.search(r'<link rel="canonical" href="([^"]+)"', html).group(1)
        lists = [d for d in (json.loads(raw) for raw in re.findall(
            r'<script type="application/ld\+json">(.*?)</script>', html, re.S))
            if d.get("@type") == "ItemList"]
        assert len(lists) == 1
        return canonical, lists[0]

    @staticmethod
    def _pages(mock_scores):
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1, category="actor"),
            _mock_score(2, "Bob", "bob", 70.0, 2, category="musician"),
        ]
        mock_scores.return_value[0].person.region = "uk"
        mock_scores.return_value[1].person.region = "global"
        return {
            "home": build_ranking_page("2026-M09"),
            "actors": generate_mod.build_category_page("2026-M09", "actor"),
            "uk": generate_mod.build_region_page("2026-M09", "uk"),
            "world": generate_mod.build_region_page("2026-M09", "global"),
        }

    @patch("site_build_generate.get_scores_for_week")
    def test_url_is_the_canonical(self, mock_scores):
        pages = {name: self._page(html) for name, html in self._pages(mock_scores).items()}
        for name, (canonical, data) in pages.items():
            assert data["url"] == canonical, name
        assert pages["home"][0] == "https://fameindex.net/"
        assert pages["actors"][0] == "https://fameindex.net/category/actor"
        assert pages["uk"][0] == "https://fameindex.net/region/uk"

    @patch("site_build_generate.get_scores_for_week")
    def test_name_says_what_is_ranked(self, mock_scores):
        lists = {name: self._page(html)[1] for name, html in self._pages(mock_scores).items()}
        assert lists["home"]["name"] == "Fame Index — September 2026 League Table"
        assert lists["home"]["numberOfItems"] == 2
        assert lists["actors"]["name"] == "Fame Index — Most Famous Actors, September 2026"
        assert lists["actors"]["description"] == "Most Famous Actors: the monthly fame league table for September 2026."
        assert lists["actors"]["numberOfItems"] == 1
        assert lists["uk"]["name"] == "Fame Index — Most Famous People in the UK, September 2026"
        assert lists["world"]["name"] == "Fame Index — Most Famous People in the World, September 2026"

    def test_period_page_is_the_default(self):
        data = json.loads(ranking_schema([], "2026-M09").split(">", 1)[1].rsplit("<", 1)[0])
        assert data["url"] == "https://fameindex.net/month/2026-M09"


class TestComparePage:
    @patch("site_build_generate.get_all_scored_weeks")
    @patch("site_build_generate.get_scores_for_week")
    def test_data_and_matchups(self, mock_scores, mock_weeks):
        mock_weeks.return_value = ["2026-W13", "2026-M09", "2026-M08"]
        mock_scores.return_value = [
            _mock_score(1, "Lionel </script> Messi", "lionel-messi", 80.0, 1),
            _mock_score(2, "Cristiano Ronaldo", "cristiano-ronaldo", 70.0, 2),
        ]
        html = generate_mod.build_compare_page("2026-M09")
        start = html.index('id="fame-data">') + len('id="fame-data">')
        data = json.loads(html[start:html.index("</script>", start)])
        assert data["months"] == ["Sep-2026", "Aug-2026"]  # weekly periods left out
        assert [p["history"] for p in data["people"]] == [[80.0, 80.0], [70.0, 70.0]]
        # The higher score is listed as the winner, whatever order MATCHUPS has.
        table = html[html.index("POPULAR MATCH-UPS"):]
        assert table.index("lionel-messi") < table.index("cristiano-ronaldo")
        assert "dim_search" not in html

    @patch("site_build_generate.get_scores_for_week")
    def test_needs_two_people(self, mock_scores):
        mock_scores.return_value = [_mock_score(1, "Alice", "alice", 85.0, 1)]
        assert generate_mod.build_compare_page("2026-M09") == ""


class TestHeaderMonth:
    """The header shows the month the table came out, not the month it covers."""

    def test_update_month(self):
        assert generate_mod.update_month("2026-M11") == "Dec 2026"
        assert generate_mod.update_month("2026-M12") == "Jan 2027"
        assert generate_mod.update_month("2026-W13") == ""

    @patch("site_build_generate.get_scores_for_week")
    def test_header(self, mock_scores):
        mock_scores.return_value = [_mock_score(1, "Alice", "alice", 85.0, 1)]
        with patch.dict(generate_mod._PERIOD_CONTEXT):
            generate_mod.set_period_context("2026-M11", ["2026-M11", "2026-M10"])
            html = build_ranking_page("2026-M11")
        header = html[html.index("<header"):html.index("</header>")]
        assert "Previous months" in header
        assert ">Dec 2026</div>" in header
        assert header.count("Nov-2026") == 1


def _person(name, slug, active=True):
    person = MagicMock()
    person.name, person.slug, person.active = name, slug, active
    return person


class TestLeagueTableLinks:
    """Every category and region table in the sitemap needs a link on the site."""

    RANKINGS = (
        [{"category": "business", "region": "asia"}] * 3
        + [{"category": "royal", "region": "global"}] * 2
        + [{"category": "actor", "region": "global"}] * 3
    )

    def test_thin_and_global_tables_are_left_out(self):
        paths = [t["path"] for t in generate_mod.league_table_links(self.RANKINGS)]
        assert paths == ["/category/actor", "/category/business", "/region/asia"]

    def test_every_table_has_a_label(self):
        keys = set(generate_mod.PAGE_CATEGORIES) | set(generate_mod.PAGE_REGIONS) - {"global"}
        assert keys == set(generate_mod.TABLE_LABELS)

    @patch("site_build_generate.get_all_scored_weeks", return_value=["2026-M09"])
    @patch("site_build_generate.biggest_movers", return_value={"climbers": [], "fallers": []})
    @patch("site_build_generate.get_scores_for_week")
    def test_home_and_month_pages_carry_the_row(self, mock_scores, _movers, _weeks):
        mock_scores.return_value = [_mock_score(1, "Alice", "alice", 85.0, 1)]
        with patch.dict(generate_mod._PERIOD_CONTEXT, {
                "league_tables": generate_mod.league_table_links(self.RANKINGS),
                "league_month": "September 2026"}):
            for html in (build_ranking_page("2026-M09"), build_week_page("2026-M09")):
                assert '<a href="/category/business">Business</a>' in html
                assert '<a href="/region/asia">Asia</a>' in html


class TestPostHtml:
    def test_first_mention_links_and_later_ones_do_not(self):
        html = generate_mod.post_html(
            "<h3>Alice Wins</h3>\n<p>Alice (80), ahead of Alice Smith.</p><li>Alice up 3.</li>",
            [_person("Alice", "alice"), _person("Alice Smith", "alice-smith")])
        assert html == (
            '<h2>Alice Wins</h2>\n<p><a href="/person/alice">Alice</a> (80), ahead of '
            '<a href="/person/alice-smith">Alice Smith</a>.</p><li>Alice up 3.</li>')

    def test_part_of_a_word_or_an_existing_link_is_left_alone(self):
        text = '<p>Dramas and <a href="/x">Drama</a></p>'
        assert generate_mod.post_html(text, [_person("Drama", "drama")]) == text

    @patch("site_build_generate.get_all_blog_posts", return_value=[])
    @patch("site_build_generate.get_scores_for_week")
    @patch("site_build_generate.get_blog_post")
    def test_people_without_a_page_are_not_linked(self, mock_post, mock_scores, _all):
        mock_post.return_value = MagicMock(
            title="T", week="2026-M09", content="<p>Alice and Bob.</p>")
        mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1), _mock_score(2, "Bob", "bob", 72.0, 2)]
        mock_scores.return_value[1].person.active = False
        html = build_blog_page("2026-M09")
        assert '<a href="/person/alice">Alice</a> and Bob.' in html


class TestHeadingLevels:
    """No page jumps a heading level, e.g. from h1 to h3."""

    @patch("site_build_generate.get_all_scored_weeks", return_value=["2026-M09"])
    @patch("site_build_generate.biggest_movers", return_value={"climbers": [], "fallers": []})
    @patch("site_build_generate.get_scores_for_week")
    @patch("site_build_generate.get_person_history")
    def test_no_level_is_skipped(self, mock_history, mock_scores, _movers, _weeks):
        import re
        mock_history.return_value = mock_scores.return_value = [
            _mock_score(1, "Alice", "alice", 85.0, 1, week="2026-M09")]
        pages = {
            "person": build_person_page(1),
            "month": build_week_page("2026-M09"),
            "home": build_ranking_page("2026-M09"),
            "methodology": generate_mod.build_methodology_page(),
            "about": generate_mod.build_about_page(),
            "contact": generate_mod.build_static_page("contact"),
            "privacy": generate_mod.build_static_page("privacy"),
        }
        for name, html in pages.items():
            levels = [int(n) for n in re.findall(r"<h([1-6])\b", html)]
            assert levels[0] == 1 and len(levels) > 1, name
            assert all(b <= a + 1 for a, b in zip(levels, levels[1:])), (name, levels)
