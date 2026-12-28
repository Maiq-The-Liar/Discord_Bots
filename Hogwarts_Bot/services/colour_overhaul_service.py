"""Explicit, rerunnable migration. Only legacy colour identities are retired."""
from dataclasses import dataclass
import asyncio
import discord

from domain.house_colour_palette import COLOUR_ROLE_KEYS, ENHANCED_COLOURS_FEATURE, PALETTES, migration_state_key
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
        # Each new colour must be above its own House role. Only the new
        # colour roles are explicitly repositioned; never reorder other roles.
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
        """
        Discord's role.position is not the index in a sorted roles array:
        positions can be sparse and several roles can have the same position.
        Work with the actual numeric positions, and verify the effective
        ordering using discord.py's Role comparison (including ID tie-breaks).
        Only the new colour role IDs are sent in movement requests.
        """
        house_ids = {}
        new_ids = set(expected_ids.values())
        for house_name in HOUSE_NAMES:
            mapping = self.repo.get_mapping(guild.id, f"house_{house_name.lower()}")
            house_role = live.get(int(mapping["role_id"])) if mapping else None
            if house_role is None:
                house_role = next((r for r in live.values() if r.name == house_name), None)
            if house_role is None or house_role.id in new_ids:
                raise ValueError(f"Could not identify the original {house_name} House role.")
            house_ids[house_name] = house_role.id

        base_for_colour = {
            expected_ids[entry.key]: house_ids[house]
            for house, entries in PALETTES.items()
            for entry in entries
            if entry.key in expected_ids
        }
        if set(base_for_colour) != new_ids or len(house_ids) != 4:
            raise ValueError("Could not match every colour to its original House.")

        bot_member = guild.me
        if bot_member is None:
            raise ValueError("Bot member unavailable when checking the role hierarchy.")
        bot_top_id = bot_member.top_role.id

        async def fetch_live():
            return {role.id: role for role in await guild.fetch_roles()}

        def inspect_hierarchy(roles):
            if not (new_ids | set(house_ids.values()) | {bot_top_id}) <= roles.keys():
                raise ValueError("A role disappeared while positioning colours. Run the preview again.")
            bot_top = roles[bot_top_id]
            for house_id in house_ids.values():
                if roles[house_id] >= bot_top:
                    raise ValueError(f"The bot's highest role ({bot_top.name}) must be above {roles[house_id].name}.")
            bad = []
            for rid, base_id in base_for_colour.items():
                role, base = roles[rid], roles[base_id]
                if role >= bot_top:
                    raise ValueError(
                        f"{role.name} is not below the bot's highest role ({bot_top.name}). "
                        "Move the bot role above the colour roles before retrying."
                    )
                if role <= base:
                    bad.append(rid)
            return bad

        def target_for(roles, rid):
            base = roles[base_for_colour[rid]]
            bot_top = roles[bot_top_id]
            # Use the next real position (not an ordinal list index).
            # With an adjacent bot role, try inserting in the House's own slot;
            # never request the bot's position or a higher one.
            target = min(base.position + 1, bot_top.position - 1)
            if target < base.position or target <= 0:
                raise ValueError(
                    f"No editable position above {base.name} (position {base.position}) "
                    f"and below {bot_top.name} (position {bot_top.position}). "
                    "Move the bot role higher, or the base House role lower, then retry."
                )
            return target

        live = await fetch_live()
        misplaced = inspect_hierarchy(live)
        if not misplaced:
            return

        # Fast path: group the misplaced roles at the numeric slot immediately
        # above their own House. The API permits repeated positions.
        positions = {live[rid]: target_for(live, rid) for rid in misplaced}
        try:
            await guild.edit_role_positions(
                positions=positions, reason="Place colour roles above their own House"
            )
        except discord.HTTPException as exc:
            # Some Discord layouts reject a partially specified bulk move.
            # Continue only on the relevant permission error; retry each
            # colour individually and surface any genuine permission problem.
            if exc.code != 50013:
                raise
        live = await fetch_live()
        misplaced = inspect_hierarchy(live)

        # Fallback: move each remaining role individually, using current
        # numeric positions after each request (the server may normalize them).
        for rid in misplaced:
            if rid not in inspect_hierarchy(live):
                continue
            role = live[rid]
            target = target_for(live, rid)
            try:
                returned = await guild.edit_role_positions(
                    positions={role: target},
                    reason="Repair individual House colour position",
                )
            except discord.HTTPException as exc:
                raise ValueError(
                    f"Discord rejected moving {role.name} from position {role.position} "
                    f"to {target}, beneath {live[bot_top_id].name} "
                    f"(position {live[bot_top_id].position}): {exc}"
                ) from exc
            live = {r.id: r for r in returned} if returned else await fetch_live()

        # Verify actual role ordering before deleting ANY legacy roles.
        # Allow a brief propagation delay after Discord accepts a move.
        for attempt in range(3):
            live = await fetch_live()
            misplaced = inspect_hierarchy(live)
            if not misplaced:
                return
            if attempt < 2:
                await asyncio.sleep(0.5)
        role = live[misplaced[0]]
        base = live[base_for_colour[role.id]]
        bot_top = live[bot_top_id]
        raise ValueError(
            f"{len(misplaced)} colour role(s) remain below their own House. "
            f"Example: {role.name} (position {role.position}) <= "
            f"{base.name} (position {base.position}); "
            f"bot role {bot_top.name} (position {bot_top.position}). "
            "Move the bot role higher if necessary, or drag the colour roles above their House, "
            "then retry. No legacy roles were deleted."
        )
