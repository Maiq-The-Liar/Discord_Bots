"""Explicit, rerunnable migration. Only legacy colour identities are retired."""
from dataclasses import dataclass
import discord

from domain.house_colour_palette import COLOUR_ROLE_KEYS, ENHANCED_COLOURS_FEATURE, migration_state_key
from domain.role_registry import (
    LEGACY_COLOUR_KEYS, LEGACY_COLOUR_NAMES, get_role_definition, HOUSE_NAMES,
)
from repositories.bot_state_repository import BotStateRepository
from services.role_service import RoleService

@dataclass
class ColourPlan:
    legacy: list[discord.Role]
    current: dict[str, discord.Role | None]
    blockers: list[str]
    roles: list[discord.Role]

class ColourOverhaulService:
    def __init__(self, role_service: RoleService):
        self.role_service = role_service
        self.repo = role_service.role_repo
        self.state = BotStateRepository(self.repo.conn)

    async def plan(self, guild: discord.Guild) -> ColourPlan:
        roles = await guild.fetch_roles()
        mappings = self.repo.conn.execute(
            "SELECT role_key, role_id FROM guild_role_mappings WHERE guild_id=?", (guild.id,)
        ).fetchall()
        ids_by_key = {row["role_key"]: int(row["role_id"]) for row in mappings}
        mapped_legacy_ids = {ids_by_key[key] for key in LEGACY_COLOUR_KEYS if key in ids_by_key}
        protected_ids = {rid for key, rid in ids_by_key.items() if key not in LEGACY_COLOUR_KEYS}
        legacy = [r for r in roles if r.id in mapped_legacy_ids or r.name in LEGACY_COLOUR_NAMES]
        legacy_ids = {role.id for role in legacy}
        blockers = []
        bot_member = guild.me
        bot_top = next((r for r in roles if bot_member is not None and r.id == bot_member.top_role.id), None)
        if bot_member is None or not bot_member.guild_permissions.manage_roles:
            blockers.append("Bot needs Manage Roles.")
        if ENHANCED_COLOURS_FEATURE not in guild.features:
            blockers.append("Enable Enhanced Role Styles before creating gradient roles.")
        overwrite_ids = {
            target.id for channel in guild.channels for target in channel.overwrites
            if isinstance(target, discord.Role)
        }
        def check(role, label):
            if (role.is_default() or role.managed or role.permissions.value
                    or role.id in overwrite_ids or bot_top is None or role >= bot_top):
                blockers.append(f"{label} {role.name} ({role.id}): permissions, channel access, or hierarchy conflict.")
        for role in legacy:
            if role.id in protected_ids:
                blockers.append(f"Legacy candidate {role.name} ({role.id}) is also mapped to a nonlegacy role.")
            check(role, "Legacy role")
        current = {}
        used = set()
        for key in sorted(COLOUR_ROLE_KEYS):
            definition = get_role_definition(key)
            matches = [r for r in roles if r.name == definition.name or r.id == ids_by_key.get(key)]
            if len(matches) > 1:
                blockers.append(f"Ambiguous new role: {definition.name} ({', '.join(str(r.id) for r in matches)}).")
            role = matches[0] if len(matches) == 1 else None
            if role:
                if role.id in legacy_ids or role.id in used or any(
                    rid == role.id and other_key != key for other_key, rid in ids_by_key.items()
                ):
                    blockers.append(f"Conflicting role mapping: {role.name} ({role.id}).")
                check(role, "New palette role")
                used.add(role.id)
            current[key] = role
        missing = sum(role is None for role in current.values())
        if len(roles) + missing > 250:
            blockers.append("Not enough free role slots to create the new palette before deleting legacy roles (250-role limit).")
        # Ensure the base house roles are present and below the bot before migration.
        for house in HOUSE_NAMES:
            key = f"house_{house.lower()}"
            matches = [r for r in roles if r.id == ids_by_key.get(key) or r.name == house]
            if len(matches) != 1 or bot_top is None or matches[0] >= bot_top:
                blockers.append(f"Missing, ambiguous or unmanageable base House role: {house}.")
        return ColourPlan(legacy, current, blockers, roles)

    async def apply(self, guild: discord.Guild, plan: ColourPlan, *, retire_legacy: bool) -> dict[str, int]:
        if plan.blockers:
            raise ValueError("Resolve the preview blockers first.")
        if plan.legacy and not retire_legacy:
            raise ValueError("Legacy roles still exist. Run /overhaul_colours confirm:True.")
        # Create and verify all 48 roles before touching any existing legacy role.
        created = updated = 0
        expected_ids = {}
        for key, existing in plan.current.items():
            role, status = await self.role_service.ensure_role(guild, key, existing_role=existing)
            expected_ids[key] = role.id
            created += status == "created"
            updated += status == "updated"
        live = {role.id: role for role in await guild.fetch_roles()}
        for key, rid in expected_ids.items():
            if rid not in live or self.role_service._needs_edit(live[rid], get_role_definition(key)):
                raise ValueError(f"Discord did not apply the expected colours for {get_role_definition(key).name}. Legacy roles have not been deleted.")
        # Position the new colours above all base House roles; never reorder
        # unrelated roles relative to each other. Only colour role positions are sent.
        await self._position_colours(guild, expected_ids, live)
        # Recheck destructive targets immediately before deletion in case a role
        # was repurposed or a mapping changed during the (potentially long) creation.
        latest = await self.plan(guild)
        if latest.blockers or {r.id for r in latest.legacy} - {r.id for r in plan.legacy}:
            raise ValueError("Role configuration changed during sync. Preview again before deleting anything.")
        deleted = 0
        for role in latest.legacy:
            try:
                await role.delete(reason="Confirmed Hogwarts colour palette overhaul")
            except discord.NotFound:
                pass
            deleted += 1
        # A retry after a partially successful deletion finds the remaining roles.
        remaining = {role.id for role in await guild.fetch_roles()} & {role.id for role in plan.legacy}
        if remaining:
            raise ValueError(f"Discord still reports {len(remaining)} legacy roles; retry the overhaul.")
        conn = self.repo.conn
        with conn:
            conn.executemany(
                "DELETE FROM guild_role_mappings WHERE guild_id=? AND role_key=?",
                [(guild.id, key) for key in LEGACY_COLOUR_KEYS],
            )
            conn.executemany(
                "DELETE FROM reaction_role_memberships WHERE guild_id=? AND role_key=?",
                [(guild.id, key) for key in LEGACY_COLOUR_KEYS],
            )
        self.state.set_value(migration_state_key(guild.id), "active")
        return {"created": created, "updated": updated, "deleted": deleted}

    async def _position_colours(self, guild, expected_ids, live):
        new_ids = set(expected_ids.values())
        others = sorted(r for r in live.values() if r.id not in new_ids)
        house_ids = set()
        for house_name in HOUSE_NAMES:
            mapping = self.repo.get_mapping(guild.id, f"house_{house_name.lower()}")
            house_role = next((r for r in others if r.id == int(mapping["role_id"])), None) if mapping else None
            if house_role is None:
                house_role = next((r for r in others if r.name == house_name), None)
            if house_role is not None:
                house_ids.add(house_role.id)
        if len(house_ids) != 4:
            raise ValueError("Could not position colours above all four House roles.")
        # Existing bot's role is never moved. All new roles already below it.
        insert_after = max(i for i, role in enumerate(others) if role.id in house_ids)
        palette = [live[rid] for rid in expected_ids.values()]
        desired = others[:insert_after+1] + palette + others[insert_after+1:]
        positions = {role: i for i, role in enumerate(desired) if role.id in new_ids}
        # In case @everyone plus sparse positions, Discord normalizes role indices.
        # The bulk endpoint shifts other roles but never changes their relative order.
        if any(role.position != pos for role,pos in positions.items()):
            await guild.edit_role_positions(positions=positions, reason="Position new House colour roles above House roles")
        verified = {role.id: role for role in await guild.fetch_roles()}
        if any(rid not in verified for rid in new_ids | house_ids):
            raise ValueError("Roles disappeared during positioning; rerun the preview.")
        highest_house = max(verified[rid] for rid in house_ids)
        if any(verified[rid] <= highest_house for rid in new_ids):
            raise ValueError("Unable to place every colour above the base House roles. Check the hierarchy.")
