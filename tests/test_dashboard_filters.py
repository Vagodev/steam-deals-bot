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


def test_classifier_uses_official_genres_when_tags_do_not_match():
    assert dashboard.classify_game_types(["Atmospheric"], ["RPG", "Indie"]) == ["rpg"]


def test_classifier_keeps_popular_tags_as_primary_source():
    assert dashboard.classify_game_types(["Action RPG"], ["Strategy"]) == ["rpg"]


def test_classifier_maps_multiple_official_genres():
    assert dashboard.classify_game_types([], ["Action", "Adventure", "Indie"]) == ["action", "adventure"]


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

