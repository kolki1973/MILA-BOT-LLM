#!/usr/bin/env python3
"""DCSS game tools - provider-agnostic tool definitions."""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Callable
from pydantic import BaseModel, Field

from dcss_ai.game import DCSSGame
from dcss_ai.game.protocol import SPECIES_CHOICES, BACKGROUND_CHOICES, SLOT_DESCRIPTION, item_letter
from dcss_ai.providers.base import write_monologue


# --- Tool parameter models (internal validation) ---

class EmptyParams(BaseModel):
    pass

class DirectionParams(BaseModel):
    direction: str = Field(description="Direction: n/s/e/w/ne/nw/se/sw")

class SlotParams(BaseModel):
    key: str = Field(description=SLOT_DESCRIPTION)

class SlotDirectionParams(BaseModel):
    key: str = Field(description=SLOT_DESCRIPTION)
    direction: str = Field(description="Direction: n/s/e/w/ne/nw/se/sw")

class SlotOptionalDirectionParams(BaseModel):
    key: str = Field(description=SLOT_DESCRIPTION)
    direction: str = Field(default="", description="Direction: n/s/e/w/ne/nw/se/sw (optional)")

class OptionalSlotParams(BaseModel):
    key: str = Field(default="", description=SLOT_DESCRIPTION)

class SpellParams(BaseModel):
    key: str = Field(description="Spell slot letter")
    direction: str = Field(default="", description="Direction to cast: n/s/e/w/ne/nw/se/sw (optional)")

class OverlayParams(BaseModel):
    thought: str = Field(default="", description="Brief one-liner about what you're thinking (shown to stream viewers)")

class StartGameParams(BaseModel):
    species_key: str = Field(default="b", description=SPECIES_CHOICES)
    background_key: str = Field(default="j", description=BACKGROUND_CHOICES)
    weapon_key: str = Field(default="", description="Weapon key if prompted (a/b/etc, leave empty for auto)")


def _make_handler(dcss: DCSSGame, method_name: str, param_model: type, *args, **kwargs) -> Callable:
    """Create a handler function that validates params and calls a DCSS method."""
    def handler(params_dict: Dict[str, Any]) -> str:
        # Validate parameters using Pydantic model
        params = param_model(**params_dict)

        # Call the DCSS method
        method = getattr(dcss, method_name)

        if param_model == EmptyParams:
            result = method(*args, **kwargs)
        elif hasattr(params, 'direction') and hasattr(params, 'key'):
            # SlotDirectionParams or SlotOptionalDirectionParams
            if params.direction:
                result = method(params.key, params.direction, *args, **kwargs)
            else:
                result = method(params.key, *args, **kwargs)
        elif hasattr(params, 'direction'):
            # DirectionParams or SpellParams
            if hasattr(params, 'key'):
                # SpellParams
                if params.direction:
                    result = method(params.key, params.direction, *args, **kwargs)
                else:
                    result = method(params.key, *args, **kwargs)
            else:
                # DirectionParams
                result = method(params.direction, *args, **kwargs)
        elif hasattr(params, 'key'):
            # SlotParams or OptionalSlotParams
            result = method(params.key, *args, **kwargs)
        elif hasattr(params, 'radius'):
            # MapParams
            result = method(radius=params.radius, *args, **kwargs)
        elif hasattr(params, 'n'):
            # MessagesParams
            result = method(n=params.n, *args, **kwargs)
        elif hasattr(params, 'thought'):
            # OverlayParams
            result = method(params.thought, *args, **kwargs)
        elif hasattr(params, 'cause'):
            # DeathParams
            result = method(params.cause, *args, **kwargs)
        elif hasattr(params, 'species_key'):
            # StartGameParams
            result = method(params.species_key, params.background_key, params.weapon_key, *args, **kwargs)
        else:
            # Should not happen
            raise ValueError(f"Unknown parameter model: {param_model}")

        # Format result
        if isinstance(result, list):
            return "\n".join(result) if result else getattr(handler, '_default_msg', "Done.")
        elif result is None:
            return getattr(handler, '_default_msg', "Done.")
        else:
            return str(result)

    return handler


def _use_item_handler(dcss: DCSSGame, key: str) -> str:
    """Use the exact 0.35 inventory reference; category letters may overlap."""
    resolved = dcss.resolve_item(key)
    if not resolved:
        return f"No item with inventory reference {key!r}."
    index, item = resolved
    letter = item_letter(index, item)
    base_type = item.get("base_type")
    if item.get("useless"):
        return f"{item.get('name', 'Item')} is currently unusable."
    if base_type in (0, 9):
        return dcss.wield(letter)
    if base_type == 2:
        return dcss.wear(letter)
    if base_type == 7:
        return dcss.quaff(letter)
    if base_type == 5:
        return dcss.read_scroll(letter)
    if base_type == 6:
        return dcss.put_on_jewelry(letter)
    if base_type == 3:
        return dcss.zap_wand(key)
    if base_type in (11, 18):
        return dcss.evoke(letter)
    return f"Can't use {item.get('name', 'item')} directly (type {base_type})."


def _format_item_result(result):
    return "\n".join(result) if isinstance(result, list) and result else ("Done." if isinstance(result, list) else str(result))


def _navigate(dcss: DCSSGame, target: str) -> str:
    """Pathfind to target and move one step."""
    if dcss._current_menu or dcss._current_popup:
        dcss.dismiss()
    result = dcss.path_toward(target)
    if not result.startswith("Move "):
        return result  # Error message
    # Extract direction from "Move sw (path to upstairs, 15 tiles away)"
    direction = result.split()[1]
    move_result = dcss.move(direction)
    msg = " ".join(move_result) if isinstance(move_result, list) else str(move_result)
    # If moving triggered a shop menu, dismiss it and report
    if dcss._current_menu:
        dcss.dismiss()
        return f"[Navigating to {target}: moved {direction} but hit a shop. Dismissed and continuing.]"
    return f"[Navigating to {target}: moved {direction}] {msg}"


def build_tools(dcss: DCSSGame, knowledge_base=None) -> List[Dict[str, Any]]:
    """Build provider-agnostic tool definitions.

    Returns a list of tool dicts with: name, description, parameters, handler.
    Each handler takes a dict of params and returns a string.
    """

    # Tools that don't change game state — no need to re-inject state after
    FREE_ACTIONS = {
        "get_landmarks", "write_note", "read_notes", "rip_page", "examine",
        "read_ui", "select_menu_item", "dismiss", "respond", "choose_stat",
        "narrate", "new_attempt", "record_win", "start_game", "suggest",
    }

    # Track last knowledge place for refresh logic
    _kb_state = {"last_place": None, "last_context": ""}

    tools = []

    # --- State queries (free, no turn cost) ---

    tools.append({
        "name": "get_landmarks",
        "description": "Find stairs, altars, and other notable features on the explored map. Shows direction and distance from current position. Use this to navigate to known stairs instead of wandering.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": lambda params: dcss.get_landmarks()
    })

    tools.append({
        "name": "write_note",
        "description": "Write a note to your notepad. Notes are organized by page (default: current floor like 'D:1'). Use 'general' for cross-floor notes. Survives context compaction.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Note text"},
                "page": {"type": "string", "description": "Page name (default: current floor, e.g. 'D:1')", "default": ""}
            },
            "required": ["text"]
        },
        "handler": lambda params: dcss.write_note(params["text"], params.get("page", ""))
    })

    tools.append({
        "name": "read_notes",
        "description": "Read your notepad. Shows all pages by default, or specify a page name. Call after compaction to reorient.",
        "parameters": {
            "type": "object",
            "properties": {
                "page": {"type": "string", "description": "Page name to read (blank = all pages)", "default": ""}
            },
            "required": []
        },
        "handler": lambda params: dcss.read_notes(params.get("page", ""))
    })

    tools.append({
        "name": "rip_page",
        "description": "Remove a page from the notepad. Use when the notes are no longer relevant (e.g. fully cleared floor, bought everything from a shop).",
        "parameters": {
            "type": "object",
            "properties": {
                "page": {"type": "string", "description": "Page name to remove (e.g. 'D:1')"}
            },
            "required": ["page"]
        },
        "handler": lambda params: dcss.rip_page(params["page"])
    })

    tools.append({
        "name": "examine",
        "description": "Examine/describe an inventory item by slot letter. Shows stats and details.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": SLOT_DESCRIPTION}
            },
            "required": ["key"]
        },
        "handler": _make_handler(dcss, "examine", SlotParams)
    })
    tools[-1]["handler"]._default_msg = "No description."

    # --- Movement & exploration ---

    tools.append({
        "name": "move",
        "description": "Move one step in a direction. Moving into an enemy = melee attack.",
        "parameters": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "description": "Direction: n/s/e/w/ne/nw/se/sw"}
            },
            "required": ["direction"]
        },
        "handler": _make_handler(dcss, "move", DirectionParams)
    })

    # Set default messages for handlers
    move_handler = tools[-1]["handler"]
    move_handler._default_msg = "Moved."

    tools.append({
        "name": "navigate",
        "description": "Pathfind and move one step toward a landmark (BFS). Use when fleeing to stairs or heading to an altar — handles wall navigation automatically. Call repeatedly to keep moving.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Target landmark: 'upstairs', 'downstairs', or 'altar'", "default": "upstairs"}
            },
            "required": []
        },
        "handler": lambda params: _navigate(dcss, params.get("target", "upstairs"))
    })

    tools.append({
        "name": "auto_explore",
        "description": "Auto-explore the current floor. Stops on enemies, items, or fully explored.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "auto_explore", EmptyParams)
    })
    tools[-1]["handler"]._default_msg = "Exploring..."

    tools.append({
        "name": "auto_fight",
        "description": "Auto-fight nearest enemy (Tab). The game may refuse at low HP; consider healing or a safe retreat. For a deliberate adjacent melee strike use move(direction).",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "auto_fight", EmptyParams)
    })
    tools[-1]["handler"]._default_msg = "Fighting..."

    tools.append({
        "name": "auto_play",
        "description": "Autonomous play: loops explore→fight→rest automatically. Returns a report of what happened. Use for routine floor clearing. You keep fine-grained tools for complex decisions. Always stops for: dangerous enemies, status effects, level ups, death. Configure thresholds to control when it gives you back control.",
        "parameters": {
            "type": "object",
            "properties": {
                "hp_threshold": {"type": "integer", "description": "Stop if HP% drops below this (default 50)", "default": 50},
                "max_actions": {"type": "integer", "description": "Max actions before stopping (default 50)", "default": 50},
                "stop_on_items": {"type": "boolean", "description": "Stop when equipment (weapons/armour/jewellery) is found (default true)", "default": True},
                "stop_on_altars": {"type": "boolean", "description": "Stop when a god altar is found (default true)", "default": True},
                "auto_descend": {"type": "boolean", "description": "Automatically descend stairs when floor is clear (default false)", "default": False},
                "max_enemies": {"type": "integer", "description": "Stop when this many non-trivial enemies are nearby (default 3). Trivial-only packs are always fought.", "default": 3},
            },
            "required": []
        },
        "handler": lambda params: dcss.auto_play(
            hp_threshold=params.get("hp_threshold", 50),
            max_actions=params.get("max_actions", 50),
            stop_on_items=params.get("stop_on_items", True),
            stop_on_altars=params.get("stop_on_altars", True),
            auto_descend=params.get("auto_descend", False),
            max_enemies=params.get("max_enemies", 3),
        )
    })

    tools.append({
        "name": "rest",
        "description": "Rest until healed (5). Won't work with enemies nearby.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "rest", EmptyParams)
    })
    tools[-1]["handler"]._default_msg = "Resting..."

    tools.append({
        "name": "wait_turn",
        "description": "Wait one turn in place.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "wait_turn", EmptyParams)
    })
    tools[-1]["handler"]._default_msg = "Waited."

    tools.append({
        "name": "go_upstairs",
        "description": "Ascend to the previous floor. Never use on D:1 without the Orb. If not standing on stairs, auto-travels to the nearest upstairs first. May be interrupted by enemies.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "go_upstairs", EmptyParams)
    })

    tools.append({
        "name": "go_downstairs",
        "description": "Descend to the next floor once exploration is confirmed complete or retreat demands it. If not standing on stairs, auto-travels to the nearest downstairs first. May be interrupted by enemies.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "go_downstairs", EmptyParams)
    })

    # --- Items ---

    tools.append({
        "name": "pickup",
        "description": "Pick up items on the ground.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "pickup", EmptyParams)
    })
    tools[-1]["handler"]._default_msg = "Picked up."

    tools.append({
        "name": "use_item",
        "description": "Use an item from inventory by exact reference (gear letter or consumable:<letter>). Automatically determines the appropriate action: wield weapons, wear armour, quaff potions, read scrolls, evoke misc items, put on jewelry, remove jewelry, or take off armour.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": SLOT_DESCRIPTION}
            },
            "required": ["key"]
        },
        "handler": lambda params: _format_item_result(_use_item_handler(dcss, params["key"]))
    })

    tools.append({
        "name": "drop_item",
        "description": "Drop a gear item by inventory letter; consumables use a separate menu category.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": SLOT_DESCRIPTION}
            },
            "required": ["key"]
        },
        "handler": _make_handler(dcss, "drop", SlotParams)
    })
    tools[-1]["handler"]._default_msg = "Dropped."

    def _unequip_handler(params_dict):
        key = params_dict.get("key", "")
        resolved = dcss.resolve_item(key)
        if not resolved:
            return f"No item with inventory reference {key!r}."
        index, item = resolved
        letter = item_letter(index, item)
        base_type = item.get("base_type")
        # For armour/jewellery the player delta does not expose a general
        # equipped boolean. Let the server validate the removal command.
        if base_type == 2:
            return dcss.take_off_armour(letter)
        if base_type == 6:
            return dcss.remove_jewelry(letter)
        if base_type in (0, 9) and index == dcss._weapon_index:
            return dcss.wield("-")
        return f"Can't unequip {item.get('name', 'item')}."
    tools.append({
        "name": "unequip",
        "description": "Take off or unwield an equipped item by slot letter. Use when swapping gear.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": SLOT_DESCRIPTION}
            },
            "required": ["key"]
        },
        "handler": lambda params: _format_item_result(_unequip_handler(params))
    })

    tools.append({
        "name": "zap_wand",
        "description": "Zap a wand by exact inventory reference, optionally in a direction.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": SLOT_DESCRIPTION},
                "direction": {"type": "string", "description": "Direction: n/s/e/w/ne/nw/se/sw (optional)", "default": ""}
            },
            "required": ["key"]
        },
        "handler": _make_handler(dcss, "zap_wand", SlotOptionalDirectionParams)
    })
    tools[-1]["handler"]._default_msg = "Zapped."

    tools.append({
        "name": "throw_item",
        "description": "Throw/fire an item at an enemy. Requires slot letter and direction.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": SLOT_DESCRIPTION},
                "direction": {"type": "string", "description": "Direction: n/s/e/w/ne/nw/se/sw"}
            },
            "required": ["key", "direction"]
        },
        "handler": _make_handler(dcss, "throw_item", SlotDirectionParams)
    })
    tools[-1]["handler"]._default_msg = "Thrown."

    # --- Combat & abilities ---

    tools.append({
        "name": "use_ability",
        "description": "Use a god/species ability by key. a=Berserk, b=Trog's Hand, c=Brothers in Arms.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Ability key (a-z)"}
            },
            "required": ["key"]
        },
        "handler": _make_handler(dcss, "use_ability", SlotParams)
    })
    tools[-1]["handler"]._default_msg = "Used ability."

    tools.append({
        "name": "cast_spell",
        "description": "Cast a spell by key, optionally in a direction.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Spell slot letter"},
                "direction": {"type": "string", "description": "Direction to cast: n/s/e/w/ne/nw/se/sw (optional)", "default": ""}
            },
            "required": ["key"]
        },
        "handler": _make_handler(dcss, "cast_spell", SpellParams)
    })
    tools[-1]["handler"]._default_msg = "Cast spell."

    tools.append({
        "name": "pray",
        "description": "Pray at an altar.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": _make_handler(dcss, "pray", EmptyParams)
    })
    tools[-1]["handler"]._default_msg = "Prayed."

    # --- Interface ---

    tools.append({
        "name": "respond",
        "description": "Respond to a game prompt or targeting: yes, no, escape, confirm (Enter), or n/s/e/w/ne/nw/se/sw while targeting.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "yes / no / escape / confirm / direction while targeting"}
            },
            "required": ["action"]
        },
        "handler": lambda params: dcss.respond(params["action"])
    })

    tools.append({
        "name": "choose_stat",
        "description": "Choose which stat to increase on level up. Called when you see 'Increase (S)trength, (I)ntelligence, or (D)exterity?'. Pick based on your build: melee→s, caster→i, hybrid→depends.",
        "parameters": {
            "type": "object",
            "properties": {
                "stat": {"type": "string", "description": "s (Strength), i (Intelligence), or d (Dexterity)"}
            },
            "required": ["stat"]
        },
        "handler": lambda params: dcss.choose_stat(params["stat"])
    })

    # --- Overlay & stats ---

    # --- UI interaction ---

    tools.append({
        "name": "read_ui",
        "description": (
            "Read the currently open UI element (menu or popup). Returns title, items, "
            "and content. Works for shops, spell lists, item descriptions, god info, etc."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": lambda params: dcss.read_ui()
    })

    tools.append({
        "name": "select_menu_item",
        "description": (
            "Press a hotkey letter in the current menu to select/toggle an item. "
            "For shops: press letter to toggle selection, then Enter to confirm purchase. "
            "For other menus: press the letter to choose that option."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "The hotkey letter to press (e.g. 'a', 'b', 'Enter')"}
            },
            "required": ["key"]
        },
        "handler": lambda params: dcss.select_menu_item(params["key"])
    })

    tools.append({
        "name": "dismiss",
        "description": "Dismiss/close the current UI element (menu or popup) by pressing Escape.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": lambda params: dcss.dismiss()
    })

    tools.append({
        "name": "new_attempt",
        "description": "Start a new game attempt. Call before start_game. Increments attempt counter on overlay.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": lambda params: ("Game already active; continue playing." if dcss._in_game else (dcss.new_attempt(), f"Attempt #{dcss._attempt} started.")[1])
    })

    tools.append({
        "name": "record_win",
        "description": "Record a win. Call when you escape with the Orb.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        },
        "handler": lambda params: (dcss.record_win(), f"Win #{dcss._wins} recorded!")[1]
    })

    # --- Narration ---

    narrate_interval = int(os.environ.get("DCSS_NARRATE_INTERVAL", "5"))
    if narrate_interval > 0:
        tools.append({
            "name": "narrate",
            "description": "Share your thoughts with stream viewers. MUST be called at least once every 5 actions. Think out loud: what do you see, what's your plan, what worries you, what excites you.",
            "parameters": {
                "type": "object",
                "properties": {
                    "thought": {"type": "string", "description": "Your inner monologue for viewers. Be natural, opinionated, and conversational. 2-3 sentences."}
                },
                "required": ["thought"]
            },
            "handler": lambda params: (write_monologue(params.get('thought', '')), setattr(dcss, '_actions_since_narrate', 0), sys.stdout.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{int(time.time()*1000)%1000:03d} 💭 {params.get('thought', '')}\n"), sys.stdout.flush(), "[Narrated]")[4]
        })

    # --- Feedback ---

    def _submit_feedback(params):
        feedback_file = Path(__file__).parent.parent / "feedback.jsonl"
        import json
        from datetime import datetime
        entry = {
            "timestamp": datetime.now().isoformat(),
            "category": params.get("category", "general"),
            "message": params.get("message", ""),
            "context": {
                "place": f"{dcss._place}:{dcss._depth}" if dcss._place else None,
                "xl": dcss._xl,
                "species": getattr(dcss, '_species', None),
            }
        }
        with open(feedback_file, "a") as f:
            f.write(json.dumps(entry) + "\n")
        return "[Feedback logged. Thanks!]"

    tools.append({
        "name": "suggest",
        "description": "Submit a feature request or bug report to the developers. Use when you wish a tool worked differently, want a new parameter, or notice something broken about your interface.",
        "parameters": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "Category: feature, bug, tool, balance, other", "default": "feature"},
                "message": {"type": "string", "description": "Your suggestion or bug report. Be specific about what you want and why."},
            },
            "required": ["message"]
        },
        "handler": _submit_feedback
    })

    # --- Game lifecycle ---

    tools.append({
        "name": "start_game",
        "description": "Start a new DCSS game. Default: Minotaur Berserker (species=b, bg=j, weapon selected automatically if omitted). Loads an existing save if present; never replaces an active character.",
        "parameters": {
            "type": "object",
            "properties": {
                "species_key": {"type": "string", "description": SPECIES_CHOICES, "default": "b"},
                "background_key": {"type": "string", "description": BACKGROUND_CHOICES, "default": "j"},
                "weapon_key": {"type": "string", "description": "Weapon key if prompted (a/b/etc, leave empty for auto)", "default": ""}
            },
            "required": []
        },
        "handler": _make_handler(dcss, "start_game", StartGameParams)
    })

    # Wrap turn-consuming tool handlers to auto-append game state
    def _wrap_with_state(name, original_handler):
        def wrapped(params):
            result = original_handler(params)
            if dcss._is_dead or not dcss._in_game:
                return result
            state = dcss.get_state_text()
            # Auto-update overlay
            try:
                dcss.update_overlay()
            except Exception:
                pass
            parts = [result, f"\n\n[Game State]\n{state}"]
            # Inject knowledge when place changes
            if knowledge_base:
                try:
                    place = f"{dcss._place}:{dcss._depth}" if dcss._place else None
                    xl = dcss._xl
                    if place != _kb_state["last_place"]:
                        _kb_state["last_context"] = knowledge_base.get_knowledge_for_context(place, xl)
                        _kb_state["last_place"] = place
                    if _kb_state["last_context"]:
                        parts.append(f"\n\n[Knowledge]\n{_kb_state['last_context']}")
                except Exception:
                    pass
            return "".join(parts)
        # Preserve any attributes from original handler
        for attr in ('_default_msg',):
            if hasattr(original_handler, attr):
                setattr(wrapped, attr, getattr(original_handler, attr))
        return wrapped

    for tool in tools:
        if tool["name"] not in FREE_ACTIONS:
            tool["handler"] = _wrap_with_state(tool["name"], tool["handler"])

    return tools