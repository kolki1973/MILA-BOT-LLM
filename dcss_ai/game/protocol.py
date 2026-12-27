"""DCSS 0.35 WebTiles protocol constants (release 0.35.0)."""

# Derived from the 0.35 newgame-choice payload, not the former 0.34 hotkeys.
SPECIES_CHOICES = (
    "Species key (0.35): a=Gnoll, b=Minotaur, c=Merfolk, d=Gargoyle, "
    "e=Mountain Dwarf, f=Draconian, g=Troll, h=Deep Elf, i=Barachi, "
    "j=Human, k=Revenant, l=Kobold, m=Demonspawn, n=Djinni, o=Oni, "
    "p=Spriggan, q=Tengu, r=Coglin, s=Gale Centaur, t=Vine Stalker, "
    "u=Poltergeist, v=Demigod, w=Formicid, x=Naga, y=Octopode, z=Felid, A=Mummy"
)
BACKGROUND_CHOICES = (
    "Background key (0.35): a=Fighter, b=Gladiator, c=Monk, d=Hunter, "
    "e=Brigand, f=Warper, g=Hexslinger, h=Enchanter, i=Reaver, j=Berserker, "
    "k=Cinder Acolyte, l=Chaos Knight, m=Artificer, n=Wanderer, o=Delver, "
    "p=Shapeshifter, q=Stalker, r=Mystic, s=Hedge Wizard, t=Conjurer, "
    "u=Summoner, v=Necromancer, w=Forgewright, x=Fire Elementalist, "
    "y=Ice Elementalist, z=Air Elementalist, A=Earth Elementalist, B=Alchemist"
)

GEAR_LIMIT = 52
INVENTORY_LIMIT = 127
SLOT_DESCRIPTION = (
    "Exact inventory reference from state: gear a-z/A-Z, "
    "or consumable:<letter> (for scrolls, potions, wands, etc.)"
)
LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

# defines.h, tile-flags.h
MODE_NORMAL = 0
MODE_COMMAND = 1
TARGET_MODES = (2, 3, 4)
MODE_MORE = 5
MODE_MACRO = 6
MODE_PROMPT = 7
MODE_YESNO = 8
BG_NOT_VISIBLE = 0x00020000 | 0x00040000 | 0x02000000


def tile_flags(value: int | list[int]) -> int:
    """JS WebTiles sends signed 32-bit words, or [low, high]."""
    if isinstance(value, list) and len(value) == 2:
        low, high = value
        return ((high & 0xFFFFFFFF) << 32) | (low & 0xFFFFFFFF)
    return int(value) & 0xFFFFFFFF


def item_letter(index: int, data: dict) -> str | None:
    letter = data.get("letter")
    if isinstance(letter, int) and 0 <= letter <= 127:
        letter = chr(letter)
    if isinstance(letter, str) and len(letter) == 1 and letter in LETTERS:
        return letter
    # In 0.35 the gear index equals its letter, but consumable indices do not.
    if 0 <= index < GEAR_LIMIT:
        return LETTERS[index]
    return None


def inventory_ref(index: int, data: dict) -> str | None:
    letter = item_letter(index, data)
    if letter is None:
        return None
    return letter if index < GEAR_LIMIT else f"consumable:{letter}"


# dungeon-feature-type.h with TAG_MAJOR_VERSION == 34 in release 0.35.0.
UP_STAIRS = frozenset((46, 47, 48))
DOWN_STAIRS = frozenset((42, 43, 44))
ALTARS = frozenset((*range(103, 122), 130, 160, 161, 162, 165, 166, 167,
                    168, 170, 195))
WALLS = frozenset((*range(5, 14), 14, 218))
TERRAIN_NAMES = {
    0: "unseen", 1: "door", 2: "runed door", 3: "sealed door",
    30: "lava", 31: "deep water", 32: "water", 33: "floor", 34: "open door",
    40: "shop", 45: "escape hatch down", 49: "escape hatch up",
    60: "dungeon exit", 134: "sealed upstairs", 135: "sealed downstairs",
    176: "door", 177: "open door", 178: "runed door", 179: "sealed door",
    196: "floor", 197: "floor", 213: "floor",
    **{f: "upstairs" for f in UP_STAIRS},
    **{f: "downstairs" for f in DOWN_STAIRS},
    **{f: "altar" for f in ALTARS},
    **{f: "wall" for f in WALLS},
}
