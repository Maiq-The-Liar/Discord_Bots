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
# Order: three solids, three affinities, white/black, four signature gradients.
_RAW = {
    "Gryffindor": [
        ("scarlet", "Scarlet", 0xD8323D, None, "Classic scarlet"),
        ("garnet", "Garnet", 0xA51C47, None, "Deep jewel red"),
        ("coral", "Coral Flame", 0xF36A55, None, "Bright warm red"),
        ("hufflepuff", "Hufflepuff Affinity", 0xD8323D, 0xF1C234, "Scarlet with vivid gold"),
        ("ravenclaw", "Ravenclaw Affinity", 0xD8323D, 0x4F74D2, "Scarlet with a sapphire-blue accent"),
        ("slytherin", "Slytherin Affinity", 0xD8323D, 0x3AAE66, "Scarlet with an emerald-green accent"),
        ("frost", "Rose Quartz", 0xE44959, 0xFFF0EE, "Red to ivory"),
        ("shadow", "Crimson Eclipse", 0xE63D52, 0x191219, "Red to near-black"),
        ("phoenix", "Phoenix Fire", 0xB92C24, 0xFF783D, "Crimson to flame orange"),
        ("velvet", "Velvet Rose", 0xA81746, 0xE88AAA, "Ruby to dusty rose"),
        ("ember", "Ember Heart", 0x801A39, 0xF53E44, "Wine red to radiant scarlet"),
        ("copper", "Burnished Copper", 0xB93C43, 0xD49172, "Red to warm copper"),
    ],
    "Hufflepuff": [
        ("sunflower", "Sunflower", 0xEDB92F, None, "Classic golden yellow"),
        ("amber", "Amber", 0xCE8C1B, None, "Warm honey-gold"),
        ("buttercup", "Buttercup", 0xF5DE87, None, "Soft pale yellow"),
        ("gryffindor", "Gryffindor Affinity", 0xEDB92F, 0xDD464B, "Gold with a vivid scarlet accent"),
        ("ravenclaw", "Ravenclaw Affinity", 0xEDB92F, 0x4484D8, "Gold with a sapphire-blue accent"),
        ("slytherin", "Slytherin Affinity", 0xEDB92F, 0x3DB55E, "Gold with a vivid green accent"),
        ("pearl", "Moonlit Honey", 0xE8B73F, 0xFFFBE9, "Honey to ivory"),
        ("shadow", "Golden Badger", 0xE9B72E, 0x1C1917, "Golden yellow to near-black"),
        ("nectar", "Apricot Nectar", 0xF4C44C, 0xF59358, "Yellow to apricot"),
        ("candle", "Candlelight", 0xD98B1F, 0xF8E8A1, "Amber to buttery light"),
        ("wheat", "Autumn Harvest", 0xD9A535, 0x9C622D, "Wheat gold to caramel"),
        ("sunbeam", "Sunbeam", 0xF6D02F, 0xE7F39C, "Bright yellow to lemon-lime"),
    ],
    "Ravenclaw": [
        ("sapphire", "Sapphire", 0x3878CF, None, "Classic sapphire blue"),
        ("royal", "Royal Blue", 0x4B54CB, None, "Rich indigo-blue"),
        ("glacier", "Glacier", 0x8CC9EF, None, "Soft icy blue"),
        ("gryffindor", "Gryffindor Affinity", 0x3878CF, 0xD3415C, "Sapphire with a crimson-red accent"),
        ("hufflepuff", "Hufflepuff Affinity", 0x3878CF, 0xE8BE4A, "Sapphire with a vivid golden accent"),
        ("slytherin", "Slytherin Affinity", 0x3878CF, 0x30B56E, "Sapphire with an emerald-green accent"),
        ("silver", "Silver Wing", 0x428ED8, 0xE9F3FF, "Blue to silver-white"),
        ("shadow", "Midnight Raven", 0x547FE3, 0x13192A, "Blue to near-black"),
        ("nebula", "Astral Nebula", 0x416DDC, 0xA48BEA, "Blue to lavender"),
        ("ocean", "Ocean Spell", 0x285AC8, 0x46CADF, "Cobalt to aqua"),
        ("storm", "Stormglass", 0x405D9E, 0x9AB9CB, "Storm blue to mist"),
        ("bronze", "Bronze Quill", 0x255B9D, 0xAA7954, "Deep blue to antique bronze"),
    ],
    "Slytherin": [
        ("emerald", "Emerald", 0x29A24B, None, "Classic emerald green"),
        ("malachite", "Malachite", 0x00C878, None, "Bright jewel green"),
        ("sage", "Sage", 0x92BBA0, None, "Soft muted green"),
        ("gryffindor", "Gryffindor Affinity", 0x29A24B, 0xD74751, "Emerald with a vivid scarlet accent"),
        ("hufflepuff", "Hufflepuff Affinity", 0x29A24B, 0xECC738, "Emerald with a bright golden accent"),
        ("ravenclaw", "Ravenclaw Affinity", 0x29A24B, 0x4082DB, "Emerald with a sapphire-blue accent"),
        ("silver", "Silver Serpent", 0x29A24B, 0xE5EBEA, "Green to silver-white"),
        ("shadow", "Forbidden Forest", 0x39BB79, 0x171D1B, "Green to near-black"),
        ("basilisk", "Basilisk", 0x178B55, 0xB9DB40, "Forest green to chartreuse"),
        ("mist", "Verdant Mist", 0x35A76C, 0xA3F3CF, "Green to mint"),
        ("venom", "Venom", 0x0BCB66, 0x14714E, "Vivid green to deep jade"),
        ("lagoon", "Jade Lagoon", 0x14A86B, 0x36C8BF, "Jade to turquoise"),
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
