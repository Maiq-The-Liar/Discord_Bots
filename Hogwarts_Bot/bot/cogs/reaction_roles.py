import asyncio
import io
import logging
from collections import defaultdict
import discord
from discord import app_commands
from discord.ext import commands

from db.database import Database
from repositories.guild_role_repository import GuildRoleRepository
from repositories.bot_state_repository import BotStateRepository
from repositories.reaction_role_repository import ReactionRoleRepository
from services.reaction_role_service import ReactionRoleService
from services.colour_overhaul_service import ColourOverhaulService
from domain.house_colour_palette import PALETTES, COLOUR_MENU_KEYS, COLOUR_ROLE_KEYS, REMOVE_COLOUR
from bot.colour_picker import HouseColourView


class ReactionRolesCog(commands.Cog):
    AGE_RESTRICTION_ALERT_CHANNEL_KEY_PREFIX = "age_restriction_alert_channel:"

    def __init__(self, bot: commands.Bot, database: Database):
        self.bot = bot
        self.database = database
        self.colour_locks = defaultdict(asyncio.Lock)

    async def cog_load(self):
        # Persistent views are registered before the bot connects, so dropdowns
        # on messages posted before a restart continue to work.
        for house in PALETTES:
            self.bot.add_view(HouseColourView(house, self.handle_colour_selection))

    def _service(self, conn):
        return ReactionRoleService(self.bot, ReactionRoleRepository(conn), GuildRoleRepository(conn))

    @app_commands.command(name="overhaul_colours", description="Admin: preview or confirm replacement of old House colour roles.")
    @app_commands.describe(confirm="False previews; True permanently deletes old colour roles",
                           channel="Fallback channel if the original colour menus cannot be found")
    @app_commands.default_permissions(administrator=True)
    async def overhaul_colours(self, interaction: discord.Interaction, confirm: bool = False,
                               channel: discord.TextChannel | None = None):
        if not self.is_admin(interaction) or interaction.guild is None:
            await interaction.response.send_message("Administrator permission required.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        async with self.colour_locks[guild.id]:
            try:
                with self.database.connect() as conn:
                    service = self._service(conn)
                    migration = ColourOverhaulService(service.role_service)
                    plan = await migration.plan(guild)
                    try:
                        await service.validate_colour_menus(guild, channel)
                    except (ValueError, discord.HTTPException) as exc:
                        plan.blockers.append(str(exc))
                    if not confirm or plan.blockers:
                        lines = [f"Legacy colour roles to delete: {len(plan.legacy)}",
                                 f"New colour roles to create: {sum(r is None for r in plan.current.values())}",
                                 f"Existing new colour roles to retain: {sum(r is not None for r in plan.current.values())}",
                                 "", "LEGACY ROLES (name | ID)"]
                        lines.extend(f"{r.name} | {r.id}" for r in plan.legacy)
                        lines += ["", "BLOCKERS"] + (plan.blockers or ["None"])
                        report = discord.File(io.BytesIO("\n".join(lines).encode("utf-8")),
                                              filename="colour_overhaul_preview.txt")
                        status = "Resolve the blockers listed in the preview before confirming." if plan.blockers else "Ready. Run /overhaul_colours confirm:True to proceed."
                        await interaction.followup.send(
                            f"**Colour overhaul preview** — {len(plan.legacy)} old roles will be deleted. "
                            "All old selections will be reset; actual House roles and other role menus will stay.\n" + status,
                            file=report, ephemeral=True)
                        return
                    result = await migration.apply(guild, plan, retire_legacy=True)
                    count = await service.reconcile_colour_memberships(guild)
                    menus = await service.rebuild_colour_menus(guild, self.handle_colour_selection, channel)
                await interaction.followup.send(
                    f"**Colour overhaul complete!** Deleted {result['deleted']} old roles; created {result['created']}, "
                    f"updated {result['updated']} new roles; refreshed {menus} House dropdowns. "
                    f"Current palette selections: {count}. Members can now choose their new colour.", ephemeral=True)
            except (discord.HTTPException, ValueError, OSError) as exc:
                logging.exception("Colour overhaul interrupted")
                await interaction.followup.send(f"Overhaul interrupted: {str(exc)[:1500]}. Run the preview again; already completed steps are retained.", ephemeral=True)

    @app_commands.command(name="update_colour_roles", description="Admin: repair/sync the new colour roles, swatches, dropdowns and counters.")
    @app_commands.describe(channel="Fallback channel if a colour picker has been deleted")
    @app_commands.default_permissions(administrator=True)
    async def update_colour_roles(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        if not self.is_admin(interaction) or interaction.guild is None:
            await interaction.response.send_message("Administrator permission required.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        async with self.colour_locks[guild.id]:
            try:
                with self.database.connect() as conn:
                    service = self._service(conn)
                    if not service.role_service.colours_active(guild.id):
                        raise ValueError("Run /overhaul_colours confirm:True first.")
                    migration = ColourOverhaulService(service.role_service)
                    plan = await migration.plan(guild)
                    if plan.blockers:
                        raise ValueError("; ".join(plan.blockers)[:1300])
                    await service.validate_colour_menus(guild, channel)
                    result = await migration.apply(guild, plan, retire_legacy=False)
                    count = await service.reconcile_colour_memberships(guild)
                    menus = await service.rebuild_colour_menus(guild, self.handle_colour_selection, channel)
                await interaction.followup.send(
                    f"Palette synced: {result['created']} created, {result['updated']} updated, "
                    f"{menus} menus refreshed, {count} active colour assignments. Nothing was deleted.", ephemeral=True)
            except (discord.HTTPException, ValueError, OSError) as exc:
                logging.exception("Colour role update interrupted")
                await interaction.followup.send(f"Colour update interrupted: {str(exc)[:1700]}", ephemeral=True)

    async def handle_colour_selection(self, interaction: discord.Interaction, house: str, value: str):
        guild = interaction.guild
        if guild is None or interaction.message is None:
            await interaction.response.send_message("Use this picker in the server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        group_key = f"{house.lower()}_colors"
        async with self.colour_locks[guild.id]:
            try:
                with self.database.connect() as conn:
                    service = self._service(conn)
                    mapping = service.reaction_repo.get_message_mapping_for_group(guild.id, group_key)
                    if (not service.role_service.colours_active(guild.id) or mapping is None
                            or int(mapping["message_id"]) != interaction.message.id):
                        raise ValueError("This picker is outdated. Please use the latest House colour menu.")
                    # Fetch live membership to avoid acting on stale cached role data.
                    member = await guild.fetch_member(interaction.user.id)
                    if service.role_service.get_member_house(guild, member) != house:
                        raise ValueError(f"Only members of {house} can choose from this palette.")
                    choices = {entry.key for entry in PALETTES[house]}
                    if value != REMOVE_COLOUR and value not in choices:
                        raise ValueError("That colour is not available in your House.")
                    wanted = service.role_service.get_role(guild, value) if value != REMOVE_COLOUR else None
                    if value != REMOVE_COLOUR and wanted is None:
                        raise ValueError("That role is missing. Ask an administrator to run /update_colour_roles.")
                    colour_roles = {r.id: r for k in COLOUR_ROLE_KEYS
                                    if (r := service.role_service.get_role(guild, k)) is not None}
                    existing = [role for role in member.roles if role.id in colour_roles]
                    if wanted is not None and any(
                        wanted.id == target.id for ch in guild.channels for target in ch.overwrites
                        if isinstance(target, discord.Role)
                    ):
                        raise ValueError("This colour role grants channel access and is not safe to self-assign.")
                    remove = [r for r in existing if wanted is None or r.id != wanted.id]
                    for role in remove + ([wanted] if wanted is not None else []):
                        if (role.managed or role.is_default() or role.permissions.value
                                or guild.me is None or role >= guild.me.top_role):
                            raise ValueError("A colour role is no longer safe or manageable. Contact an administrator.")
                    added = wanted is not None and wanted.id not in {r.id for r in existing}
                    if added:
                        await member.add_roles(wanted, reason="House colour selected")
                    try:
                        for role in remove:
                            await member.remove_roles(role, reason="House colour replaced or removed")
                    except discord.HTTPException:
                        # Do not leave an extra role whenever a swap fails.
                        if added:
                            try:
                                await member.remove_roles(wanted, reason="Rollback incomplete colour swap")
                            except discord.HTTPException:
                                logging.exception("Colour swap rollback failed")
                        # Reconcile from reality, including any partial change.
                        await service.reconcile_colour_memberships(guild)
                        raise
                    service.set_colour_membership(guild.id, member.id, house, value if wanted else None)
                    affected = {group_key}
                    for role in remove:
                        for other_house, entries in PALETTES.items():
                            if any((r := service.role_service.get_role(guild, e.key)) is not None and r.id == role.id for e in entries):
                                affected.add(f"{other_house.lower()}_colors")
                    for key in affected:
                        await service.refresh_group_message(guild, key)
                text = f"Your colour is now **{wanted.name}**." if wanted else "Your custom colour has been removed. Your House colour remains."
                await interaction.followup.send(text, ephemeral=True)
            except (discord.HTTPException, ValueError) as exc:
                logging.warning("Colour selection incomplete: %s", exc)
                await interaction.followup.send(f"Could not change your colour: {exc}", ephemeral=True)


    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        # Dropdown changes are recorded synchronously by the picker. This also
        # catches manual role changes, with no duplicate edit when already synced.
        if after.bot:
            return
        changed_ids = {role.id for role in before.roles} ^ {role.id for role in after.roles}
        if not changed_ids:
            return
        guild = after.guild
        with self.database.connect() as conn:
            service = self._service(conn)
            if not service.role_service.colours_active(guild.id):
                return
            keys = {
                role.id: (f"{house.lower()}_colors", entry.key)
                for house, entries in PALETTES.items() for entry in entries
                if (role := service.role_service.get_role(guild, entry.key)) is not None
            }
        if not (changed_ids & keys.keys()):
            return
        async with self.colour_locks[guild.id]:
            try:
                member = await guild.fetch_member(after.id)
            except discord.NotFound:
                member = None
            except discord.HTTPException:
                return  # /update_roles_counter can repair if Discord is unavailable.
            with self.database.connect() as conn:
                service = self._service(conn)
                if not service.role_service.colours_active(guild.id):
                    return
                actual = {keys[role.id] for role in member.roles if role.id in keys} if member else set()
                await self._sync_member_colour_counts(service, guild, after.id, actual)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        async with self.colour_locks[member.guild.id]:
            with self.database.connect() as conn:
                service = self._service(conn)
                if service.role_service.colours_active(member.guild.id):
                    await self._sync_member_colour_counts(service, member.guild, member.id, set())

    async def _sync_member_colour_counts(self, service, guild, member_id, actual):
        conn = service.reaction_repo.conn
        old = {(row["group_key"], row["role_key"]) for group_key in COLOUR_MENU_KEYS
               for row in service.reaction_repo.list_user_memberships_in_group(guild.id, member_id, group_key)}
        if old == actual:
            return
        with conn:
            conn.executemany("DELETE FROM reaction_role_memberships WHERE guild_id=? AND user_id=? AND group_key=?",
                             [(guild.id, member_id, key) for key in COLOUR_MENU_KEYS])
            conn.executemany("INSERT INTO reaction_role_memberships (guild_id,user_id,group_key,role_key) VALUES (?,?,?,?)",
                             [(guild.id, member_id, group, key) for group, key in actual])
        for group in {group for group, _ in old ^ actual}:
            await service.refresh_group_message(guild, group)

    @classmethod
    def age_restriction_alert_channel_key(cls, guild_id: int) -> str:
        return f"{cls.AGE_RESTRICTION_ALERT_CHANNEL_KEY_PREFIX}{guild_id}"

    def is_admin(self, interaction: discord.Interaction) -> bool:
        return (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        )

    @app_commands.command(
        name="setup_roles",
        description="Admin: clear a channel and print all reaction role menus there.",
    )
    @app_commands.describe(channel="The channel where the reaction role menus should live")
    async def setup_roles(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if not self.is_admin(interaction):
            await interaction.response.send_message(
                "You do not have permission to use this command.",
                ephemeral=True,
            )
            return

        if interaction.guild is None:
            await interaction.response.send_message(
                "This command can only be used inside the server.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            async with self.colour_locks[interaction.guild.id]:
                with self.database.connect() as conn:
                    service = self._service(conn)
                    result = await service.setup_channel(interaction.guild, channel, self.handle_colour_selection)
        except ValueError as exc:
            await interaction.followup.send(str(exc)[:1800], ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.followup.send(
                "I could not set up the role channel. Make sure I can manage roles, read the channel, manage messages, attach files, and add reactions.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                f"Setup failed: {exc}",
                ephemeral=True,
            )
            return
        except FileNotFoundError as exc:
            await interaction.followup.send(
                f"Banner image missing: {exc}",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"Reaction role channel set to {channel.mention}.\n"
            f"Deleted messages: **{result['deleted_messages']}**\n"
            f"Posted menus: **{result['posted_messages']}**",
            ephemeral=True,
        )

    @app_commands.command(
        name="setup_agerestriction_promt",
        description="Admin: set the channel for below-18 age restriction alerts.",
    )
    @app_commands.describe(channel="The channel where below-18 alerts should be sent")
    async def setup_agerestriction_promt(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if not self.is_admin(interaction):
            await interaction.response.send_message(
                "You do not have permission to use this command.",
                ephemeral=True,
            )
            return

        if interaction.guild is None:
            await interaction.response.send_message(
                "This command can only be used inside the server.",
                ephemeral=True,
            )
            return

        with self.database.connect() as conn:
            bot_state_repo = BotStateRepository(conn)
            bot_state_repo.set_value(self.age_restriction_alert_channel_key(interaction.guild.id), str(channel.id))

        await interaction.response.send_message(
            f"Below-18 alerts will now be sent in {channel.mention}.",
            ephemeral=True,
        )

    @app_commands.command(
        name="sync_role_memberships",
        description="Admin: rebuild stored reaction-role memberships from actual Discord roles.",
    )
    async def sync_role_memberships(
        self,
        interaction: discord.Interaction,
    ) -> None:
        if not self.is_admin(interaction):
            await interaction.response.send_message(
                "You do not have permission to use this command.",
                ephemeral=True,
            )
            return

        if interaction.guild is None:
            await interaction.response.send_message(
                "This command can only be used inside the server.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        async with self.colour_locks[interaction.guild.id]:
            with self.database.connect() as conn:
                service = self._service(conn)
                result = await service.reconcile_guild_memberships(interaction.guild)
                refreshed = await service.refresh_all_group_messages(interaction.guild)

        await interaction.followup.send(
            f"Reaction-role memberships rebuilt. Members matched: **{result['members']}** | Stored memberships: **{result['memberships']}** | Refreshed menus: **{refreshed}**",
            ephemeral=True,
        )

    @app_commands.command(
        name="update_roles_counter",
        description="Admin: sync live role counts and refresh all reaction-role embeds.",
    )
    async def update_roles_counter(
        self,
        interaction: discord.Interaction,
    ) -> None:
        if not self.is_admin(interaction):
            await interaction.response.send_message(
                "You do not have permission to use this command.",
                ephemeral=True,
            )
            return

        if interaction.guild is None:
            await interaction.response.send_message(
                "This command can only be used inside the server.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        async with self.colour_locks[interaction.guild.id]:
            with self.database.connect() as conn:
                service = self._service(conn)
                result = await service.reconcile_guild_memberships(interaction.guild)
                refreshed = await service.refresh_all_group_messages(interaction.guild)

        await interaction.followup.send(
            f"Role counters updated from live Discord roles. Members matched: **{result['members']}** | Stored memberships: **{result['memberships']}** | Refreshed menus: **{refreshed}**",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return

        with self.database.connect() as conn:
            guild_role_repo = GuildRoleRepository(conn)
            reaction_repo = ReactionRoleRepository(conn)
            service = ReactionRoleService(self.bot, reaction_repo, guild_role_repo)
            await service.handle_reaction_add(payload)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return

        with self.database.connect() as conn:
            guild_role_repo = GuildRoleRepository(conn)
            reaction_repo = ReactionRoleRepository(conn)
            service = ReactionRoleService(self.bot, reaction_repo, guild_role_repo)
            await service.handle_reaction_remove(payload)