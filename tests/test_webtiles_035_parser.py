"""Regression tests for the observed 0.35.0 WebTiles protocol."""
from unittest.mock import Mock, MagicMock

import pytest

from dcss_ai.game import DCSSGame
from dcss_ai.game.protocol import tile_flags
from dcss_ai.tools import build_tools
from dcss_ai.webtiles import WebTilesConnection


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setenv("DCSS_NARRATE_INTERVAL", "0")
    g = DCSSGame(stats_path=str(tmp_path / "stats.json"))
    g._in_game = True
    return g


def test_consumable_namespace_and_deltas(game):
    game._process_msg({"msg": "player", "inv": {
        "1": {"base_type": 2, "letter": 98, "name": "+0 ring mail", "quantity": 1},
        "52": {"base_type": 5, "letter": 98, "name": "scroll of blinking", "quantity": 2},
        "53": {"base_type": 7, "letter": 97, "name": "potion of heal wounds", "quantity": 1},
        "54": {"base_type": 100, "quantity": 0}
    }})
    game._process_msg({"msg": "player", "inv": {"52": {"quantity": 1}}})
    inv = {i["slot"]: i for i in game.get_inventory()}
    assert set(inv) == {"b", "consumable:b", "consumable:a"}
    assert inv["consumable:b"]["name"] == "scroll of blinking"
    assert inv["consumable:b"]["quantity"] == 1
    game._process_msg({"msg": "player", "inv": {"52": {"letter": 90}}})
    assert game.resolve_item("consumable:b") is None
    assert game.resolve_item("consumable:Z")[0] == 52
    game._process_msg({"msg": "player", "inv": {"52": {"base_type": 100, "quantity": 0}}})
    assert game.resolve_item("consumable:Z") is None


def test_consumable_and_gear_same_letter_call_different_tools(game):
    game._process_msg({"msg": "player", "inv": {
        "1": {"base_type": 2, "letter": 98, "name": "ring mail", "quantity": 1},
        "52": {"base_type": 7, "letter": 98, "name": "potion of might", "quantity": 1}
    }})
    game.quaff = Mock(return_value=["quaffed"])
    game.wear = Mock(return_value=["worn"])
    tools = {t["name"]: t["handler"] for t in build_tools(game)}
    assert "quaffed" in tools["use_item"]({"key": "consumable:b"})
    assert "worn" in tools["use_item"]({"key": "b"})
    game.quaff.assert_called_once_with("b")
    game.wear.assert_called_once_with("b")


def test_map_nested_tiles_and_delta_preservation(game):
    game._process_msg({"msg": "map", "clear": True, "cells": [
        {"x": -2, "y": 2, "g": ".", "t": {"fg": [0x100000, 1], "silenced": True, "halo": 2}},
        {"g": ">", "f": 42}
    ]})
    assert game._tile_fg[(-2, 2)] == (1 << 32) | 0x100000
    assert game._map_cells[(-1, 2)] == ">"
    game._process_msg({"msg": "map", "cells": [{"x": -2, "y": 2, "g": "."}]})
    assert game._cell_overlays[(-2, 2)] == {"silenced": True, "halo": 2}
    game._process_msg({"msg": "map", "cells": [{"x": -2, "y": 2, "t": {"silenced": False}}]})
    assert game._cell_overlays[(-2, 2)] == {"halo": 2}
    game._process_msg({"msg": "map", "clear": True, "cells": [{"x": 0, "y": 0, "g": "."}]})
    game._process_msg({"msg": "player", "place": "Dungeon", "depth": 2})
    assert game._map_cells == {(0, 0): "."}
    assert not game._tile_fg and not game._cell_overlays and not game._cell_features
    assert tile_flags([-1, -1]) == 0xFFFFFFFFFFFFFFFF
    assert tile_flags(-1) == 0xFFFFFFFF


def test_moved_monster_metadata_and_no_ghosts(game):
    game._process_msg({"msg": "map", "cells": [
        {"x": 1, "y": 0, "mon": {"id": 41, "name": "orc", "threat": 2, "att": 0}},
        {"mon": {"id": 42, "name": "rat", "threat": 0, "att": 0}}
    ]})
    game._process_msg({"msg": "map", "cells": [
        {"x": 1, "y": 0, "mon": None},
        {"mon": {"id": 41, "threat": 3}}
    ]})
    enemies = game.get_nearby_enemies()
    assert len(enemies) == 1 and enemies[0]["name"] == "orc"
    assert enemies[0]["distance"] == 2 and enemies[0]["threat"] == "extremely dangerous"
    game._process_msg({"msg": "map", "cells": [{"x": 2, "y": 0, "mon": {"id": 123, "name": "bat", "att": 0}}]})
    assert game._monsters[(2, 0)]["name"] == "bat"
    assert "threat" not in game._monsters[(2, 0)]
    game._process_msg({"msg": "map", "clear": True, "cells": []})
    assert not game._monsters and not game._monster_info


def test_friend_and_unseen_not_enemies(game):
    game._process_msg({"msg": "map", "cells": [
        {"x": 1, "y": 0, "mon": {"id": 1, "name": "friend", "att": 4}},
        {"mon": {"id": 2, "name": "remembered orc", "att": 0}, "t": {"bg": 0x02000000}},
        {"mon": {"id": 3, "name": "enemy", "att": 0}, "t": {"fg": 0x100001}}
    ]})
    enemies = game.get_nearby_enemies()
    assert [e["name"] for e in enemies] == ["enemy"]
    assert enemies[0]["status"] == "sleeping"


def test_menu_update_and_popup_stack(game):
    game._process_msg({"msg": "menu", "title": {"text": "Test"}, "total_items": 3,
                       "items": [{"text": "a", "hotkeys": [97]}, {"text": "b", "hotkeys": [98]}]})
    game._process_msg({"msg": "update_menu_items", "chunk_start": 1, "items": [{"text": "updated"}]})
    assert game._menu_items[1]["hotkeys"] == [98]
    game._process_msg({"msg": "update_menu_items", "chunk_start": 2, "items": [{"text": "c", "hotkeys": [99]}]})
    assert len(game._menu_items) == 3
    game._process_msg({"msg": "close_menu"})
    assert game._current_menu is None
    game._process_msg({"msg": "ui-push", "type": "first", "generation_id": 1})
    game._process_msg({"msg": "ui-push", "type": "second", "generation_id": 2})
    game._process_msg({"msg": "ui-pop"})
    assert game._current_popup["type"] == "first"
    game._process_msg({"msg": "close_all_menus"})
    assert game._current_popup is None


@pytest.mark.parametrize("reason,dead,wins,deaths", [
    ("dead", True, 0, 1), ("won", False, 1, 0), ("quit", False, 0, 0),
    ("saved", False, 0, 0), ("crash", False, 0, 0), ("cancel", False, 0, 0)])
def test_end_reason_and_idempotent_counters(game, reason, dead, wins, deaths):
    # Felid/character deaths do not overwrite global counters.
    game._process_msg({"msg": "player", "deaths": 3})
    for _ in range(2):
        game._process_msg({"msg": "game_ended", "reason": reason})
    assert game.is_dead is dead
    assert game._wins == wins and game._deaths == deaths
    assert not game._in_game


def test_mode7_and_8_are_not_death(game):
    game._process_msg({"msg": "input_mode", "mode": 7})
    game._process_msg({"msg": "msgs", "messages": [{"text": "Increase (S)trength, (I)ntelligence, or (D)exterity?"}]})
    assert game._pending_prompt == "stat_increase"
    assert game._in_game and not game.is_dead
    game._process_msg({"msg": "input_mode", "mode": 8})
    assert game._pending_prompt == "yes_no"
    assert game._in_game and not game.is_dead
    game._process_msg({"msg": "input_mode", "mode": 1})
    assert game._pending_prompt is None


def test_late_prompt_blocks_action_before_key_send(game):
    game._ws = MagicMock()
    game._ws.recv_messages.return_value = [{"msg": "input_mode", "mode": 8}]
    assert "Prompt pending" in game._act(".")[0]
    game._ws.send_key.assert_not_called()


def test_mode8_does_not_send_escape(game):
    game._ws = MagicMock()
    game._ws.recv_messages.side_effect = [[], [{"msg": "input_mode", "mode": 8}], []]
    game._act(">")
    game._ws.send_key.assert_called_once_with(">")
    assert game._pending_prompt == "yes_no"


def test_newgame_uses_menu_ids_not_repeated_focus():
    ws = WebTilesConnection.__new__(WebTilesConnection)
    ws._send = Mock()
    ws.send_key = Mock()
    def popup(generation, menu, hotkey):
        return {"msg": "ui-push", "type": "newgame-choice", "generation_id": generation,
                "main-items": {"menu_id": menu, "buttons": [{"hotkey": ord(hotkey)}]}}
    species = popup(1, "species-main", "b")
    ws.recv_messages = Mock(side_effect=[
        [species, {"msg": "ui-state", "type": "newgame-choice", "menu_id": "species-main"}, species],
        [popup(2, "background-main", "j")],
        [{"msg": "map"}, {"msg": "player", "hp": 20, "depth": 1}, {"msg": "input_mode", "mode": 1}]
    ])
    ws.start_game("test", "b", "j", "")
    assert [c.args[0] for c in ws.send_key.call_args_list] == ["b", "j"]


def test_real_terrain_even_when_glyph_is_player_or_monster(game):
    game._process_msg({"msg": "map", "clear": True, "cells": [
        {"x": 0, "y": 0, "g": "@", "f": 60},
        {"g": "!", "f": 33},
        {"g": "r", "f": 46},
        {"g": "<", "f": 49}
    ]})
    assert "dungeon exit" in game.get_landmarks()
    assert "escape hatch up" in game.get_landmarks()
    assert game.path_toward("upstairs").startswith("Move e")
    assert "(dungeon exit)" in game.get_tactical_readout()
    assert game.get_tactical_readout().count("Adjacent:") == 1


def test_quit_routes_real_terminal_events(game):
    game._ws = MagicMock()
    game._ws.quit_game.return_value = [
        {"msg": "game_ended", "reason": "quit"},
        {"msg": "go_lobby"},
    ]
    game.quit_game()
    assert game._exit_reason == "quit" and not game._in_game and not game.is_dead


def test_record_win_requires_server_confirmation(game):
    assert "No server-confirmed" in game.record_win()
    assert game._wins == 0
    game._process_msg({"msg": "game_ended", "reason": "won"})
    game.record_win()
    assert game._wins == 1


def test_explore_timeout_not_misreported_as_complete(game):
    game._act = Mock(return_value=["[Action timed out; game state may still be updating.]"])
    assert "Floor fully explored" not in " ".join(game.auto_explore())
    game._act = Mock(return_value=["[ERROR: Menu or popup open.]"])
    assert "Floor fully explored" not in " ".join(game.auto_explore())
    game._act = Mock(return_value=["Done exploring."])
    assert "Floor fully explored" in " ".join(game.auto_explore())


def test_dungeon_exit_blocked_until_orb_confirmed(game):
    game._place, game._depth = "Dungeon", 1
    game._act = Mock(return_value=["You escape!"])
    assert "Do not leave" in game.go_upstairs()[0]
    game._act.assert_not_called()
    game._process_msg({"msg": "msgs", "messages": [{"text": "You pick up the Orb of Zot!"}]})
    assert game._has_orb
    game._act = Mock(side_effect=lambda *keys: setattr(game, "_depth", 0) or ["You escape!"])
    assert game.go_upstairs() == ["You escape!"]
    game._reset_game_state()
    assert not game._has_orb


def test_resume_never_selects_new_character():
    ws = WebTilesConnection.__new__(WebTilesConnection)
    ws._send = Mock()
    ws.send_key = Mock()
    ws.recv_messages = Mock(return_value=[{"msg":"ui-push","type":"newgame-choice"}])
    with pytest.raises(RuntimeError, match="Expected saved character"):
        ws.start_game("test", "", "", "", resume_only=True)
    ws.send_key.assert_not_called()


def test_save_requires_saved_reason_and_lobby(game):
    game._ws = MagicMock()
    game._ws.recv_messages.return_value = []
    game._input_mode = 1
    game._ws.save_game.return_value = (True, [
        {"msg":"game_ended","reason":"saved"}, {"msg":"go_lobby"}])
    assert game.save_game()
    assert game._exit_reason == "saved" and not game.is_dead
    assert game._deaths == 0
    game._ws.quit_game.assert_not_called()


def test_unconfirmed_save_does_not_invent_saved(game):
    game._ws = MagicMock()
    game._ws.recv_messages.return_value = []
    game._input_mode = 1
    game._ws.save_game.return_value = (True, [{"msg":"go_lobby"}])
    assert not game.save_game()
    assert game._exit_reason == "unknown"


def test_shutdown_blocks_gameplay_but_not_save(game):
    game._ws = MagicMock()
    game._stop_requested = True
    assert "Shutdown requested" in game._act(".")[0]
    game._ws.send_key.assert_not_called()
    game._ws.recv_messages.return_value = []
    game._input_mode = 1
    game._ws.save_game.return_value = (True, [
        {"msg":"game_ended","reason":"saved"}, {"msg":"go_lobby"}])
    assert game.save_game()


def test_start_game_cannot_abandon_active_character(game):
    game._ws = MagicMock()
    assert "Game already active" in game.start_game("b", "j")
    game._ws.quit_game.assert_not_called()
    game._ws.start_game.assert_not_called()


def test_resumed_orb_carrier_uses_confirmed_status(game):
    game._process_msg({"msg":"player","status":[{"light":"Orb","col":5}]})
    assert not game._has_orb
    game._process_msg({"msg":"player","status":[{"light":"Orb","col":13}]})
    assert game._has_orb


def test_death_inventory_then_game_over_is_drained_without_llm(game):
    game._process_msg({"msg":"player","hp":0,"hp_max":33})
    game._process_msg({"msg":"msgs","messages":[{"text":"You die..."}]})
    game._process_msg({"msg":"menu","title":{"text":"Gear: 5/52 gear slots"}})
    game._ws = MagicMock()
    game._ws.recv_messages.side_effect = [
        [], [{"msg":"close_menu"},{"msg":"ui-push","type":"game-over"}],
        [], [{"msg":"ui-pop"},{"msg":"game_ended","reason":"dead"},{"msg":"go_lobby"}],
    ]
    assert game.terminal_screen_pending() and not game.is_dead
    assert game.finish_terminal_screen()
    assert game.is_dead and game._deaths == 1 and not game._in_game
    assert [c.args for c in game._ws.send_key.call_args_list] == [("key_esc",),("key_esc",)]
    game._ws.save_game.assert_not_called()
    game._ws.quit_game.assert_not_called()


def test_zero_hp_revival_is_not_final_death(game):
    game._process_msg({"msg":"player","hp":0,"hp_max":20,"lives":1})
    game._process_msg({"msg":"input_mode","mode":5})
    game._ws = MagicMock()
    game._ws.recv_messages.side_effect = [[], [{"msg":"player","hp":20},{"msg":"input_mode","mode":1}]]
    assert game.finish_terminal_screen()
    assert game._in_game and not game.is_dead and game._deaths == 0
    game._ws.send_key.assert_called_once_with(" ")


def test_unknown_zero_hp_prompt_stops_without_blind_input(game):
    game._process_msg({"msg":"player","hp":0,"hp_max":20})
    game._process_msg({"msg":"input_mode","mode":8})
    game._ws = MagicMock()
    game._ws.recv_messages.return_value = []
    assert not game.finish_terminal_screen(max_steps=2)
    assert game.terminal_screen_pending() and not game.is_dead
    game._ws.send_key.assert_not_called()
    assert not game.save_game()
    game._ws.save_game.assert_not_called()


def test_alive_inventory_not_dismissed_by_terminal_handler(game):
    game._process_msg({"msg":"player","hp":12,"hp_max":20})
    game._process_msg({"msg":"menu","title":{"text":"Gear: 4/52 gear slots"}})
    game._ws = MagicMock()
    game._ws.recv_messages.return_value = []
    assert game.finish_terminal_screen()
    game._ws.send_key.assert_not_called()
    assert game._in_game and not game.is_dead


def test_progress_signature_ignores_repeated_failed_attempts(game):
    from dcss_ai.driver import DCSSDriver
    driver = DCSSDriver.__new__(DCSSDriver)
    driver.dcss = game
    game._process_msg({"msg":"player","hp":12,"hp_max":20,"turn":100})
    before = driver._progress_signature()
    handler = next(t["handler"] for t in build_tools(game) if t["name"] == "new_attempt")
    assert "already active" in handler({})
    assert driver._progress_signature() == before
    game._process_msg({"msg":"player","turn":101})
    assert driver._progress_signature() != before


def _fake_session_driver(game, max_stalled=3):
    import logging
    from unittest.mock import AsyncMock
    from dcss_ai.driver import DCSSDriver
    from dcss_ai.providers.base import SessionResult
    driver = DCSSDriver.__new__(DCSSDriver)
    driver.dcss = game
    driver.kb = Mock()
    driver.config = {"model":"test", "silent_timeout":60, "max_retries":5,
                     "max_stalled_decisions":max_stalled}
    driver.running = True
    driver._shutdown = False
    driver._save_failed = False
    driver.logger = logging.getLogger("test-driver")
    driver.load_system_prompt = Mock(return_value="Test")
    driver.build_turn_prompt = Mock(return_value="Continue")
    driver.total_usage = {}
    driver.analyzer = Mock()
    driver.analyzer.apply = AsyncMock()
    session = Mock()
    session.usage_totals = {}
    session.send = AsyncMock(return_value=SessionResult(False, "", {}))
    driver.provider = Mock()
    driver.provider.create_session = AsyncMock(return_value=session)
    return driver, session


def test_driver_stops_after_repeated_tool_without_real_progress(game):
    import asyncio
    game._process_msg({"msg":"player","hp":12,"hp_max":20,"turn":100})
    driver, session = _fake_session_driver(game)
    asyncio.run(driver.run_game_session())
    assert session.send.await_count == 3
    assert not driver.running and game._in_game


def test_driver_resolves_death_before_any_new_model_request(game):
    import asyncio
    game._process_msg({"msg":"player","hp":0,"hp_max":33})
    game._process_msg({"msg":"msgs","messages":[{"text":"You die..."}]})
    game._process_msg({"msg":"ui-push","type":"game-over"})
    game._ws = MagicMock()
    game._ws.recv_messages.side_effect = [[], [{"msg":"game_ended","reason":"dead"},{"msg":"go_lobby"}]]
    driver, session = _fake_session_driver(game)
    asyncio.run(driver.run_game_session())
    assert session.send.await_count == 0
    assert game.is_dead and not game._in_game and game._deaths == 1
