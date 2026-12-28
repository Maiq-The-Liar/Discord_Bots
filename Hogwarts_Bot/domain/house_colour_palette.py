"""Single source of truth for the new house-colour roles and picker previews."""
from dataclasses import dataclass

@dataclass(frozen=True)
class PaletteEntry:
    key: str
    name: str
    primary: int
    secondary: int | None
    detail: str

# Primary colours retain the relevant House hue. Affinity accents use
# distinctive secondary House colours with a slightly softened saturation.
# Identical order for every House:
# 1 classic solid, 2 deep solid, 3 lighter solid, 4-6 affinities,
# 7 traditional House colours, 8 white/ivory, 9 dark, 10 bright analogous,
# 11 soft/light analogous, 12 rich tonal gradient.
# Hufflepuff's traditional black already fills the black slot, so its dark
# tonal variant uses deep warm brown instead. Each role key stays stable.
_RAW = {
    "Gryffindor": [
        ("scarlet", "Scarlet", 0xD8323D, None, "Classic scarlet"),
        ("garnet", "Garnet", 0xA51C47, None, "Deep jewel red"),
        ("coral", "Coral Flame", 0xF36A55, None, "Bright warm red"),
        ("hufflepuff", "Hufflepuff Affinity", 0xD8323D, 0xF1C234, "Scarlet with vivid gold"),
        ("ravenclaw", "Ravenclaw Affinity", 0xD8323D, 0x4F74D2, "Scarlet with a sapphire-blue accent"),
        ("slytherin", "Slytherin Affinity", 0xD8323D, 0x3AAE66, "Scarlet with an emerald-green accent"),
        ("copper", "Gilded Lion", 0xB92636, 0xD9AA4B, "Traditional Gryffindor scarlet and antique gold"),
        ("frost", "Rose Quartz", 0xE44959, 0xFFF0EE, "Red to ivory"),
        ("shadow", "Crimson Eclipse", 0xE63D52, 0x191219, "Red to near-black"),
        ("phoenix", "Phoenix Fire", 0xB92C24, 0xFF783D, "Crimson to flame orange"),
        ("velvet", "Velvet Rose", 0xA81746, 0xE88AAA, "Ruby to dusty rose"),
        ("ember", "Ember Heart", 0x801A39, 0xF53E44, "Wine red to radiant scarlet"),
    ],
    "Hufflepuff": [
        ("sunflower", "Sunflower", 0xEDB92F, None, "Classic golden yellow"),
        ("amber", "Amber", 0xCE8C1B, None, "Warm honey-gold"),
        ("buttercup", "Buttercup", 0xF5DE87, None, "Soft pale yellow"),
        ("gryffindor", "Gryffindor Affinity", 0xEDB92F, 0xDD464B, "Gold with a vivid scarlet accent"),
        ("ravenclaw", "Ravenclaw Affinity", 0xEDB92F, 0x4484D8, "Gold with a sapphire-blue accent"),
        ("slytherin", "Slytherin Affinity", 0xEDB92F, 0x3DB55E, "Gold with a vivid green accent"),
        ("shadow", "Golden Badger", 0xE9B72E, 0x1C1917, "Traditional Hufflepuff gold and black"),
        ("pearl", "Moonlit Honey", 0xE8B73F, 0xFFFBE9, "Honey to ivory"),
        ("nectar", "Amberwood", 0xE7B232, 0x70401F, "Honey-gold to deep warm brown"),
        ("wheat", "Tangerine Spark", 0xEFB62D, 0xFF7738, "Golden amber to vivid tangerine"),
        ("candle", "Candlelight", 0xECA835, 0xFFE680, "Golden amber to soft sunlit yellow"),
        ("sunbeam", "Burnished Amber", 0xB96B1F, 0xF5BF32, "Rich amber-brown to radiant gold"),
    ],
    "Ravenclaw": [
        ("sapphire", "Sapphire", 0x3878CF, None, "Classic sapphire blue"),
        ("royal", "Royal Blue", 0x3548B7, None, "Deep royal indigo-blue"),
        ("glacier", "Glacier", 0x8CC9EF, None, "Soft icy blue"),
        ("gryffindor", "Gryffindor Affinity", 0x3878CF, 0xD3415C, "Sapphire with a crimson-red accent"),
        ("hufflepuff", "Hufflepuff Affinity", 0x3878CF, 0xE8BE4A, "Sapphire with a vivid golden accent"),
        ("slytherin", "Slytherin Affinity", 0x3878CF, 0x30B56E, "Sapphire with an emerald-green accent"),
        ("bronze", "Bronze Quill", 0x255B9D, 0xAA7954, "Traditional Ravenclaw blue and antique bronze"),
        ("silver", "Silver Wing", 0x428ED8, 0xE9F3FF, "Blue to silver-white"),
        ("shadow", "Midnight Raven", 0x547FE3, 0x13192A, "Blue to near-black"),
        ("ocean", "Ocean Spell", 0x285AC8, 0x46CADF, "Cobalt to aqua"),
        ("storm", "Stormglass", 0x2865BC, 0x9BCDFA, "Storm blue to soft azure"),
        ("nebula", "Astral Nebula", 0x263587, 0x477DE9, "Deep indigo-blue to radiant sapphire"),
    ],
    "Slytherin": [
        ("emerald", "Emerald", 0x29A24B, None, "Classic emerald green"),
        ("malachite", "Malachite", 0x177A47, None, "Deep jewel green"),
        ("sage", "Sage", 0x92BBA0, None, "Soft muted green"),
        ("gryffindor", "Gryffindor Affinity", 0x29A24B, 0xD74751, "Emerald with a vivid scarlet accent"),
        ("hufflepuff", "Hufflepuff Affinity", 0x29A24B, 0xECC738, "Emerald with a bright golden accent"),
        ("ravenclaw", "Ravenclaw Affinity", 0x29A24B, 0x4082DB, "Emerald with a sapphire-blue accent"),
        ("silver", "Silver Serpent", 0x29A24B, 0xBFC8D2, "Traditional Slytherin emerald green and cool silver"),
        ("mist", "Verdant Mist", 0x35A76C, 0xF0FFF3, "Green to near-white mint"),
        ("shadow", "Forbidden Forest", 0x39BB79, 0x171D1B, "Green to near-black"),
        ("lagoon", "Jade Lagoon", 0x14A86B, 0x36C8BF, "Jade to turquoise"),
        ("basilisk", "Basilisk", 0x3CBB63, 0xB5E56B, "Vibrant green to light spring green"),
        ("venom", "Venom", 0x14714E, 0x0BCB66, "Deep jade to radiant green"),
    ],
}

PALETTES = {
    house: tuple(PaletteEntry(f"colour_v2_{house.lower()}_{slug}", name, primary, secondary, detail)
                 for slug, name, primary, secondary, detail in rows)
    for house, rows in _RAW.items()
}
PALETTE_BY_KEY = {entry.key: entry for entries in PALETTES.values() for entry in entries}
COLOUR_MENU_KEYS = tuple(f"{house.lower()}_colors" for house in PALETTES)
COLOUR_ROLE_KEYS = frozenset(PALETTE_BY_KEY)
REMOVE_COLOUR = "remove_colour"
ENHANCED_COLOURS_FEATURE = "ENHANCED_ROLE_COLORS"

def migration_state_key(guild_id: int) -> str:
    return f"house_colour_palette_v2:{guild_id}"
