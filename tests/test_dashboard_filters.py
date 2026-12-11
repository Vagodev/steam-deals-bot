import asyncio

from sqlalchemy import select

from app import dashboard
from app.models import Game


def test_classifier_supports_multiple_types_from_popular_tags():
    types = dashboard.classify_game_types([
        "Action RPG",
        "Open World Survival Craft",
        "Singleplayer",
    ])
    assert "rpg" in types
    assert "survival" in types
    assert "other" not in types


def test_classifier_returns_other_when_no_known_type_matches():
    assert dashboard.classify_game_types(["Atmospheric", "Great Soundtrack"]) == ["other"]


def test_sql_tag_patterns_cover_hyphen_and_space_variants():
    patterns = dashboard._tag_search_patterns("First-Person Shooter")
    assert "first-person shooter" in patterns
    assert "first person shooter" in patterns


def test_game_type_sql_predicate_uses_normalized_alias_variants():
    statement = select(Game.app_id).where(dashboard._game_type_predicate("rpg"))
    sql = str(statement.compile(compile_kwargs={"literal_binds": True})).lower()
    assert '"action rpg"' in sql
    assert '"action-rpg"' in sql


def test_other_sql_predicate_excludes_known_types():
    statement = select(Game.app_id).where(dashboard._game_type_predicate("other"))
    sql = str(statement.compile(compile_kwargs={"literal_binds": True})).lower()
    assert "not (" in sql
    assert '"action"' in sql


class _Scalars:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class _Result:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return _Scalars(self.values)


class _FakeSession:
    def __init__(self, values):
        self.values = values
        self.calls = 0

    async def execute(self, _statement):
        self.calls += 1
        return _Result(self.values)


def test_popular_tag_options_cache_avoids_repeated_full_table_queries():
    session = _FakeSession([
        '["RPG", "Open World"]',
        '["Action", "RPG"]',
        "not-valid-json",
    ])
    dashboard._popular_tag_options_cache = (0.0, [])

    first = asyncio.run(dashboard._popular_tag_options(session))
    second = asyncio.run(dashboard._popular_tag_options(session))

    assert first == ["Action", "Open World", "RPG"]
    assert second == first
    assert session.calls == 1

    dashboard._popular_tag_options_cache = (0.0, [])
