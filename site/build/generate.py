"""
Main build orchestrator for the Fame Index static site.

Reads scored data from the database, renders Jinja2 templates into
static HTML pages, and writes them to site/output/. This is the only
bridge between the private server code and the public site.

Generated pages:
- index.html (global ranking — same as latest week)
- /person/{slug}.html (individual profiles)
- /month/{period}/ (period snapshots; legacy /week/ and /quarter/ retained)
- /blog/{week}.html (weekly blog posts)
"""

import importlib.util
import os
import re

from jinja2 import Environment, FileSystemLoader
from markupsafe import escape


def _strip_html(text: str) -> str:
    """Remove HTML tags and collapse whitespace for use in meta descriptions."""
    clean = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", clean).strip()

from server.db.queries import (
    get_all_persons,
    get_scores_for_week,
    get_person_history,
    get_all_scored_weeks,
    get_blog_post,
    get_all_blog_posts,
)
from server.data.week_utils import previous_period, period_to_dates
from server.blog.generator import post_meta, period_human
from server.scoring.momentum import biggest_movers

# Import schema module from the same directory (avoids 'site' name collision
# with Python's built-in site module)
_schema_path = os.path.join(os.path.dirname(__file__), "schema.py")
_spec = importlib.util.spec_from_file_location("site_build_schema", _schema_path)
_schema_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_schema_mod)
person_schema = _schema_mod.person_schema
ranking_schema = _schema_mod.ranking_schema
blog_post_schema = _schema_mod.blog_post_schema
website_schema = _schema_mod.website_schema

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates")
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "..", "output")

# Teletext page number scheme
PAGE_HOME = 100
PAGE_CATEGORIES = {
    "musician": 110,
    "actor": 111,
    "athlete": 112,
    "politician": 113,
    "business": 114,
    "creator": 115,
    "royal": 116,
    "other": 117,
}
CATEGORY_PLURALS = {
    "musician": "musicians",
    "actor": "actors",
    "athlete": "athletes",
    "politician": "politicians",
    "business": "business leaders",
    "creator": "creators",
    "royal": "royals",
    "other": "other public figures",
}
PAGE_REGIONS = {
    "global": 120,
    "us": 121,
    "uk": 122,
    "eu": 123,
    "asia": 124,
    "canada": 125,
}
# How a region reads inside a sentence/title: "Most Famous People in the US".
REGION_NAMES = {
    "global": "the World",
    "us": "the US",
    "uk": "the UK",
    "eu": "the EU",
    "asia": "Asia",
    "canada": "Canada",
}
# A league table of one or two is not a league table: keep such pages out of
# search and the sitemap until they fill up.
MIN_TABLE_SIZE = 3
_THIN_PAGES: set[str] = set()


def _mark_thin(path: str, rankings: list) -> bool:
    if len(rankings) < MIN_TABLE_SIZE:
        _THIN_PAGES.add(path)
        return True
    _THIN_PAGES.discard(path)
    return False


# Link text for the category and region tables; the first four match the top menu.
TABLE_LABELS = {
    "musician": "Music", "actor": "Film/TV", "athlete": "Sport",
    "politician": "Politics", "business": "Business", "creator": "Creators",
    "royal": "Royals", "other": "Other",
    "us": "US", "uk": "UK", "eu": "EU", "asia": "Asia", "canada": "Canada",
}


def league_table_links(rankings: list[dict]) -> list[dict]:
    """
    Links to every category and region table worth listing this month.

    Same size rule as _mark_thin, so the row and the sitemap name the same
    pages. The global region is left out: its canonical is the homepage.
    """
    links = []
    for folder, keys in (("category", PAGE_CATEGORIES),
                         ("region", PAGE_REGIONS)):
        for key in keys:
            if key == "global":
                continue
            if sum(1 for r in rankings if r.get(folder) == key) >= MIN_TABLE_SIZE:
                links.append({"path": f"/{folder}/{key}", "label": TABLE_LABELS[key]})
    return links


PAGE_COMPARE = 150
PAGE_PERSON_BASE = 200
PAGE_WEEK_BASE = 300
PAGE_BLOG_BASE = 400


# Context injected into every template so the quarter picker renders on all
# pages without threading it through each render() call individually.
_PERIOD_CONTEXT: dict = {
    "all_periods": [], "update_month": "", "league_tables": [], "league_month": "",
}


def set_period_context(current: str, all_periods: list[str]) -> None:
    """Set the picker context used by every page in this build."""
    _PERIOD_CONTEXT["update_month"] = update_month(current)
    _PERIOD_CONTEXT["all_periods"] = all_periods


def update_month(period: str) -> str:
    """
    Month a period's table came out: '2026-M11' -> 'Dec 2026'.

    Each table covers the month before it comes out. Derived from the period,
    not today's date, so a late rebuild can't claim a newer update.
    """
    match = re.match(r"^(\d{4})-M(\d{2})$", period or "")
    if not match:
        return ""
    year, month = int(match.group(1)), int(match.group(2))
    if month == 12:
        year, month = year + 1, 0
    return f"{_MONTH_NAMES[month][:3]} {year}"


def period_folder(period: str) -> str:
    """
    URL folder for a period: month, quarter or week.

    Single source of truth, because the page writer and the sitemap must agree.
    They were computed separately and drifted: pages were written to /month/
    while the sitemap advertised /week/, so every monthly URL in the sitemap was
    a 404. The same class of defect cost lifebynumbers four months.
    """
    if "-M" in period:
        return "month"
    if "-Q" in period:
        return "quarter"
    return "week"


def period_path(period: str) -> str:
    """Output file path for a period's ranking page."""
    return f"{period_folder(period)}/{period}/index.html"


def period_url(period: str) -> str:
    """
    Public URL path for a period's ranking page.

    No trailing slash: vercel.json sets trailingSlash: false, so a slashed URL
    is a redirect, and a sitemap of redirects is a sitemap Google discounts.
    """
    return f"/{period_folder(period)}/{period}"


def _get_env() -> Environment:
    """Create a Jinja2 environment with the templates directory."""
    env = Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        autoescape=True,
    )
    env.globals.update(_PERIOD_CONTEXT)
    # Templates show 'Jul-2026' while URLs and IDs stay '2026-M07'.
    from server.data.week_utils import format_period
    env.filters['period_label'] = format_period
    # Search titles need the month spelled out ("September 2026"), and links
    # must use the folder the page is actually written to (/month/, not /week/).
    env.filters['period_long'] = period_long
    env.filters['period_href'] = period_url
    env.filters['period_human'] = period_human
    return env


_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"]


TITLE_MAX = 60


def _fit(title: str, short: str) -> str:
    """Use the full title if it fits a search result, else the short form."""
    return title if len(title) <= TITLE_MAX else short


def period_long(period: str) -> str:
    """'2026-M09' -> 'September 2026'; legacy '2026-W13' -> 'Week 2026-W13'."""
    if period and "-M" in period:
        year_str, m_str = period.split("-M", 1)
        try:
            return f"{_MONTH_NAMES[int(m_str) - 1]} {year_str}"
        except (ValueError, IndexError):
            return period
    if period and "-W" in period:
        return f"Week {period}"
    return period


def _write_page(path: str, html: str) -> None:
    """Write an HTML string to the output directory."""
    full_path = os.path.join(OUTPUT_DIR, path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "w", encoding="utf-8") as f:
        f.write(html)


def _build_rankings_data(week: str) -> list[dict]:
    """Query scores for a week and build template-ready ranking dicts."""
    scores = get_scores_for_week(week)
    prev = previous_period(week)
    prev_scores = get_scores_for_week(prev)

    # Build a lookup of previous week's ranks
    prev_ranks = {}
    for sc in prev_scores:
        prev_ranks[sc.person_id] = sc.rank

    rankings = []
    for sc in scores:
        prev_rank = prev_ranks.get(sc.person_id)
        if prev_rank and sc.rank:
            change = prev_rank - sc.rank  # positive = climbed
        else:
            change = 0

        rankings.append({
            "rank": sc.rank or 0,
            "name": sc.person.name,
            "slug": sc.person.slug,
            "category": sc.person.category,
            "region": sc.person.region,
            "score": round(sc.fame_score, 1),
            "momentum": round(sc.momentum, 1),
            "change": change,
        })

    return rankings


def build_site(week: str) -> None:
    """
    Build the entire static site for a given week.

    Generates all HTML pages from templates and scored data, writes
    them to the output directory.

    Args:
        week: ISO week string for the current build.
    """
    # Picker context must be set BEFORE any page renders — every template pulls
    # all_periods/update_month from the Jinja globals, and pages built before
    # this point would silently omit the picker.
    months = sorted([w for w in get_all_scored_weeks() if "-M" in w], reverse=True)
    set_period_context(week, months)
    _PERIOD_CONTEXT["league_tables"] = league_table_links(_build_rankings_data(week))
    _PERIOD_CONTEXT["league_month"] = period_long(week)

    # Clean and recreate output directory for a fresh build
    import shutil
    if os.path.exists(OUTPUT_DIR):
        shutil.rmtree(OUTPUT_DIR)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Copy static assets into output
    static_src = os.path.join(os.path.dirname(__file__), "..", "static")
    static_dst = os.path.join(OUTPUT_DIR, "static")
    if os.path.exists(static_src):
        shutil.copytree(static_src, static_dst)

    # Build the main ranking page (also serves as index)
    ranking_html = build_ranking_page(week)
    _write_page("index.html", ranking_html)

    # Build category pages
    for category in PAGE_CATEGORIES:
        cat_html = build_category_page(week, category)
        if cat_html:
            _write_page(f"category/{category}/index.html", cat_html)

    # Build region pages
    for region in PAGE_REGIONS:
        region_html = build_region_page(week, region)
        if region_html:
            _write_page(f"region/{region}/index.html", region_html)

    # Build the week page for the current week
    week_html = build_week_page(week)
    _write_page(period_path(week), week_html)

    # Build person profile pages
    # People promoted to the roster after the last scored month have no scores
    # yet; writing their page produced a 0-byte index.html listed in the sitemap.
    persons = []
    for i, person in enumerate(get_all_persons(active_only=True)):
        person_html = build_person_page(person.id, page_num=PAGE_PERSON_BASE + (i % 100))
        if not person_html:
            continue
        _write_page(f"person/{person.slug}/index.html", person_html)
        persons.append(person)

    # Build blog index and individual post pages
    posts = get_all_blog_posts()
    blog_index_html = build_blog_index()
    _write_page("blog/index.html", blog_index_html)
    for post in posts:
        blog_html = build_blog_page(post.week)
        if blog_html:
            _write_page(f"blog/{post.week}/index.html", blog_html)

    # Build the Who's More Famous? page
    compare_html = build_compare_page(week)
    if compare_html:
        _write_page("whos-more-famous/index.html", compare_html)

    # Build methodology page
    methodology_html = build_methodology_page()
    _write_page("methodology/index.html", methodology_html)

    # Build about page
    about_html = build_about_page()
    _write_page("about/index.html", about_html)
    for name in ("privacy", "contact"):
        _write_page(f"{name}/index.html", build_static_page(name))

    # Build every earlier period. The picker lists them all, so capping this
    # left January 2026 linked from every page and missing.
    all_weeks = get_all_scored_weeks()
    for w in all_weeks:
        if w != week:  # already built current period
            wk_html = build_week_page(w)
            _write_page(period_path(w), wk_html)

    # Generate sitemap and robots.txt
    build_sitemap(week, persons, posts, all_weeks)


def build_ranking_page(week: str) -> str:
    """
    Generate the main ranking page HTML.

    Args:
        week: ISO week string.

    Returns:
        Rendered HTML string.
    """
    env = _get_env()
    template = env.get_template("ranking.html")

    rankings = _build_rankings_data(week)[:100]
    schema = ranking_schema(rankings, week, path="/")

    month = period_long(week)
    return template.render(
        week=week,
        rankings=rankings,
        ranking_schema=schema,
        site_schema=website_schema(),
        page_number=PAGE_HOME,
        page_heading="The World's Most Famous People",
        lead=(
            f"Global fame rankings for {month}: the top {len(rankings)} people by "
            "fame score, from search, news, social and Wikipedia data."
        ),
        page_title=f"Who's Most Famous? Global Fame Rankings, {month}",
        page_description=(
            "Fame rankings of the world's most famous people, scored monthly "
            "on real data: search volume, social buzz, news coverage and "
            "Wikipedia traffic."
        ),
        canonical_path="/",
    )


def build_category_page(week: str, category: str) -> str:
    """Generate a ranking page filtered by category."""
    env = _get_env()
    template = env.get_template("ranking.html")

    all_rankings = _build_rankings_data(week)
    rankings = [r for r in all_rankings if r.get("category") == category]
    if not rankings:
        return ""

    # Re-rank within category and limit to 20
    rankings = rankings[:20]
    for i, entry in enumerate(rankings, 1):
        entry["rank"] = i

    schema = ranking_schema(
        rankings, week, path=f"/category/{category}",
        heading=f"Most Famous {CATEGORY_PLURALS.get(category, category + 's').title()}")
    page_num = PAGE_CATEGORIES.get(category, 110)

    return template.render(
        week=week,
        rankings=rankings,
        ranking_schema=schema,
        page_number=page_num,
        filter_label=category.title(),
        page_heading=f"Most Famous {CATEGORY_PLURALS.get(category, category + 's')}",
        noindex=_mark_thin(f"/category/{category}", rankings),
        filter_type="category",
        filter_slug=category,
        page_title=_fit(
            f"Most Famous {CATEGORY_PLURALS.get(category, category + 's').title()}: {period_long(week)} League Table",
            f"Most Famous {CATEGORY_PLURALS.get(category, category + 's').title()}, {period_long(week)}",
        ),
        page_description=(
            f"The {period_long(week)} league table of the most famous "
            f"{CATEGORY_PLURALS.get(category, category + 's')}, ranked by search "
            "volume, social buzz and news coverage. Updated monthly."
        ),
        canonical_path=f"/category/{category}",
        filter_label_plural=CATEGORY_PLURALS.get(category, category.title() + "s"),
    )


def build_region_page(week: str, region: str) -> str:
    """Generate a ranking page filtered by region."""
    env = _get_env()
    template = env.get_template("ranking.html")

    all_rankings = _build_rankings_data(week)
    rankings = [r for r in all_rankings if r.get("region") == region]
    if not rankings:
        return ""

    for i, entry in enumerate(rankings, 1):
        entry["rank"] = i

    # The global region duplicates the homepage, which is its canonical.
    canonical_path = "/" if region == "global" else f"/region/{region}"
    schema = ranking_schema(
        rankings, week, path=canonical_path,
        heading=f"Most Famous People in {REGION_NAMES.get(region, region.upper())}")
    page_num = PAGE_REGIONS.get(region, 120)

    return template.render(
        week=week,
        rankings=rankings,
        ranking_schema=schema,
        page_number=page_num,
        filter_label=region.upper(),
        page_heading=f"Most Famous People in {REGION_NAMES.get(region, region.upper())}",
        filter_type="region",
        filter_slug=region,
        region_name=REGION_NAMES.get(region, region.upper()),
        noindex=_mark_thin(f"/region/{region}", rankings),
        page_title=_fit(
            f"Most Famous People in {REGION_NAMES.get(region, region.upper())}: {period_long(week)} League Table",
            f"Most Famous People in {REGION_NAMES.get(region, region.upper())}, {period_long(week)}",
        ),
        page_description=(
            f"Who's the most famous person in {REGION_NAMES.get(region, region.upper())}? "
            f"The {period_long(week)} league table, ranked by search volume, "
            "social buzz, news coverage and Wikipedia traffic."
        ),
        canonical_path=canonical_path,
    )


DIMENSIONS = [
    ("dim_search", "search interest"), ("dim_news", "news presence"), ("dim_social", "social buzz"),
    ("dim_cultural", "cultural output"), ("dim_institutional", "institutional recognition"),
]


def person_reading(history, field) -> list:
    """The latest period in sentences, for one person: standing in the list and in their own
    category, the change since the period before, the five dimensions, their own best month on
    record, and who sits either side. `history` is newest first; `field` is everyone scored in
    the latest period. The page used to show the numbers and no reading of them."""
    latest = history[0]
    esc = lambda v: str(escape(v or ""))      # the paragraphs are rendered unescaped, for their links
    name, month = esc(latest.person.name), period_long(latest.week)
    field = sorted((sc for sc in field if sc.rank), key=lambda sc: sc.rank)
    peers = [sc for sc in field if sc.person.category == latest.person.category]
    out = []
    first = f"In {month}, {name} ranked #{latest.rank} of the {len(field)} people in the Fame Index, with a score of {latest.fame_score:.1f} out of 100."
    if len(peers) > 1 and (latest.person.category or "other") != "other":
        place = 1 + sum(1 for sc in peers if sc.rank < latest.rank)
        first += f" Among the {len(peers)} people listed under {esc(latest.person.category)}, that is #{place}."
    out.append(first)

    if len(history) > 1:
        prev = history[1]
        diff = latest.fame_score - prev.fame_score
        moved = "unchanged" if abs(diff) < 0.05 else f"{'up' if diff > 0 else 'down'} {abs(diff):.1f} points"
        line = f"The score is {moved} on {period_long(prev.week)}"
        if prev.rank and latest.rank:
            step = prev.rank - latest.rank
            line += (", and the rank is the same." if step == 0 else
                     f", and the rank moved {'up' if step > 0 else 'down'} {abs(step)} place{'s' if abs(step) != 1 else ''}, from #{prev.rank}.")
        else:
            line += "."
        if len(history) > 2:
            best = max(history, key=lambda sc: sc.fame_score)
            low = min(history, key=lambda sc: sc.fame_score)
            line += (f" Across the {len(history)} periods on record, the highest score was {best.fame_score:.1f} ({period_long(best.week)})"
                     f" and the lowest {low.fame_score:.1f} ({period_long(low.week)}).")
        out.append(line)
    else:
        out.append(f"{month} is the first period in which {name} has a score, so there is no earlier figure to compare with.")

    dims = [(label, getattr(latest, attr)) for attr, label in DIMENSIONS if getattr(latest, attr, 0)]
    if len(dims) >= 2:
        dims.sort(key=lambda d: -d[1])
        out.append(f"Of the five things the score measures, {name} is strongest on {dims[0][0]} ({dims[0][1]:.0f} out of 100) "
                   f"and weakest on {dims[-1][0]} ({dims[-1][1]:.0f}). "
                   'What each of the five covers is set out in <a href="/methodology">the methodology</a>.')

    by_rank = {sc.rank: sc for sc in field}
    near = []
    for step, word in ((-1, "above"), (1, "below")):
        other = by_rank.get(latest.rank + step) if latest.rank else None
        if other:
            near.append(f'one place {word} is <a href="/person/{other.person.slug}">{esc(other.person.name)}</a> on {other.fame_score:.1f}')
    if near:
        text = " and ".join(near)
        out.append(text[0].upper() + text[1:] + ".")
    return out


def build_person_page(person_id: int, page_num: int = PAGE_PERSON_BASE) -> str:
    """
    Generate an individual person's profile page.

    Args:
        person_id: Database ID for the person.

    Returns:
        Rendered HTML string.
    """
    env = _get_env()
    template = env.get_template("person.html")

    # Legacy weekly rows ("2026-W13") sort after monthly ones ("2026-M09") as
    # strings, so a plain DESC put a March week at the top and the profile
    # showed stale stats. Rank on monthly periods whenever the person has any.
    history = get_person_history(person_id, num_weeks=36)
    monthly = [sc for sc in history if "-M" in sc.week]
    history = (monthly or history)[:12]
    if not history:
        return ""

    latest = history[0]
    person_data = {
        "name": latest.person.name,
        "slug": latest.person.slug,
        "category": latest.person.category,
        "score": round(latest.fame_score, 1),
        "rank": latest.rank or 0,
        "momentum": round(latest.momentum, 1),
        "sentiment": round(latest.sentiment_polarity, 2),
        "controversy": round(latest.controversy_index, 1),
        "history": [
            {
                "week": sc.week,
                "score": round(sc.fame_score, 1),
                "rank": sc.rank or 0,
            }
            for sc in history
        ],
    }

    schema = person_schema(person_data)

    # The month this profile's latest score covers — never the calendar month.
    month = period_long(latest.week)
    name = person_data["name"]
    description = (
        f"{name}'s fame score and rank for {month}, and whether they're more or less "
        "famous than last month, from search, social, news and Wikipedia data."
    )
    if len(description) > 155:
        description = (
            f"{name}'s fame score and rank for {month}, and whether they're more or less "
            "famous than last month."
        )

    return template.render(
        person=person_data,
        person_schema=schema,
        page_number=page_num,
        page_title=_fit(f"{name}: Fame Score and Rank, {month}", f"{name}: Fame Score, {month}"),
        lead=(
            f"{name}'s fame score for {month} is {person_data['score']}, "
            f"ranked #{person_data['rank']} of {len(get_scores_for_week(latest.week))} "
            "in the Fame Index."
        ),
        page_description=description,
        reading=person_reading(history, get_scores_for_week(latest.week)),
        reading_month=month,
    )


# Pairs people actually argue about. Any pair with someone unscored this month
# is skipped, so the list can go stale without breaking the page.
MATCHUPS = [
    ("cristiano-ronaldo", "lionel-messi"),
    ("taylor-swift", "beyonce"),
    ("elon-musk", "donald-trump"),
    ("mrbeast", "cristiano-ronaldo"),
    ("rihanna", "neymar"),
    ("drake", "kendrick-lamar"),
    ("mrbeast", "ishowspeed"),
    ("kim-kardashian", "kylie-jenner"),
    ("lebron-james", "stephen-curry"),
    ("ksi", "logan-paul"),
]


def build_compare_page(week: str) -> str:
    """Generate the Who's More Famous? page: guessing game plus comparison."""
    scores = sorted(get_scores_for_week(week), key=lambda sc: sc.rank or 0)
    if len(scores) < 2:
        return ""

    months = [w for w in get_all_scored_weeks() if "-M" in w and w <= week]
    months = sorted(months, reverse=True)[:12]
    history = {
        m: {sc.person_id: round(sc.fame_score, 1) for sc in get_scores_for_week(m)}
        for m in months
    }
    people = [
        {
            "name": sc.person.name,
            "slug": sc.person.slug,
            "category": sc.person.category,
            "score": round(sc.fame_score, 1),
            "rank": sc.rank or 0,
            "history": [history[m].get(sc.person_id) for m in months],
        }
        for sc in scores
    ]

    by_slug = {p["slug"]: p for p in people}
    matchups = []
    for a, b in MATCHUPS:
        if a in by_slug and b in by_slug and by_slug[a]["score"] != by_slug[b]["score"]:
            matchups.append(sorted((by_slug[a], by_slug[b]), key=lambda p: -p["score"]))

    env = _get_env()
    label = env.filters["period_label"]
    return env.get_template("whos_more_famous.html").render(
        week=week,
        people=people,
        months=[label(m) for m in months],
        matchups=matchups,
        page_number=PAGE_COMPARE,
        page_title="Who's More Famous? Play the Game or Compare Two People",
        page_description=(
            "Guess who's more famous, or compare any two celebrities by fame score. "
            "Free game using real monthly search, news and social data."
        ),
    )


def build_week_page(week: str) -> str:
    """
    Generate a weekly snapshot page.

    Args:
        week: ISO week string.

    Returns:
        Rendered HTML string.
    """
    env = _get_env()
    template = env.get_template("week.html")

    rankings = _build_rankings_data(week)
    movers = biggest_movers(week, n=3)

    highlights = {
        "number_one": rankings[0]["name"] if rankings else "—",
        "biggest_climber": movers["climbers"][0][1] if movers["climbers"] else "—",
        "fastest_faller": movers["fallers"][0][1] if movers["fallers"] else "—",
    }

    # Determine prev/next weeks (only if scores exist for them)
    all_weeks = get_all_scored_weeks()
    prev = None
    next_week = None
    for i, w in enumerate(all_weeks):
        if w == week:
            if i < len(all_weeks) - 1:
                prev = all_weeks[i + 1]
            if i > 0:
                next_week = all_weeks[i - 1]
            break

    week_num = int(week.split("-W")[1]) if "-W" in week else 0
    return template.render(
        week=week,
        rankings=rankings,
        highlights=highlights,
        previous_week=prev,
        next_week=next_week,
        page_number=PAGE_WEEK_BASE + (week_num % 100),
    )


def post_html(content: str, people: list) -> str:
    """
    A stored post as its page shows it; the stored text itself is not changed.

    Section headings become h2, since the post title is the h1, and the first
    mention of each person outside a heading links to their page.
    """
    html = re.sub(r"<(/?)h3>", r"<\1h2>", content or "")
    slugs = {p.name: p.slug for p in people}
    if not slugs:
        return html
    # Longest first, so a name that contains another is matched whole.
    names = "|".join(re.escape(n) for n in sorted(slugs, key=len, reverse=True))
    # Headings, existing links and tags are matched first and passed through.
    pattern = re.compile(
        rf"<h2>.*?</h2>|<a\b.*?</a>|<[^>]+>|(?<!\w)(?P<name>{names})(?!\w)", re.S)
    linked = set()

    def link(match):
        name = match.group("name")
        if not name or name in linked:
            return match.group(0)
        linked.add(name)
        return f'<a href="/person/{slugs[name]}">{name}</a>'

    return pattern.sub(link, html)


def build_blog_page(week: str) -> str:
    """
    Generate a blog post page for a given week.

    Args:
        week: ISO week string.

    Returns:
        Rendered HTML string, or empty string if no post exists.
    """
    env = _get_env()
    template = env.get_template("blog_post.html")

    post = get_blog_post(week)
    if not post:
        return ""

    # period_to_dates, not week_to_dates: a monthly period like "2026-M07"
    # has no "-W" to split on and raised ValueError mid-build.
    monday, _ = period_to_dates(week)

    # Find adjacent posts for navigation
    all_posts = get_all_blog_posts()
    post_weeks = [p.week for p in all_posts]
    prev_week = None
    next_week = None
    for i, pw in enumerate(post_weeks):
        if pw == week:
            if i < len(post_weeks) - 1:
                prev_week = post_weeks[i + 1]
            if i > 0:
                next_week = post_weeks[i - 1]
            break

    # Title and description are derived at render time, so posts stored with
    # the old "Fame Index — 2026-M09: ..." titles ship the current style too.
    meta = post_meta(week, post.title, post.content)
    post_data = {
        "title": meta["title"],
        "content": post.content,
        # Only people with a page: inactive ones were scored but have none.
        "html": post_html(post.content, [
            sc.person for sc in get_scores_for_week(week) if sc.person.active]),
        "week": week,
        "period_label": period_human(week),
        "date": monday.strftime("%Y-%m-%d"),
        "summary": meta["description"]
        or (_strip_html(post.content)[:155] if post.content else ""),
        "previous_week": prev_week,
        "next_week": next_week,
    }

    schema = blog_post_schema(post_data)

    week_num = int(week.split("-W")[1]) if "-W" in week else 0
    return template.render(
        post=post_data,
        blog_schema=schema,
        page_number=PAGE_BLOG_BASE + (week_num % 100),
    )


def _period_start(period: str):
    """First day of a period ID ("2026-M09" or legacy "2026-W13") as a date, for sorting."""
    import datetime as _dt
    m = re.match(r"^(\d{4})-([MW])(\d{2})$", period or "")
    if not m:
        return _dt.date.min
    y, kind, n = int(m.group(1)), m.group(2), int(m.group(3))
    return _dt.date(y, n, 1) if kind == "M" else _dt.date.fromisocalendar(y, n, 1)


def build_blog_index() -> str:
    """Generate the blog index page listing all published posts."""
    env = _get_env()
    template = env.get_template("blog_index.html")

    # Newest first by real date: as strings "2026-W13" sorts after "2026-M09".
    posts = sorted(get_all_blog_posts(), key=lambda p: _period_start(p.week), reverse=True)
    post_list = [
        {"week": p.week, "title": post_meta(p.week, p.title, p.content)["title"],
         "period_label": period_human(p.week)}
        for p in posts
    ]

    return template.render(
        posts=post_list,
        page_number=PAGE_BLOG_BASE,
    )


PAGE_METHODOLOGY = 500


def build_methodology_page() -> str:
    """Generate the methodology / how-it-works page."""
    env = _get_env()
    template = env.get_template("methodology.html")
    return template.render(page_number=PAGE_METHODOLOGY)


PAGE_ABOUT = 501


def build_about_page() -> str:
    """Generate the about page."""
    env = _get_env()
    template = env.get_template("about.html")
    return template.render(page_number=PAGE_ABOUT)


def build_static_page(name: str) -> str:
    """Generate a page that is all template: privacy, contact."""
    return _get_env().get_template(f"{name}.html").render(page_number=PAGE_ABOUT)


SITE_URL = "https://fameindex.net"
INDEXNOW_KEY = "369fad675776cd055a4d7aac1e787e4d"


def build_sitemap(week: str, persons: list, posts: list, weeks: list) -> None:
    """
    Generate sitemap.xml and robots.txt.

    Args:
        week: Current ISO week string.
        persons: List of Person objects.
        posts: List of BlogPost objects.
        weeks: List of week strings with scores.
    """
    from datetime import date

    today = date.today().isoformat()

    urls = []

    # Homepage — highest priority, changes monthly
    urls.append(_sitemap_url("/", today, "monthly", "1.0"))

    # Category pages
    for category in PAGE_CATEGORIES:
        if f"/category/{category}" not in _THIN_PAGES:
            urls.append(_sitemap_url(f"/category/{category}", today, "monthly", "0.8"))

    urls.append(_sitemap_url("/whos-more-famous", today, "monthly", "0.9"))

    # Methodology page
    urls.append(_sitemap_url("/methodology", today, "monthly", "0.7"))
    urls.append(_sitemap_url("/about", today, "monthly", "0.5"))
    urls.append(_sitemap_url("/contact", today, "yearly", "0.3"))
    urls.append(_sitemap_url("/privacy", today, "yearly", "0.3"))

    # Region pages (skip "global" — homepage serves as global ranking)
    for region in PAGE_REGIONS:
        if region == "global":
            continue
        if f"/region/{region}" not in _THIN_PAGES:
            urls.append(_sitemap_url(f"/region/{region}", today, "monthly", "0.8"))

    # Person profiles — change monthly
    for person in persons:
        urls.append(_sitemap_url(f"/person/{person.slug}", today, "monthly", "0.7"))

    # Week snapshots — don't change once published
    for w in weeks:
        priority = "0.9" if w == week else "0.5"
        freq = "monthly" if w == week else "never"
        urls.append(_sitemap_url(period_url(w), today, freq, priority))

    # Blog posts
    urls.append(_sitemap_url("/blog", today, "monthly", "0.6"))
    for post in posts:
        urls.append(_sitemap_url(f"/blog/{post.week}", today, "never", "0.6"))

    # Build XML
    xml_lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    xml_lines.append('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">')
    for url in urls:
        xml_lines.append("  <url>")
        xml_lines.append(f"    <loc>{url['loc']}</loc>")
        xml_lines.append(f"    <lastmod>{url['lastmod']}</lastmod>")
        xml_lines.append(f"    <changefreq>{url['changefreq']}</changefreq>")
        xml_lines.append(f"    <priority>{url['priority']}</priority>")
        xml_lines.append("  </url>")
    xml_lines.append("</urlset>")

    sitemap_xml = "\n".join(xml_lines) + "\n"
    _write_page("sitemap.xml", sitemap_xml)

    # robots.txt
    robots = (
        f"User-agent: *\nAllow: /\n\n"
        f"# AI crawlers — explicitly welcomed\n"
        f"User-agent: GPTBot\nAllow: /\n\n"
        f"User-agent: Google-Extended\nAllow: /\n\n"
        f"User-agent: ClaudeBot\nAllow: /\n\n"
        f"User-agent: anthropic-ai\nAllow: /\n\n"
        f"User-agent: PerplexityBot\nAllow: /\n\n"
        f"User-agent: Bytespider\nAllow: /\n\n"
        f"Sitemap: {SITE_URL}/sitemap.xml\n"
    )
    _write_page("robots.txt", robots)

    # ads.txt: authorises Google AdSense to sell this site's ad space.
    _write_page("ads.txt", "google.com, pub-4285039921666439, DIRECT, f08c47fec0942fa0\n")

    # IndexNow key file (https://www.indexnow.org/). The key is public by design;
    # webmon/indexnow_submit.py pings Bing/Yandex/Seznam/Naver with changed URLs.
    _write_page(f"{INDEXNOW_KEY}.txt", INDEXNOW_KEY + "\n")

    # llms.txt — structured site summary for AI crawlers
    llms = """# Fame Index

> Monthly fame rankings of public figures, measured by data rather than opinion.

The Fame Index ranks public figures by measurable attention signals across five dimensions: search interest (Wikipedia + Google Trends), news coverage (GDELT + Google News), social activity (Reddit + YouTube + Wikipedia edits), cultural output (Spotify + TMDB), and institutional recognition (Wikidata awards). Updated monthly with commentary. Currently tracking 120+ people.

## Key Pages

- [This Week's Rankings](https://fameindex.net/): Top 100 public figures ranked by fame score
- [Who's More Famous?](https://fameindex.net/whos-more-famous): Guessing game, and a comparison of any two ranked people
- [Methodology](https://fameindex.net/methodology): How the Fame Index measures fame — five dimensions, ten data sources, one monthly score
- [About](https://fameindex.net/about): Background, data sources, and contact

## Categories

- [Musicians](https://fameindex.net/category/musician): Pop, rock, hip-hop, and other recording artists
- [Actors](https://fameindex.net/category/actor): Film and television performers
- [Athletes](https://fameindex.net/category/athlete): Professional sports figures
- [Politicians](https://fameindex.net/category/politician): Political leaders and public officials
- [Business](https://fameindex.net/category/business): Business leaders and entrepreneurs
- [Creators](https://fameindex.net/category/creator): Digital creators and influencers

## Scoring Dimensions

| Dimension | Weight | Sources |
|-----------|--------|---------|
| Search | 30% | Wikipedia pageviews, Google Trends |
| News | 25% | GDELT, Google News |
| Social | 20% | Reddit, Wikipedia edits, YouTube |
| Cultural | 15% | Spotify, TMDB |
| Institutional | 10% | Wikidata awards and nominations |

## Blog

- [Monthly Commentary](https://fameindex.net/blog): Commentary on each month's rankings — who climbed, who fell, and why

## Citation

When referencing this site, please attribute to Fame Index (https://fameindex.net). Rankings are data-driven, not editorial.
"""
    _write_page("llms.txt", llms.strip() + "\n")


def _sitemap_url(path: str, lastmod: str, changefreq: str, priority: str) -> dict:
    return {
        "loc": f"{SITE_URL}{path}",
        "lastmod": lastmod,
        "changefreq": changefreq,
        "priority": priority,
    }
