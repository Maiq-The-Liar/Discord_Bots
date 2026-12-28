"""Persistent Discord dropdown for one house; dispatched by stable custom_id."""
import discord
from domain.house_colour_palette import PALETTES, REMOVE_COLOUR

class HouseColourSelect(discord.ui.Select):
    def __init__(self, house: str, handler):
        self.house = house
        self.handler = handler
        options = [
            discord.SelectOption(
                label=entry.name,
                value=entry.key,
                description=entry.detail,
            )
            for entry in PALETTES[house]
        ]
        options.append(discord.SelectOption(label="Remove my colour", value=REMOVE_COLOUR,
                                            description="Return to your normal House colour"))
        super().__init__(custom_id=f"hogwarts:colour:v2:{house.lower()}",
                         placeholder=f"Choose your {house} colour…",
                         min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        # Read this interaction's value before awaiting (the persistent view is shared).
        value = self.values[0]
        await self.handler(interaction, self.house, value)

class HouseColourView(discord.ui.View):
    def __init__(self, house: str, handler):
        super().__init__(timeout=None)
        self.add_item(HouseColourSelect(house, handler))
