from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import discord

from domain.role_registry import HOUSE_NAMES, get_role_definition
from domain.house_colour_palette import PALETTES, COLOUR_MENU_KEYS, COLOUR_ROLE_KEYS
from bot.colour_picker import HouseColourView
from domain.reaction_role_registry import (
    ReactionRoleGroup,
    ReactionRoleOption,
    get_reaction_role_group,
    get_reaction_role_groups,
)
from repositories.guild_role_repository import GuildRoleRepository
from repositories.reaction_role_repository import ReactionRoleRepository
from repositories.bot_state_repository import BotStateRepository
from services.role_service import RoleService


class ReactionRoleService:
    AGE_RESTRICTION_ALERT_CHANNEL_KEY_PREFIX = "age_restriction_alert_channel:"
    AGE_RESTRICTION_ALERT_USER_ID = 310826348409257985

    def __init__(
        self,
        bot,
        reaction_repo: ReactionRoleRepository,
        guild_role_repo: GuildRoleRepository,
    ):
        self.bot = bot
        self.reaction_repo = reaction_repo
        self.role_service = RoleService(guild_role_repo)
        self.roles_image_dir = Path(__file__).resolve().parents[1] / "resources" / "roles"

    async def setup_channel(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        colour_handler,
    ) -> dict[str, int]:
        if not self.role_service.colours_active(guild.id):
            raise ValueError("Run /overhaul_colours confirm:True first to activate the new House palette.")
        result = await self.role_service.sync_all_managed_roles(guild)
        if result["failed"]:
            raise ValueError("Role sync failed: " + "; ".join(result["failed"]))
        await self.reconcile_guild_memberships(guild)
        self.reaction_repo.set_channel(guild.id, channel.id)

        deleted = await self._clear_channel(channel)
        self.reaction_repo.clear_message_mappings(guild.id)

        posted = 0
        for group in get_reaction_role_groups():
            if group.house_name:
                files, embeds = self.build_colour_payload(guild, group)
                message = await channel.send(files=files, embeds=embeds,
                    view=HouseColourView(group.house_name, colour_handler),
                    allowed_mentions=discord.AllowedMentions.none())
                self.reaction_repo.add_message_mapping(guild.id, group.key, channel.id, message.id)
                posted += 1
                continue
            file, embeds = self.build_message_payload(guild, group.key)
            message = await channel.send(
                file=file,
                embeds=embeds,
                allowed_mentions=discord.AllowedMentions(roles=True, users=False, everyone=False),
            )
            self.reaction_repo.add_message_mapping(guild.id, group.key, channel.id, message.id)

            for option in group.options:
                try:
                    await message.add_reaction(self._emoji_for_reaction(option))
                except discord.HTTPException:
                    pass

            posted += 1

        return {"deleted_messages": deleted, "posted_messages": posted}

    def build_message_payload(self, guild: discord.Guild, group_key: str) -> tuple[discord.File, list[discord.Embed]]:
        group = get_reaction_role_group(group_key)

        banner_path = self.roles_image_dir / group.banner_filename
        file = discord.File(banner_path, filename=group.banner_filename)

        banner_embed = discord.Embed(color=0x2F3136)
        banner_embed.set_image(url=f"attachment://{group.banner_filename}")

        text_embed = discord.Embed(
            description=self._build_description(guild, group),
            color=0x2F3136,
        )
        text_embed.set_footer(text="Select multiple" if group.multi_select else "Select only one")

        return file, [banner_embed, text_embed]

    def colour_embeds(self, guild, group):
        house = group.house_name
        banner = discord.Embed(color=PALETTES[house][0].primary)
        banner.set_image(url=f"attachment://{group.banner_filename}")
        counts = self.reaction_repo.count_memberships_for_group(guild.id, group.key)
        lines = []
        for entry in PALETTES[house]:
            role = self.role_service.get_role(guild, entry.key)
            name = role.mention if role else entry.name
            lines.append(f"{name} — `{counts.get(entry.key, 0)}`")
        body = discord.Embed(
            title=f"{house} • Colour Collection",
            description="Choose one colour from the dropdown. Affinities express a connection to another House without changing your House.\n\n" + "\n".join(lines),
            color=PALETTES[house][0].primary,
        )
        body.set_footer(text="12 colours • 3 solids • 9 gradients | Select one or remove your colour")
        return [banner, body]

    def build_colour_payload(self, guild, group):
        files = [
            discord.File(self.roles_image_dir / group.banner_filename, filename=group.banner_filename),
        ]
        return files, self.colour_embeds(guild, group)

    def _colour_channel(self, guild, group, fallback_channel=None):
        mapping = self.reaction_repo.get_message_mapping_for_group(guild.id, group.key)
        channel = guild.get_channel(int(mapping["channel_id"])) if mapping else None
        if not isinstance(channel, discord.TextChannel):
            channel = fallback_channel
        if not isinstance(channel, discord.TextChannel):
            stored = self.reaction_repo.get_channel(guild.id)
            channel = guild.get_channel(int(stored["channel_id"])) if stored else None
        if not isinstance(channel, discord.TextChannel):
            raise ValueError(f"No role menu channel found for {group.house_name}. Supply channel in the command.")
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages and perms.read_message_history
                and perms.manage_messages and perms.attach_files and perms.embed_links):
            raise ValueError(f"Missing permissions in #{channel.name}: need view/send/history/manage messages/attach files/embed links.")
        return channel, mapping

    async def validate_colour_menus(self, guild, fallback_channel=None):
        # Validate before creating/deleting roles. Never edit another author's message.
        for key in COLOUR_MENU_KEYS:
            group = get_reaction_role_group(key)
            channel, mapping = self._colour_channel(guild, group, fallback_channel)
            if mapping and int(mapping["channel_id"]) == channel.id:
                try:
                    message = await channel.fetch_message(int(mapping["message_id"]))
                except discord.NotFound:
                    continue
                if message.author.id != self.bot.user.id:
                    raise ValueError(f"Stored {group.house_name} colour message was not authored by this bot.")

    async def rebuild_colour_menus(self, guild, colour_handler, fallback_channel=None):
        posted = 0
        for key in COLOUR_MENU_KEYS:
            group = get_reaction_role_group(key)
            channel, mapping = self._colour_channel(guild, group, fallback_channel)
            message = None
            if mapping and int(mapping["channel_id"]) == channel.id:
                try:
                    message = await channel.fetch_message(int(mapping["message_id"]))
                except discord.NotFound:
                    pass
            if message and message.author.id != self.bot.user.id:
                raise ValueError(f"Stored {group.house_name} colour message is not owned by this bot.")
            files, embeds = self.build_colour_payload(guild, group)
            view = HouseColourView(group.house_name, colour_handler)
            if message is None:
                message = await channel.send(files=files, embeds=embeds, view=view,
                                             allowed_mentions=discord.AllowedMentions.none())
            else:
                await message.edit(attachments=files, embeds=embeds, view=view,
                                   allowed_mentions=discord.AllowedMentions.none())
                # Remove the obsolete numbered reactions after the picker is replaced.
                if message.reactions:
                    await message.clear_reactions()
            self.reaction_repo.add_message_mapping(guild.id, key, channel.id, message.id)
            posted += 1
        return posted

    async def reconcile_colour_memberships(self, guild):
        rows = []
        roles_by_id = {
            role.id: (f"{house.lower()}_colors", entry.key)
            for house, entries in PALETTES.items() for entry in entries
            if (role := self.role_service.get_role(guild, entry.key)) is not None
        }
        # Count actual assignments, even if an admin manually assigned a wrong-House
        # colour. Picker choices themselves enforce House and one-colour rules.
        async for member in guild.fetch_members(limit=None):
            if member.bot:
                continue
            for role in member.roles:
                if role.id in roles_by_id:
                    key, role_key = roles_by_id[role.id]
                    rows.append((guild.id, member.id, key, role_key))
        conn = self.reaction_repo.conn
        with conn:
            conn.executemany("DELETE FROM reaction_role_memberships WHERE guild_id=? AND group_key=?",
                             [(guild.id, key) for key in COLOUR_MENU_KEYS])
            conn.executemany("INSERT INTO reaction_role_memberships (guild_id,user_id,group_key,role_key) VALUES (?,?,?,?)", rows)
        return len(rows)

    def set_colour_membership(self, guild_id, member_id, house, role_key):
        conn = self.reaction_repo.conn
        with conn:
            conn.executemany("DELETE FROM reaction_role_memberships WHERE guild_id=? AND user_id=? AND group_key=?",
                             [(guild_id, member_id, key) for key in COLOUR_MENU_KEYS])
            if role_key:
                conn.execute("INSERT INTO reaction_role_memberships (guild_id,user_id,group_key,role_key) VALUES (?,?,?,?)",
                             (guild_id, member_id, f"{house.lower()}_colors", role_key))

    async def refresh_group_message(self, guild: discord.Guild, group_key: str) -> None:
        mapping = self.reaction_repo.get_message_mapping_for_group(guild.id, group_key)
        if mapping is None:
            return

        channel = guild.get_channel(int(mapping["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            return

        try:
            message = await channel.fetch_message(int(mapping["message_id"]))
        except discord.HTTPException:
            return

        group = get_reaction_role_group(group_key)
        attachments = message.attachments
        if group.house_name:
            if not self.role_service.colours_active(guild.id):
                return
            # Identify the current picker by its persistent select component,
            # not by the old optional palette-image attachment.
            picker_id = f"hogwarts:colour:v2:{group.house_name.lower()}"
            if not any(
                getattr(component, "custom_id", None) == picker_id
                for row in message.components for component in getattr(row, "children", ())
            ):
                return  # An old reaction picker awaiting the confirmed overhaul.
            embeds = self.colour_embeds(guild, group)
            # Strip the generated preview from existing menus as well, without
            # deleting the banner, replacing the message or touching its view.
            old_palette = f"{group.house_name.lower()}_palette.png"
            attachments = [item for item in attachments if item.filename != old_palette]
        else:
            file, embeds = self.build_message_payload(guild, group_key)
            file.close()
        try:
            await message.edit(
                embeds=embeds,
                attachments=attachments,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            return

    async def handle_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        mapping = self.reaction_repo.get_message_mapping_by_message_id(payload.message_id)
        if mapping is None:
            return

        guild = self.bot.get_guild(int(mapping["guild_id"]))
        if guild is None:
            return

        member = payload.member
        if member is None or member.bot:
            return

        group = get_reaction_role_group(mapping["group_key"])
        if group.house_name:
            return  # House colours are now handled by persistent dropdowns.
        option = self._match_option(group, payload.emoji)
        if option is None:
            return

        channel = guild.get_channel(int(mapping["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            return

        try:
            message = await channel.fetch_message(int(mapping["message_id"]))
        except discord.HTTPException:
            return

        if not self._member_can_use_group(member, group):
            try:
                await message.remove_reaction(self._emoji_for_reaction(option), member)
            except discord.HTTPException:
                pass
            return

        role = self.role_service.get_role(guild, option.role_key)
        if role is None:
            try:
                await message.remove_reaction(self._emoji_for_reaction(option), member)
            except discord.HTTPException:
                pass
            return

        if not group.multi_select:
            existing = self.reaction_repo.list_user_memberships_in_group(guild.id, member.id, group.key)
            for row in existing:
                existing_role_key = row["role_key"]
                if existing_role_key == option.role_key:
                    continue

                old_role = self.role_service.get_role(guild, existing_role_key)
                if old_role is not None and old_role in member.roles:
                    try:
                        await member.remove_roles(old_role, reason="Reaction role swap")
                    except discord.HTTPException:
                        pass

                self.reaction_repo.delete_membership(guild.id, member.id, group.key, existing_role_key)

                old_option = self._get_option_by_role_key(group, existing_role_key)
                if old_option is not None:
                    try:
                        await message.remove_reaction(self._emoji_for_reaction(old_option), member)
                    except discord.HTTPException:
                        pass

        self.reaction_repo.upsert_membership(guild.id, member.id, group.key, option.role_key)

        role_was_added = False
        if role not in member.roles:
            try:
                await member.add_roles(role, reason="Reaction role selected")
                role_was_added = True
            except discord.HTTPException:
                self.reaction_repo.delete_membership(guild.id, member.id, group.key, option.role_key)
                try:
                    await message.remove_reaction(self._emoji_for_reaction(option), member)
                except discord.HTTPException:
                    pass
                return

        if role_was_added and option.role_key == "age_below_21":
            await self._send_age_restriction_alert(guild, member)

        await self.refresh_group_message(guild, group.key)

    async def handle_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        mapping = self.reaction_repo.get_message_mapping_by_message_id(payload.message_id)
        if mapping is None:
            return

        guild = self.bot.get_guild(int(mapping["guild_id"]))
        bot_member = guild.self_member if guild is not None else None
        if guild is None or bot_member is None:
            return

        if payload.user_id == bot_member.id:
            return

        group = get_reaction_role_group(mapping["group_key"])
        if group.house_name:
            return  # House colours are now handled by persistent dropdowns.
        option = self._match_option(group, payload.emoji)
        if option is None:
            return

        if not self.reaction_repo.membership_exists(guild.id, payload.user_id, group.key, option.role_key):
            return

        member = guild.get_member(payload.user_id)
        if member is None:
            try:
                member = await guild.fetch_member(payload.user_id)
            except discord.HTTPException:
                member = None

        self.reaction_repo.delete_membership(guild.id, payload.user_id, group.key, option.role_key)

        if member is not None:
            role = self.role_service.get_role(guild, option.role_key)
            if role is not None and role in member.roles:
                try:
                    await member.remove_roles(role, reason="Reaction role removed")
                except discord.HTTPException:
                    pass

        await self.refresh_group_message(guild, group.key)

    async def reconcile_guild_memberships(self, guild: discord.Guild) -> dict[str, int]:
        memberships: list[tuple[int, str, str]] = []
        matched_members = 0

        for member in guild.members:
            if member.bot:
                continue

            matched_for_member = 0
            member_role_ids = {role.id for role in member.roles}
            for group in get_reaction_role_groups():
                if group.house_name:
                    continue
                if not self._member_can_use_group(member, group):
                    continue

                for option in group.options:
                    role = self.role_service.get_role(guild, option.role_key)
                    if role is not None and role.id in member_role_ids:
                        memberships.append((member.id, group.key, option.role_key))
                        matched_for_member += 1

            if matched_for_member:
                matched_members += 1

        conn = self.reaction_repo.conn
        groups = [group.key for group in get_reaction_role_groups() if not group.house_name]
        with conn:
            conn.executemany("DELETE FROM reaction_role_memberships WHERE guild_id=? AND group_key=?",
                             [(guild.id, key) for key in groups])
            conn.executemany("INSERT INTO reaction_role_memberships (guild_id,user_id,group_key,role_key) VALUES (?,?,?,?)",
                             [(guild.id, user_id, group_key, role_key) for user_id, group_key, role_key in memberships])
        colour_count = await self.reconcile_colour_memberships(guild) if self.role_service.colours_active(guild.id) else 0
        matched_members = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM reaction_role_memberships WHERE guild_id=?", (guild.id,)
        ).fetchone()[0]
        return {"memberships": len(memberships) + colour_count, "members": matched_members}

    async def refresh_all_group_messages(self, guild: discord.Guild) -> int:
        refreshed = 0
        for group in get_reaction_role_groups():
            mapping = self.reaction_repo.get_message_mapping_for_group(guild.id, group.key)
            if mapping is None:
                continue
            await self.refresh_group_message(guild, group.key)
            refreshed += 1
        return refreshed

    async def _clear_channel(self, channel: discord.TextChannel) -> int:
        deleted = 0
        now = datetime.now(timezone.utc)

        while True:
            batch = [message async for message in channel.history(limit=100)]
            if not batch:
                break

            recent = []
            older = []

            for message in batch:
                age_seconds = (now - message.created_at).total_seconds()
                if age_seconds < 14 * 24 * 60 * 60:
                    recent.append(message)
                else:
                    older.append(message)

            if recent:
                if len(recent) == 1:
                    try:
                        await recent[0].delete()
                        deleted += 1
                    except discord.HTTPException:
                        pass
                else:
                    try:
                        await channel.delete_messages(recent)
                        deleted += len(recent)
                    except discord.HTTPException:
                        for message in recent:
                            try:
                                await message.delete()
                                deleted += 1
                            except discord.HTTPException:
                                pass

            for message in older:
                try:
                    await message.delete()
                    deleted += 1
                    await asyncio.sleep(0.35)
                except discord.HTTPException:
                    pass

            if len(batch) < 100:
                break

        return deleted

    def _build_description(self, guild: discord.Guild, group: ReactionRoleGroup) -> str:
        lines: list[str] = []

        for option in group.options:
            role_def = get_role_definition(option.role_key)
            role = self.role_service.get_role(guild, option.role_key)
            count = len(role.members) if role is not None else 0
            emoji_text = self._emoji_for_display(option)

            if group.house_name:
                label = role.mention if role is not None else role_def.name
            else:
                label = role_def.name

            lines.append(f"{emoji_text} {label} — `{count}`")

        return "\n".join(lines)

    def _emoji_for_display(self, option: ReactionRoleOption) -> str:
        if option.emoji_id:
            emoji_obj = self.bot.get_emoji(option.emoji_id)
            if emoji_obj is not None:
                return str(emoji_obj)

            if option.emoji_name:
                prefix = "a" if option.emoji_animated else ""
                return f"<{prefix}:{option.emoji_name}:{option.emoji_id}>"

        return option.emoji_unicode or "•"

    def _emoji_for_reaction(self, option: ReactionRoleOption):
        if option.emoji_id:
            emoji_obj = self.bot.get_emoji(option.emoji_id)
            if emoji_obj is not None:
                return emoji_obj

            if option.emoji_name:
                return discord.PartialEmoji(
                    name=option.emoji_name,
                    id=option.emoji_id,
                    animated=option.emoji_animated,
                )

        return option.emoji_unicode or "•"

    def _match_option(
        self,
        group: ReactionRoleGroup,
        emoji: discord.PartialEmoji,
    ) -> ReactionRoleOption | None:
        for option in group.options:
            if option.emoji_id is not None and emoji.id == option.emoji_id:
                return option
            if option.emoji_unicode is not None and emoji.id is None and emoji.name == option.emoji_unicode:
                return option
        return None

    def _get_option_by_role_key(
        self,
        group: ReactionRoleGroup,
        role_key: str,
    ) -> ReactionRoleOption | None:
        for option in group.options:
            if option.role_key == role_key:
                return option
        return None

    def _member_house(self, member: discord.Member) -> str | None:
        role_names_lower = {role.name.strip().lower() for role in member.roles}

        for house_name in HOUSE_NAMES:
            if house_name.strip().lower() in role_names_lower:
                return house_name

        return None

    def _member_can_use_group(self, member: discord.Member, group: ReactionRoleGroup) -> bool:
        if group.house_name is None:
            return True

        member_house = self._member_house(member)
        if member_house is None:
            return False

        return member_house.strip().lower() == group.house_name.strip().lower()