from app.dashboard import _game_type_predicate, classify_game_types


def test_itad_tags_classify_games_without_steam_tags():
    assert classify_game_types([], [], ["JRPG", "Turn-Based Combat"]) == ["rpg"]


def test_itad_tags_can_add_multiple_game_types():
    result = classify_game_types([], [], ["Action Roguelike", "Horror"])
    assert "action" in result
    assert "horror" in result


def test_unrecognized_itad_tags_do_not_guess_a_game_type():
    assert classify_game_types([], [], ["Indie", "Atmospheric"]) == ["other"]


def test_game_type_sql_filter_includes_itad_tags():
    expression = str(_game_type_predicate("rpg"))
    assert "itad_tags" in expression
