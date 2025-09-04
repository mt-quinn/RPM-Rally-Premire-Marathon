import os
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from game import Race, Player, Gear, Weather, DamageType, DamageSeverity, Damage
import asyncio
import random
from typing import Dict, Optional, List, Tuple, Union # Added Union
import config
import sys
import traceback # For detailed error logging

# Load environment variables
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')

# Check if token is available
if not TOKEN:
    print("Error: DISCORD_TOKEN not found in .env file. Please create a .env file with your bot token.")
    sys.exit(1)

# Bot setup with all required intents
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.presences = True
bot = commands.Bot(command_prefix='!', intents=intents)

# Game state
active_races: Dict[int, Race] = {}  # channel_id -> Race
race_messages: Dict[int, Dict[str, int]] = {}  # channel_id -> { "start": msg_id, "race": msg_id, "checkpoint": msg_id }
race_timers: Dict[int, asyncio.Task] = {}  # channel_id -> leg_timer_task
# View storage
active_views: Dict[int, discord.ui.View] = {} # channel_id -> Active View (GameView or CheckpointView)

# --- Helper Functions ---

async def get_race_and_player(interaction: discord.Interaction) -> Tuple[Optional[Race], Optional[Player]]:
    """Gets the race and player for the current interaction."""
    race = active_races.get(interaction.channel_id)
    if not race:
        # Avoid sending response here, let caller handle
        # await interaction.response.send_message("No active race found in this channel.", ephemeral=True)
        return None, None
    player = race.players.get(interaction.user.id)
    # if not player:
        # Avoid sending response here
        # await interaction.response.send_message("You are not part of the current race.", ephemeral=True)
    return race, player

async def fetch_message(channel: discord.TextChannel, message_id: int) -> Optional[discord.Message]:
    """Safely fetches a message, returning None if not found."""
    try:
        return await channel.fetch_message(message_id)
    except discord.NotFound:
        print(f"Warning: Message {message_id} not found in channel {channel.id}.")
        return None
    except discord.HTTPException as e:
        print(f"Error fetching message {message_id}: {e}")
        return None

# --- NEW TRUNCATION HELPER ---
def _truncate_lines(lines: List[str], max_length: int, join_char: str = "\\n", ellipsis: str = "\\n...\\n") -> str:
    """Joins lines and truncates the middle if exceeding max_length."""
    full_text = join_char.join(lines)
    if len(full_text) <= max_length:
        return full_text

    # Truncation needed
    num_lines = len(lines)
    if num_lines <= 1: # Cannot truncate single line further reasonably
        return full_text[:max_length-3] + "..."

    # Calculate how many lines to keep from start/end (simple split for now)
    # More sophisticated budgeting could be done based on line length, but start simple
    lines_to_keep_each_side = max(1, (num_lines - 1) // 2) # Ensure at least 1 line is kept if > 1 line total

    start_lines = lines[:lines_to_keep_each_side]
    end_lines = lines[-lines_to_keep_each_side:]

    # Ensure we don't overlap if budget is tight (e.g., 3 lines, keep 1 each side)
    # Check if the last index of start_lines >= first index of end_lines implies overlap
    start_last_index = lines_to_keep_each_side - 1
    end_first_original_index = num_lines - lines_to_keep_each_side
    if start_last_index >= end_first_original_index:
        # Minimal case: just show first and last line if possible
        if num_lines >= 2:
             truncated_text = lines[0] + ellipsis + lines[-1]
             # Final length check if even first+last+ellipsis is too long
             if len(truncated_text) > max_length:
                 return truncated_text[:max_length-3] + "..."
             return truncated_text
        else: # Should be caught by num_lines <= 1 check, but safety
             return full_text[:max_length-3] + "..."

    # Construct with ellipsis
    truncated_text = join_char.join(start_lines) + ellipsis + join_char.join(end_lines)

    # Final check: If the truncated version is *still* too long (long lines kept),
    # perform a hard character limit cut on the truncated string.
    if len(truncated_text) > max_length:
        return truncated_text[:max_length-3] + "..." # Hard cut

    return truncated_text
# --- END TRUNCATION HELPER ---

async def update_race_message(channel_id: int, race: Race, view: Optional[discord.ui.View] = None):
    """Update the main race message embed with detailed info."""
    # Check for race message ID
    if channel_id not in race_messages or "race" not in race_messages[channel_id]:
        print(f"[update_race_message] No race message ID for channel {channel_id}.")
        return
    
    race_msg_id = race_messages[channel_id]["race"]
    channel = bot.get_channel(channel_id)
    if not channel: return
        
    message = await fetch_message(channel, race_msg_id)
    if not message: 
        # If message is gone, remove ID reference
        if channel_id in race_messages and "race" in race_messages[channel_id]:
            del race_messages[channel_id]["race"]
        print(f"[update_race_message] Could not fetch message {race_msg_id}. Removed ID.")
        return
        
    # Ensure leg index is valid
    if race.current_leg_index < 0 or race.current_leg_index >= len(race.legs):
        print(f"[update_race_message] Invalid leg index {race.current_leg_index} for channel {channel_id}. Cannot update.")
        # Optionally edit message to show error state?
        # await message.edit(content="Error: Invalid leg state.", embed=None, view=None)
        return

    leg = race.legs[race.current_leg_index]

    # Create race status embed
    embed = discord.Embed(
        title=f"{leg.name} - Leg {race.current_leg_index + 1}/{race.max_legs}",
        description=f"{race.get_point_multiplier()}x Point Multiplier",
        color=discord.Color.dark_green() # Use a race-themed color
    )

    embed.add_field(name="Target Distance", value=f"{leg.target_distance} Miles", inline=True)

    weather_text = f"{leg.weather.value}"
    if leg.weather != Weather.CLEAR_SKIES:
        weather_text += f" ({leg.weather.effect})"
    embed.add_field(name="Weather", value=weather_text, inline=True)
    
    # Time
    embed.add_field(name="Time", value=f"Leg Time Limit: {config.LEG_TIME_LIMIT}s", inline=True)

    if leg.is_police_raid:
        embed.add_field(name="⚠️ POLICE RAID ACTIVE ⚠️", value="All roll results are **DOUBLED!**", inline=False)

    # Underdog Watch
    if leg.underdog and leg.leader and leg.underdog.id != leg.leader.id:
        embed.add_field(
            name="🔥 UNDERDOG WATCH 🔥",
            value=f"**{leg.underdog.name}** (currently last overall) gets **+8 bonus points** by beating **{leg.leader.name}** (currently first overall) this leg!",
            inline=False
        )

    # Sort players by current leg standing (closest without overshooting first)
    # Use the same sorting key as end_leg calculation for consistency
    sorted_players = sorted(
        race.players.values(),
        key=lambda p: (p.has_overshot, abs(p.total_distance - leg.target_distance) if not p.has_overshot else float('inf'), -p.total_distance)
    )

    # Build player status text (Simplified public view)
    status_lines = []
    for i, player in enumerate(sorted_players, 1):
        position_emoji = config.POSITION_EMOJIS.get(i, f"{i}.")
        line = f"{position_emoji} **<@{player.id}>**: " 

        # Show current total / target
        line += f"**{player.total_distance}**/{leg.target_distance} "

        # Status emoji and rolls remaining/max
        rolls_left = player.rolls_remaining
        status_emoji = config.STATUS_EMOJIS["Active"]
        if player.has_overshot:
            status_emoji = config.STATUS_EMOJIS["Overshot"]
            line += status_emoji
        elif player.is_held:
            status_emoji = config.STATUS_EMOJIS["Held"]
            line += status_emoji
        else:
            # Display current gear die size for active players
            gear_display = player.current_gear
            forced_gear = player._get_forced_gear()
            if forced_gear: gear_display = forced_gear
            if not forced_gear or forced_gear != Gear.FIFTH:
                 max_gear = player._max_gear_allowed()
                 if gear_display.value > max_gear.value: gear_display = max_gear
                 
            line += f"{status_emoji} ({rolls_left}🎲 / {player.max_rolls_allowed}) `d{gear_display.die_size}`"

        # Optional: Add simple damage indicator?
        if player.damage:
            line += " 🔧" # Simple indicator that they have damage
            
        status_lines.append(line)
    
    # --- Use helper function to truncate if needed --- 
    player_status_text = _truncate_lines(status_lines, 1000) # Use 1000 as a safe limit < 1024
    # --- End truncation --- 
    
    if not player_status_text: player_status_text = "Waiting for players..." # Fallback if empty after truncation?
    
    embed.add_field(name="PLAYER STATUS", value=player_status_text, inline=False)

    # Legend
    legend = (
        f"#️⃣ Pos | "
        f"{config.STATUS_EMOJIS['Active']} Active | "
        f"{config.STATUS_EMOJIS['Held']} Held | "
        f"{config.STATUS_EMOJIS['Overshot']} Overshot | "
        f"🔧 Damaged"
    )
    embed.set_footer(text=legend)

    try:
        # Get the live view instance from the active_views dictionary
        current_view = active_views.get(channel_id) 
        await message.edit(embed=embed, view=current_view)
    except discord.HTTPException as e:
         if e.code != 10008: # Ignore Unknown Message
             print(f"Error editing race message {race_msg_id}: {e}")
    # --- End Full Implementation --- 

async def update_checkpoint_message(channel_id: int, race: Race, view: Optional[discord.ui.View] = None):
    """Update the checkpoint message embed with detailed info."""
    # Check for checkpoint message ID
    if channel_id not in race_messages or "checkpoint" not in race_messages[channel_id]:
        print(f"[update_checkpoint_message] No checkpoint message ID for channel {channel_id}.")
        return

    checkpoint_msg_id = race_messages[channel_id]["checkpoint"]
    channel = bot.get_channel(channel_id)
    if not channel: return
        
    message = await fetch_message(channel, checkpoint_msg_id)
    if not message: 
        print(f"[update_checkpoint_message] Could not fetch message {checkpoint_msg_id}.")
        return

    # We are between legs. `race.current_leg_index` points to the *next* leg to be run (or >= MAX_LEGS if finished).
    # Results shown are for the leg that just finished (`race.current_leg_index - 1`).
    last_leg_index = race.current_leg_index - 1
    is_initial_checkpoint = last_leg_index < 0

    title = f"🏁 Checkpoint - Starting Leg {race.current_leg_index + 1}/{race.max_legs} 🏁"
    if is_initial_checkpoint:
         title = "🏁 Initial Checkpoint - Get Ready! 🏁"
    elif race.is_race_complete():
         title = "🏁 Race Finished! Final Results 🏁"
        
    embed = discord.Embed(title=title, color=discord.Color.gold())

    # --- Display Standings & Last Leg Results --- 
    if not is_initial_checkpoint and last_leg_index < len(race.legs):
        last_leg = race.legs[last_leg_index]
        standings_title = f"Standings After Leg {last_leg_index + 1}: {last_leg.name}"
        
        sorted_standings = race.get_standings()
        standings_lines = []
        for i, (player, total_points) in enumerate(sorted_standings, 1):
            # Include car name in standings line
            car_name_str = f" ({player.car_name})" if player.car_name else ""
            line = f"{config.POSITION_EMOJIS.get(i, f'{i}.')} **<@{player.id}>{car_name_str}**: {total_points} pts"
            
            # Score Breakdown String
            score_info = race.leg_score_breakdown.get(player.id)
            score_str = " (Overshot!) " # Default if no score info
            if score_info:
                parts = []
                if score_info.get("base_pos", 0) > 0:
                    parts.append(f"+{score_info['base_pos']} (Rank {score_info.get('rank', '?')})")
                if score_info.get("precision", 0) > 0:
                    parts.append(f"+{score_info['precision']} (Precision)")
                if score_info.get("underdog", 0) > 0:
                    parts.append(f"+{score_info['underdog']} (Underdog)")
                
                if not parts: # Handle case where base points might be 0 (e.g., very late rank)
                    score_str = f" (+0) " # Or perhaps check subtotal?
                else:
                    subtotal_str = f"+{score_info.get('subtotal', 0)}"
                    if len(parts) > 1: # Show subtotal only if multiple components
                         subtotal_str = f" = {subtotal_str}"
                    else: # If only one component, don't need equals
                         subtotal_str = ""
                    # Show multiplier only if != 1.0
                    multiplier_str = f" x{score_info.get('multiplier', 1.0)}" if score_info.get('multiplier', 1.0) != 1.0 else ""
                    final_score_str = f" = **+{score_info.get('final', 0)}**"
                    
                    score_str = f" ({' + '.join(parts)}{subtotal_str}{multiplier_str}{final_score_str}) "
            # --- End Score Breakdown --- 

            line += score_str # Add the breakdown or Overshot string

            # --- Show Current Damage Status --- 
            if player.damage:
                damage_parts = []
                for d in player.damage:
                    damage_parts.append(f"• *{d.type.value} ({d.severity.value})* - {d.type.description}")
                damage_text = "\n".join(damage_parts)
                line += f"\n🔧 **Damage:**\n{damage_text}\n(Max Rolls: {player.max_rolls_allowed})"
            else:
                line += f" | ✅ Normal (Max Rolls: {player.max_rolls_allowed})"
            # --- End Damage Status ---
            standings_lines.append(line)
            
        # --- Use helper function to truncate if needed --- 
        standings_text = _truncate_lines(standings_lines, 1000) # Use 1000 as a safe limit < 1024
        # --- End truncation --- 

        if not standings_text: standings_text = "No players finished." # Fallback?

        embed.add_field(name=standings_title, value=standings_text, inline=False)

    # Add Ready/Waiting status
    # Prioritize the passed view object for this check
    ready_list_str = "N/A"
    waiting_list_str = "N/A"
    
    print(f"[Checkpoint Update] Checking passed view for Ready/Waiting. Passed view type: {type(view)}")
    if isinstance(view, CheckpointView):
        # Access ready_players directly from the passed view instance
        ready_player_ids = view.ready_players 
        all_player_ids = set(race.players.keys())
        waiting_player_ids = all_player_ids - ready_player_ids
        print(f"[Checkpoint Update] Ready IDs: {ready_player_ids}, Waiting IDs: {waiting_player_ids}")
        
        ready_mentions = [f"<@{pid}>" for pid in sorted(list(ready_player_ids))]
        waiting_mentions = [f"<@{pid}>" for pid in sorted(list(waiting_player_ids))]
        
        ready_list_str = "\n".join(ready_mentions) if ready_mentions else "*None*"
        waiting_list_str = "\n".join(waiting_mentions) if waiting_mentions else "*None*"
        
        # Swap order
        embed.add_field(name="⏳ Waiting Players", value=waiting_list_str, inline=True)
        embed.add_field(name="✅ Ready Players", value=ready_list_str, inline=True)
        embed.add_field(name="_ _", value="_ _", inline=True) # Spacer
        print(f"[Checkpoint Update] Added Ready/Waiting fields based on passed view.")
    else:
        # This might happen if called from timeout with view=None, or if initial call had wrong view type
        print(f"[Checkpoint Update] Skipped Ready/Waiting fields (Passed view is None or not CheckpointView). Type: {type(view)}")
        pass 
    # --- Next Leg Info (if race not complete) --- 
    if not race.is_race_complete():
        # current_leg_index points to the next leg to be run
        next_leg_index = race.current_leg_index 
        if next_leg_index < len(race.legs):
            next_leg = race.legs[next_leg_index]
            
            next_leg_title = f"🚦 Next Leg: {next_leg.name} 🚦"
            leg_info_value = (
                f"**Target:** {next_leg.target_distance} Miles | "
                f"**Heat:** {next_leg.heat_at_start}"
            )
            
            weather_text = f"**Weather:** {next_leg.weather.value}"
            if next_leg.weather != Weather.CLEAR_SKIES:
                 weather_text += f" ({next_leg.weather.effect})"
            leg_info_value += f"\n{weather_text}"

            # Add Next Leg Multiplier Info
            # Calculate multiplier based on the upcoming leg's index (0-based)
            next_leg_number = next_leg_index + 1 
            next_multiplier = 1.0
            if next_leg_number <= 3: next_multiplier = 1.0
            elif next_leg_number <= 6: next_multiplier = 1.5
            else: next_multiplier = 2.0
            
            if next_multiplier > 1.0:
                leg_info_value += f"\n**Next Leg Points x{next_multiplier}!**"
        else:
             print(f"[Checkpoint] Warning: Next leg index {next_leg_index} out of bounds.")

    elif not is_initial_checkpoint: # Only show completion message if not the first checkpoint
        embed.add_field(name="🏁 Race Complete! 🏁", value="Final standings above.", inline=False)

    # Footer with timer and repair info
    footer_text = "Use the Repair button below (costs 1 max roll per leg permanently)."
    # if remaining_time is not None and remaining_time > 0:
    #      footer_text = f"Checkpoint Ends In: {remaining_time}s | {footer_text}"
    # elif remaining_time == 0:
    #      footer_text = f"Checkpoint Ended | {footer_text}"
        
    embed.set_footer(text=footer_text)

    try:
        # Use the view passed (if any) or fallback to state (mainly for timeout)
        view_to_use = view if view is not None else active_views.get(channel_id) 
        await message.edit(embed=embed, view=view_to_use)
    except discord.HTTPException as e:
        # ... (error handling) ...
        pass
    # --- End Full Implementation ---

async def check_leg_completion(channel_id: int):
    """Checks if all players in the race have finished the leg."""
    if channel_id not in active_races:
        return # Race ended or doesn't exist

    race = active_races[channel_id]
    # Ensure we are actually *in* a leg
    if race.current_leg_index < 0 or race.current_leg_index >= len(race.legs):
        # print(f"[check_leg_completion] Not in a valid leg ({race.current_leg_index}). Skipping check.")
        return

    all_players_done = True
    for player in race.players.values():
        # A player is done if they held, overshot, or ran out of rolls for *this* leg
        if not (player.is_held or player.has_overshot or player.rolls_remaining <= 0):
            all_players_done = False
            break
            
    if all_players_done:
        print(f"All players finished leg {race.current_leg_index + 1} in channel {channel_id}.")
        timer_task = race_timers.get(channel_id)
        if timer_task and not timer_task.done():
            print(f"Cancelling leg timer for channel {channel_id} due to early completion.")
            timer_task.cancel()
        else:
             print(f"All players finished, but timer task not found or already done for channel {channel_id}.")
            
        # Remove the GameView before transitioning
        active_views.pop(channel_id, None) 
        print(f"[Check Leg Completion] Popped GameView from active_views for {channel_id}")
        
        await transition_to_checkpoint(channel_id)
    # else:
        # print(f"[check_leg_completion] Leg not finished in channel {channel_id}.")

async def transition_to_checkpoint(channel_id: int):
    """Ends the current leg, calculates points, and shows the checkpoint screen or end screen."""
    print(f"Transitioning to checkpoint/end for channel {channel_id}")
    # ... (get race, remove timer) ...

    race = active_races[channel_id]

    # --- Calculate points for the leg that just finished --- 
    if race.current_leg_index >= 0 and race.current_leg_index < len(race.legs):
        print(f"Ending leg {race.current_leg_index + 1} and calculating points.")
        try: 
            race.end_leg() 
        except Exception as e: 
            print(f"Error during race.end_leg: {e}")
            traceback.print_exc()
            pass # Proceed anyway? Might lead to inconsistent state but avoids deadlock
    else: 
        print(f"Warning: Invalid index {race.current_leg_index} when trying to end leg.")

    # --- Attempt to generate the *next* leg's data --- 
    next_leg = None
    try: 
        # generate_next_leg returns None if max_legs is reached
        # It also increments current_leg_index internally IF successful
        next_leg = race.generate_next_leg() 
    except Exception as e: 
        print(f"Error during race.generate_next_leg: {e}")
        traceback.print_exc()
        # Treat generation errors as race-ending conditions for safety
        next_leg = None 
        
    # --- Decide next step based ONLY on whether the next leg exists --- 
    if next_leg:
        # If we successfully generated a next leg, show the checkpoint screen
        print(f"Showing checkpoint screen for leg {race.current_leg_index + 1} (max: {race.max_legs}).")
        await show_checkpoint_screen(channel_id)
    else:
        # If generate_next_leg returned None (max legs reached) or failed
        # Double-check completion status for logging clarity
        completion_status = race.is_race_complete() 
        print(f"generate_next_leg failed/returned None. Race complete status: {completion_status}. Showing end screen for {channel_id}.")
        if not completion_status:
             print(f"[WARNING] Race ending because generate_next_leg failed, but is_race_complete() returned False (Index: {race.current_leg_index}, Max: {race.max_legs}). Proceeding to end screen anyway.")
        await show_race_end_screen(channel_id)


# --- Discord Views ---

# === Helper to Assign Default Names ===
def assign_default_car_name(player: Player):
    """Assigns a random default car name if one isn't set."""
    if player.car_name is None:
        try:
            # Ensure config lists exist and are not empty
            if not hasattr(config, 'CAR_ADJECTIVES') or not config.CAR_ADJECTIVES:
                print("[Warning] config.CAR_ADJECTIVES not found or empty.")
                raise ValueError("Missing adjective list")
            if not hasattr(config, 'CAR_NOUNS') or not config.CAR_NOUNS:
                print("[Warning] config.CAR_NOUNS not found or empty.")
                raise ValueError("Missing noun list")

            adj = random.choice(config.CAR_ADJECTIVES)
            noun = random.choice(config.CAR_NOUNS)
            player.car_name = f"{adj} {noun}"
            print(f"Assigned default car name to {player.id}: {player.car_name}")
        except (IndexError, ValueError) as e:
            # Fallback if config lists are empty or missing attributes
            print(f"[Error] Cannot assign default name due to config lists: {e}")
            player.car_name = "Default Racer"
        except Exception as e:
            print(f"[Error] Unexpected error assigning default car name: {e}")
            traceback.print_exc()
            player.car_name = "Racer X"
# === End Helper ===


# --- PlayerHUDView (New View for Ephemeral Player HUD) ---
class PlayerHUDView(discord.ui.View):
    def __init__(self, race: Race, player_id: int):
        super().__init__(timeout=None) 
        self.race = race
        self.player_id = player_id
        try:
            self.player = self.race.players[self.player_id]
        except KeyError:
            print(f"[PlayerHUDView Error] Player {player_id} not found in race.")
            self.player = None
            for item in self.children:
                 if isinstance(item, discord.ui.Button): item.disabled = True

        if self.player:
             self._update_buttons() 

    # --- Helper to create HUD Embed ---
    def _create_hud_embed(self) -> discord.Embed:
        if not self.player:
            return discord.Embed(title="Error", description="Player data not found.", color=discord.Color.red())

        embed = discord.Embed(title=f"⚙️ {self.player.name}'s HUD ⚙️", color=discord.Color.blue())
        try:
            leg = self.race.legs[self.race.current_leg_index]
            target = leg.target_distance
        except IndexError:
            return discord.Embed(title="Error", description="Race leg ended.", color=discord.Color.greyple())

        if self.player.has_overshot: embed.color = discord.Color.red()
        elif self.player.is_held: embed.color = discord.Color.green()

        # --- Standard Fields (Indices 0, 1, 2) ---
        embed.add_field(name="Progress", value=f"**{self.player.total_distance}** / {target}", inline=True) # Index 0
        embed.add_field(name="Rolls Left", value=f"**{self.player.rolls_remaining}** / {self.player.max_rolls_allowed}", inline=True) # Index 1
        gear_display = self.player.current_gear
        forced_gear = self.player._get_forced_gear()
        if forced_gear: gear_display = forced_gear
        if not forced_gear or forced_gear != Gear.FIFTH:
             max_gear = self.player._max_gear_allowed()
             if gear_display.value > max_gear.value: gear_display = max_gear
        embed.add_field(name="Current Gear", value=f"**{gear_display.name}** (d{gear_display.die_size})", inline=True) # Index 2

        # --- ADD SPEEDOMETER FIELD (Index 3) ---
        speed_str = "-- MPH ❓" # Default if no roll history
        if self.player.roll_history:
            try:
                # Get the data from the most recent roll entry
                last_gear, last_rolls_list, last_final_value = self.player.roll_history[-1]
                
                # === USE FINAL VALUE FOR SPEED CALC & EMOJI ===
                # Determine the single raw roll value relevant for display clarity if needed elsewhere (not directly for speed)
                # effective_raw_roll logic (can be simplified if only used here)
                # ... (effective_raw_roll calculation - keep for now if needed later, but speed uses final_value) ...
                effective_raw_roll = 0
                if len(last_rolls_list) == 1:
                    effective_raw_roll = last_rolls_list[0]
                elif len(last_rolls_list) == 2:
                    if leg.weather == Weather.RAIN: effective_raw_roll = max(last_rolls_list)
                    elif leg.weather == Weather.FOG: effective_raw_roll = min(last_rolls_list)
                    else: effective_raw_roll = last_rolls_list[0] 
                
                # Calculate speed based on the final value added (includes raid doubling)
                speed = last_final_value * 15
                indicator = ""
                # Assign emoji based on the final value
                if 1 <= last_final_value <= 5:
                    indicator = "🦥"
                elif 6 <= last_final_value <= 10:
                    indicator = "🐇"
                elif 11 <= last_final_value <= 15:
                    indicator = "🐎"
                elif 16 <= last_final_value <= 20:
                    indicator = "🐆"
                elif 21 <= last_final_value <= 30:
                    indicator = "✈️"
                elif 31 <= last_final_value <= 40: # Max possible is 20 * 2
                    indicator = "🚀"
                else: # Handle unexpected values
                    indicator = "💥" 
                speed_str = f"{speed} MPH {indicator}"
                # === END FINAL VALUE USAGE ===
            except Exception as e:
                 print(f"[Speedo Error] Could not process roll history: {e}")
                 speed_str = "ERR MPH ❓"
                 
        embed.add_field(name="⏲️ Speed", value=speed_str, inline=True) # Index 3
        # --- END SPEEDOMETER --- 

        # --- ADD ROLL HISTORY FIELD (Index 4) ---
        subscript_map = {1: "₁", 2: "₂", 3: "₃", 4: "₄", 5: "₅"}
        roll_hist_parts = []
        if self.player.roll_history:
            try:
                leg = self.race.legs[self.race.current_leg_index] # Need leg for context
                for gear, rolls_list, final_value in self.player.roll_history:
                    sub = subscript_map.get(gear.value, "?")
                    expression = ""
                    base_value = 0

                    # 1. Determine base expression and value based on rolls_list and weather
                    if len(rolls_list) == 1:
                        base_value = rolls_list[0]
                        expression = str(base_value)
                    elif len(rolls_list) == 2:
                        if leg.weather == Weather.RAIN:
                            base_value = max(rolls_list)
                            expression = f"max({rolls_list[0]}, {rolls_list[1]})"
                        elif leg.weather == Weather.FOG:
                            base_value = min(rolls_list)
                            expression = f"min({rolls_list[0]}, {rolls_list[1]})"
                        else: # Fallback for unexpected 2 rolls
                            base_value = rolls_list[0] 
                            expression = f"{rolls_list[0]},{rolls_list[1]}?"
                    else: # Fallback for > 2 rolls?
                        base_value = final_value
                        expression = "?"

                    # 2. Check for Traction Control capping
                    tc_applied = False
                    if base_value >= config.TC_THRESHOLD:
                        expression = f"min({expression}, 20)" 
                        # The intermediate value after TC is potentially 20
                        intermediate_value = 20 
                        tc_applied = True
                    else:
                        intermediate_value = base_value

                    # 3. Check for Raid doubling
                    raid_applied = False
                    # Check if raid is active AND if the final value matches the expected doubled value
                    if leg.is_police_raid and final_value == intermediate_value * 2:
                        # Only wrap in parentheses if TC was also applied or if it was already max/min
                        if tc_applied or len(rolls_list) > 1:
                             expression = f"({expression} * 2)"
                        else:
                             expression = f"{expression} * 2"
                        raid_applied = True

                    # 4. Construct final display string
                    # Show the full expression only if TC, Raid, or Weather was involved
                    show_expression = tc_applied or raid_applied or len(rolls_list) > 1
                    if show_expression:
                        entry_str = f"{expression} = {final_value}{sub}"
                    else: # Simple case, just the final value
                        entry_str = f"{final_value}{sub}"
                    
                    roll_hist_parts.append(entry_str)
                
                # Join with newline instead of ' + '
                roll_hist_text = "\n".join(roll_hist_parts)
                if not roll_hist_text: roll_hist_text = "*Error parsing history*" # Fallback
            except IndexError:
                roll_hist_text = "*Error fetching leg data*"
            except Exception as e:
                print(f"[Roll History Error] {e}")
                traceback.print_exc() # Print full traceback for debugging
                roll_hist_text = "*Error generating history*"
            # Use simpler title now
            embed.add_field(name="Roll History", value=f"`{roll_hist_text}`", inline=False) # Index 4
        else:
            embed.add_field(name="Roll History", value="*No rolls yet*", inline=False) # Index 4
        # --- END ROLL HISTORY ---

        # --- ADD DAMAGE FIELD (Index 5) ---
        if self.player.damage:
            damage_text = "\n".join([f"• {d.type.value} ({d.severity.value})" for d in self.player.damage])
            embed.add_field(name="🔧 Damage", value=damage_text, inline=False) # Index 5
        # --- END DAMAGE FIELD ---

        return embed
    # --- End Helper ---

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Allow only the specific player for this HUD to interact
        if interaction.user.id == self.player_id:
            # Also check if the race and leg are still valid
            if interaction.channel_id in active_races and \
               active_races[interaction.channel_id] == self.race and \
               self.race.current_leg_index >= 0 and \
               self.race.current_leg_index < len(self.race.legs):
                 self._update_buttons()
                 return True
            else:
                 await interaction.response.send_message("The race leg has ended or changed.", ephemeral=True)
                 return False
        else:
            # User is not the owner of this HUD
            await interaction.response.send_message("This is not your HUD!", ephemeral=True)
            return False

    def _update_buttons(self):
         """ Updates the button states based on the player state. """
         if not self.player: # Safety check
             for item in self.children: 
                  if isinstance(item, discord.ui.Button): item.disabled = True
             return
             
         # Get player and leg state
         try:
             leg = self.race.legs[self.race.current_leg_index]
             target_distance = leg.target_distance # Get target distance
         except IndexError:
             # Leg ended, disable all
             for item in self.children: 
                  if isinstance(item, discord.ui.Button): item.disabled = True
             return

         can_shift_up = self.player.can_shift_up()
         can_shift_down = self.player.can_shift_down()
         can_roll = self.player.rolls_remaining > 0 and not self.player.is_held and not self.player.has_overshot
         if leg.weather == Weather.SWELTERING and self.player.last_action == "roll":
             can_roll = False 
         can_hold = not self.player.is_held and not self.player.has_overshot and len(self.player.roll_history) > 0
         roll_required_before_shift = self.player.last_action == "shift"

         # Determine gear labels/dice sizes
         current_gear_display = self.player.current_gear
         forced_gear = self.player._get_forced_gear()
         if forced_gear: current_gear_display = forced_gear
         if not forced_gear or forced_gear != Gear.FIFTH:
             max_gear = self.player._max_gear_allowed()
             if current_gear_display.value > max_gear.value: current_gear_display = max_gear

         # --- Update Button States --- 
         # Shift Up
         # Disable if cannot shift up OR held/overshot OR roll required first
         self.shift_up.disabled = not can_shift_up or self.player.is_held or self.player.has_overshot or roll_required_before_shift 
         next_gear_val = self.player.current_gear.value + 1
         if next_gear_val <= Gear.FIFTH.value and next_gear_val <= self.player._max_gear_allowed().value:
              self.shift_up.label = f"Shift Up (d{Gear(next_gear_val).die_size})"
         else:
              self.shift_up.label = "Shift Up (Max/Blocked)"
              self.shift_up.disabled = True

         # Shift Down
         # Disable if cannot shift down OR held/overshot OR roll required first
         self.shift_down.disabled = not can_shift_down or self.player.is_held or self.player.has_overshot or roll_required_before_shift
         prev_gear_val = self.player.current_gear.value - 1
         if prev_gear_val >= Gear.FIRST.value:
              self.shift_down.label = f"Shift Down (d{Gear(prev_gear_val).die_size})"
         else:
              self.shift_down.label = "Shift Down (Min)"
              self.shift_down.disabled = True

         # Roll
         self.roll.disabled = not can_roll
         self.roll.label = f"Roll d{current_gear_display.die_size} ({self.player.rolls_remaining} left)"

         # Hold
         self.hold.disabled = not can_hold
         # Add target distance to Hold label
         self.hold.label = f"Hold {self.player.total_distance} / {target_distance}"

    # --- Button Callbacks (Simplified) ---
    @discord.ui.button(label="Shift Down", style=discord.ButtonStyle.primary, custom_id="phud_shift_down")
    async def shift_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.player: return

        shifted = self.player.shift_down()
        if shifted:
            self.player.last_action = "shift" 
            self._update_buttons() 
            embed = self._create_hud_embed()
            try:
                # Use edit_message as the response
                await interaction.response.edit_message(embed=embed, view=self)
                # Update Public Display
                await update_race_message(interaction.channel_id, self.race, view=None)
                # === END CONFIRM ===
            except discord.HTTPException as e:
                 print(f"Error editing player HUD/updating main display after shift down: {e}")
            # Check leg completion after responding
            if interaction.channel_id: await check_leg_completion(interaction.channel_id)
        else:
            # Still send message if the core game logic shift fails unexpectedly
            # Respond directly as no prior response sent
            try:
                 await interaction.response.send_message("Shift down failed unexpectedly in game logic.", ephemeral=True)
            except discord.InteractionResponded: # If edit_message somehow got called above despite shift failing
                 await interaction.followup.send("Shift down failed unexpectedly in game logic.", ephemeral=True)
            except Exception as e:
                 print(f"Error sending shift down failure message: {e}")

    @discord.ui.button(label="Roll", style=discord.ButtonStyle.success, custom_id="phud_roll")
    async def roll(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.player: return
        try:
            leg = self.race.legs[self.race.current_leg_index]
        except IndexError:
             await interaction.response.send_message("Race leg ended.", ephemeral=True)
             return
        
        try:
            roll_value, immediate_overshoot, requires_shift_after = self.player.roll(leg.weather, leg.is_police_raid)
            self.player.last_action = "roll"
        except Exception as e:
             print(f"Error during player.roll for {self.player_id}: {e}")
             await interaction.response.send_message("An error occurred while rolling.", ephemeral=True)
             return
        
        overshoot_message = None
        damage_applied = None
        # Initial check for overshoot
        car_prefix = f"Your **{self.player.car_name}**" if self.player.car_name else "Your car"
        if immediate_overshoot:
            overshoot_message = f"💥 **Black Ice Overshoot!** {car_prefix}'s d20 roll exceeded 15."
            damage_applied = self.player.apply_damage(1, self.race) # Apply damage for Black Ice
            # Add description if damage applied
            if damage_applied:
                # Construct damage info separately and join with newline
                damage_info = f"💥 It sustained **{damage_applied.severity.value} {damage_applied.type.value}**! ({damage_applied.type.description})"
                overshoot_message += "\n" + damage_info
        # Check total distance overshoot
        elif self.player.total_distance > leg.target_distance:
            overshoot_amount = self.player.total_distance - leg.target_distance
            overshoot_message = f"🔴 **Overshot by {overshoot_amount}!**"
            damage_applied = self.player.apply_damage(overshoot_amount, self.race) # Sets has_overshot flag
            # Add description if damage applied
            if damage_applied:
                # Construct damage info separately and join with newline
                damage_info = f"💥 {car_prefix} sustained **{damage_applied.severity.value} {damage_applied.type.value}**! ({damage_applied.type.description})"
                overshoot_message += "\n" + damage_info

        self._update_buttons()
        embed = self._create_hud_embed()
        
        try:
            await interaction.response.edit_message(embed=embed, view=self)
            await update_race_message(interaction.channel_id, self.race, view=None)
        except discord.HTTPException as e:
             print(f"Error editing player HUD/updating main display after roll: {e}")
             # Don't check completion if HUD update failed, could lead to inconsistent state
             return 
             
        # Send followups *after* the main response/updates
        if overshoot_message:
             try: await interaction.followup.send(overshoot_message, ephemeral=True)
             except discord.HTTPException as e: print(f"Error sending overshoot followup: {e}")
             
        # Check leg completion at the end
        if interaction.channel_id: 
            await check_leg_completion(interaction.channel_id)

    @discord.ui.button(label="Shift Up", style=discord.ButtonStyle.primary, custom_id="phud_shift_up")
    async def shift_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.player: return

        # Relying on _update_buttons disabled state for eligibility
        shifted = self.player.shift_up()
        if shifted:
            self.player.last_action = "shift" 
            self._update_buttons()
            embed = self._create_hud_embed()
            try:
                # Use edit_message as the response
                await interaction.response.edit_message(embed=embed, view=self)
                # Update Public Display
                await update_race_message(interaction.channel_id, self.race, view=None)
                # === END CONFIRM ===
            except discord.HTTPException as e:
                 print(f"Error editing player HUD/updating main display after shift up: {e}")
            # Check leg completion after responding
            if interaction.channel_id: await check_leg_completion(interaction.channel_id)
        else:
            # Still send message if the core game logic shift fails unexpectedly
            # Respond directly as no prior response sent
            try:
                 await interaction.response.send_message("Shift up failed unexpectedly in game logic.", ephemeral=True)
            except discord.InteractionResponded:
                 await interaction.followup.send("Shift up failed unexpectedly in game logic.", ephemeral=True)
            except Exception as e:
                 print(f"Error sending shift up failure message: {e}")

    @discord.ui.button(label="Hold", style=discord.ButtonStyle.secondary, custom_id="phud_hold")
    async def hold(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.player: return

        # Relying on _update_buttons disabled state for eligibility
        self.player.is_held = True
        self.player.last_action = "hold"
        self._update_buttons()
        embed = self._create_hud_embed()
        
        try:
            await interaction.response.edit_message(embed=embed, view=self)
            await update_race_message(interaction.channel_id, self.race, view=None)
        except discord.HTTPException as e:
             print(f"Error editing player HUD/updating main display after hold: {e}")
             # Don't check completion if HUD update failed
             return 
             
        # Check leg completion at the end
        if interaction.channel_id: 
            await check_leg_completion(interaction.channel_id)

# --- End PlayerHUDView ---


# --- GameView (Simplified Public View) ---
class GameView(discord.ui.View):
    def __init__(self, race: Race, channel_id: int):
        super().__init__(timeout=None)
        self.race = race
        self.channel_id = channel_id
        # --- NEW STATE ---
        self.go_clicked_players: set[int] = set()
        self.countdown_active = True # True during the initial 3 seconds
        # --- END NEW STATE ---
        self._update_go_button_state() # Set initial button state

    def _update_go_button_state(self):
        """Helper to set the GO button's text, style, and disabled state."""
        go_button = discord.utils.get(self.children, custom_id="rpm_show_hud")
        if not go_button: return

        # Fetch current players - handle potential race ending during view lifetime
        current_race = active_races.get(self.channel_id)
        if not current_race or current_race != self.race:
             # Race ended or changed, disable button if found
             if go_button:
                  go_button.disabled = True
                  go_button.label = "Race Ended"
                  go_button.style = discord.ButtonStyle.secondary # Ensure greyed out
             return

        all_player_ids = set(current_race.players.keys()) # Use current player list
        all_ready = self.go_clicked_players.issuperset(all_player_ids) and all_player_ids # Ensure not empty set

        if self.countdown_active:
            go_button.label = "3... 2... 1..."
            go_button.style = discord.ButtonStyle.secondary
            go_button.disabled = True
        elif not all_ready:
            go_button.label = "GO!"
            go_button.style = discord.ButtonStyle.success # Changed to Green for GO!
            go_button.disabled = False
        else: # All players have clicked GO!
            go_button.label = "Race in Progress"
            go_button.style = discord.ButtonStyle.secondary
            go_button.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Check if the race is still active and countdown is not active
        race_valid = interaction.channel_id in active_races and active_races.get(interaction.channel_id) == self.race
        if not race_valid:
             return False # Don't send message if race simply ended
        if self.countdown_active:
             # Send ephemeral message only if user tries to click during countdown
             try: await interaction.response.send_message("The countdown hasn't finished yet!", ephemeral=True)
             except discord.HTTPException: pass # Ignore if interaction already responded
             return False
        return True # Race is valid and countdown is over

    # Button to show/refresh player HUD - Style/Label set by _update_go_button_state
    @discord.ui.button(label="...", style=discord.ButtonStyle.secondary, custom_id="rpm_show_hud") # Placeholder
    async def show_hud(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check now handles the countdown check

        print(f"[show_hud] Interaction received from {interaction.user.id} in {interaction.channel_id}")
        await interaction.response.defer(ephemeral=True)
        print(f"[show_hud] Interaction deferred.")

        race, player = await get_race_and_player(interaction)
        print(f"[show_hud] Fetched race: {'Exists' if race else 'None'}, player: {'Exists' if player else 'None'}")

        # === HANDLE PLAYER NOT FOUND / LEG ENDED (Simplified) ===
        if not race or not player:
            print(f"[show_hud] Race or player not found. Sending followup...")
            await interaction.followup.send("Could not find your race or player data. Has the leg ended?", ephemeral=True)
            return
        if race.current_leg_index < 0 or race.current_leg_index >= len(race.legs):
             print(f"[show_hud] Leg not active. Sending followup...")
             await interaction.followup.send("The race leg is not currently active.", ephemeral=True)
             return
        # === END HANDLE ===

        # --- HANDLE 'GO!' CLICK LOGIC ---
        player_id = interaction.user.id
        if player_id not in self.go_clicked_players:
            self.go_clicked_players.add(player_id)
            print(f"[GameView] Player {player_id} clicked GO! ({len(self.go_clicked_players)}/{len(race.players)} ready)")

            # Check if all current players have clicked GO!
            current_player_ids = set(race.players.keys()) # Get fresh list
            if self.go_clicked_players.issuperset(current_player_ids) and current_player_ids:
                print(f"[GameView] All {len(current_player_ids)} players clicked GO! Updating button.")
                self._update_go_button_state() # Update to "Race in Progress"
                # Edit the main race message
                if interaction.message: # Get message from interaction
                    try:
                        await interaction.message.edit(view=self)
                    except discord.HTTPException as e:
                        if e.code not in [10008]: # Ignore Unknown Message
                            print(f"Error editing main message view after all GO clicks: {e}")
                else:
                     print("[GameView] Warning: interaction.message not found, cannot update main view state.")
            # Else: Not all players ready, button state remains "GO!"
        # --- END 'GO!' CLICK LOGIC ---

        # --- EXISTING HUD DISPLAY LOGIC ---
        print(f"[show_hud] Creating HUD embed...")
        # Use PlayerHUDView's embed creation logic directly
        try:
             hud_view_for_embed = PlayerHUDView(race, player.id)
             embed = hud_view_for_embed._create_hud_embed()
        except Exception as e:
             print(f"[show_hud] Error creating HUD embed via PlayerHUDView: {e}")
             traceback.print_exc()
             await interaction.followup.send("Error preparing your HUD display.", ephemeral=True)
             return

        print(f"[show_hud] Creating PlayerHUDView...")
        try:
            hud_view = PlayerHUDView(race, player.id)
            print(f"[show_hud] PlayerHUDView created successfully.")
        except Exception as e:
            print(f"[show_hud] Error creating PlayerHUDView: {e}")
            traceback.print_exc()
            await interaction.followup.send("Error preparing your HUD display.", ephemeral=True)
            print(f"[show_hud] 'Error preparing HUD' followup sent.")
            return

        print(f"[show_hud] Attempting to send final HUD followup...")
        try:
            await interaction.followup.send(embed=embed, view=hud_view, ephemeral=True)
            print(f"[show_hud] Final HUD followup sent successfully.")
        except Exception as e:
            print(f"[show_hud] ERROR sending final HUD followup: {e}")
            traceback.print_exc()
        # --- END EXISTING HUD DISPLAY LOGIC ---

    # Removed interaction_check duplication
# --- End GameView ---


class CheckpointView(discord.ui.View):
    def __init__(self, race: Race, channel_id: int):
        super().__init__(timeout=config.CHECKPOINT_TIME) 
        self.race = race
        self.channel_id = channel_id
        self.ready_players: set[int] = set() 
        
        # Start with buttons disabled until load
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        race, player = await get_race_and_player(interaction)
        if not race or self.race != race:
             return False
        if not player:
            await interaction.response.send_message("You are not part of this race's checkpoint.", ephemeral=True)
            return False
            
        # Dynamically update Ready button state
        ready_button = discord.utils.get(self.children, custom_id="rpm_ready")
        if ready_button:
             is_ready = player.id in self.ready_players
             ready_button.disabled = is_ready
             ready_button.label = "Ready ✅" if is_ready else "Ready"
        # === END DYNAMIC UPDATE ===
           
        # If we got here, interaction is valid for this view
        return True

    # ... (repair logic moved below) ...

    @discord.ui.button(label="Repair", style=discord.ButtonStyle.danger, custom_id="rpm_repair")
    async def repair(self, interaction: discord.Interaction, button: discord.ui.Button):
        race = self.race 
        player = race.players.get(interaction.user.id)
        if not player: 
             await interaction.response.send_message("Error finding player data.", ephemeral=True)
             return
             
        # === ADD EXPLICIT CHECKS AND EPHEMERAL ERRORS ===
        if not player.damage:
            await interaction.response.send_message("❌ You have no damage to repair!", ephemeral=True)
            return
        # Check if enough rolls remain (need at least 2 to sacrifice 1)
        if player.max_rolls_allowed <= 1:
            await interaction.response.send_message(f"❌ Cannot repair, need at least 2 max rolls/leg (currently {player.max_rolls_allowed}).", ephemeral=True)
            return
        # === END CHECKS ===
            
        if player.repair():
            # ... (Existing successful repair logic: edit_message, followup.send, update_checkpoint_message) ...
            try:
                await interaction.response.edit_message(view=self) 
            except discord.HTTPException as e:
                 print(f"Error editing view on repair: {e}")
                 pass 
            try:
                 await interaction.followup.send(
                     f"🛠️ All damage repaired! New max dice per leg: **{player.max_rolls_allowed}**",
                     ephemeral=True
                 )
            except discord.HTTPException as e:
                 print(f"Error sending repair followup: {e}")
            await update_checkpoint_message(self.channel_id, self.race, self) 
        else:
             # Should not happen if checks above pass, but handle anyway
             await interaction.response.send_message("Repair failed unexpectedly.", ephemeral=True)

    # ... (Ready Button, Timeout, Wiki) ...

    # --- Ready Button --- 
    @discord.ui.button(label="Ready", style=discord.ButtonStyle.success, custom_id="rpm_ready")
    async def ready_up_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        player_id = interaction.user.id
        if player_id in self.ready_players:
            # Redundant check due to interaction_check, but safe
            await interaction.response.send_message("You are already marked as ready.", ephemeral=True)
            return
    
        self.ready_players.add(player_id)
        
        # Remove direct button modification (handled by interaction_check)
        
        # Edit the message immediately to show the updated state
        await interaction.response.edit_message(view=self)
        
        # Update embed after responding
        await update_checkpoint_message(self.channel_id, self.race, self)
        
        # Check if all players are ready
        # Get current list of active players in the race
        current_player_ids = set(self.race.players.keys())
        num_players = len(current_player_ids)
        num_ready = len(self.ready_players)
        
        print(f"[DEBUG] Player {player_id} readied up. {num_ready}/{num_players} ready.")

        # Check if the set of ready players matches the set of current players
        # Important: Compare against current players, in case someone left during checkpoint
        if self.ready_players.issuperset(current_player_ids):
            print(f"All {num_players} players ready! Starting next leg early.")
            # Stop the timeout countdown
            self.stop()
            
            # Edit the original checkpoint message to remove buttons
            if interaction.message:
                 try: 
                     # Update embed slightly? Or just remove view?
                     # Update message first, THEN start leg to avoid race conditions
                     await interaction.message.edit(content="All players ready! Starting next leg...", embed=None, view=None)
                 except discord.HTTPException as e:
                     print(f"Error editing checkpoint message on ready up: {e}")
            
            # Transition to the next leg
            # Ensure race hasn't completed somehow
            if not self.race.is_race_complete():
                 await start_race_leg(self.channel_id, self.race.current_leg_index)
            else:
                 # Should ideally not happen if readying up, but handle race end
                 await show_race_end_screen(self.channel_id)
        # else: 
            # Not all players ready yet, embed update handled above
            # await update_checkpoint_message(self.channel_id, self.race, self) # Moved update earlier

    async def on_timeout(self):
        print(f"Checkpoint view timed out for channel {self.channel_id}")
        
        # Cleanup view state (handled later in this function or start_race_leg/end_screen)
        
        race = active_races.get(self.channel_id)
        if not race or self.race != race: 
            print(f"Race in channel {self.channel_id} ended or changed before checkpoint timeout completed.")
            return
    
        if self.channel_id in race_messages and "checkpoint" in race_messages[self.channel_id]:
             channel = bot.get_channel(self.channel_id)
             msg_id = race_messages[self.channel_id]["checkpoint"]
             message = await fetch_message(channel, msg_id)
             if message:
                 try:
                     # Update message to remove buttons (view=None) and show timeout status
                     await update_checkpoint_message(self.channel_id, self.race, view=None)
                 except discord.HTTPException as e:
                     if e.code not in [10008]: print(f"Error editing checkpoint message on timeout: {e}")

        if race.is_race_complete():
            print(f"Checkpoint timeout: Race complete, showing end screen for channel {self.channel_id}")
            await show_race_end_screen(self.channel_id)
        else:
            print(f"Checkpoint timeout: Starting next leg ({race.current_leg_index + 1}) for channel {self.channel_id}")
            await start_race_leg(self.channel_id, race.current_leg_index)

    # === Wiki Button Callback ===
    @discord.ui.button(label="Game Wiki", style=discord.ButtonStyle.secondary, custom_id="rpm_wiki", row=1)
    async def show_wiki(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(title="📜 RPM Game Wiki 📜", description="Quick reference for game mechanics.", color=discord.Color.purple())

        # --- Damage Types & Severities --- 
        embed.add_field(name="🔧 Damage System", 
                        value="Caused by Overshoot. Stacks additively (max Severe). Repair costs 1 Max Roll.", 
                        inline=False)
        # Use a multi-line string for severity
        severity_text = """Minor (1-5)
Moderate (6-10)
Major (11-15)
Severe (16+)"""
        embed.add_field(name="Severity (Miles Over)", value=severity_text, inline=True)
        embed.add_field(name="_ _", value="_ _", inline=True); embed.add_field(name="_ _", value="_ _", inline=True)

        for dt in DamageType:
            desc = dt.description # Get base description
            # Append multi-line details
            details = ""
            if dt == DamageType.ENGINE:
                details = """\
*Limits: Mnr→4th, Mod→3rd, Mjr→2nd, Sev→1st*"""
            elif dt == DamageType.FUEL:
                details = """\
*Rolls: Mnr→Last 1, Mod→Last 2, Mjr→Last 3, Sev→Last 4*"""
            elif dt == DamageType.NAVIGATION:
                details = """\
*Shifts: Mnr→1st, Mod→1st-2nd, Mjr→1st-3rd, Sev→All*"""
            elif dt == DamageType.WINDSHIELD:
                details = """\
*Fields: Mnr→1, Mod→2, Mjr→3, Sev→3*""" # Corrected Severe Windshield based on doc
            elif dt == DamageType.MUFFLER:
                details = """\
*Heat+: Mnr→+1, Mod→+2, Mjr→+3, Sev→+4*"""
            elif dt == DamageType.TRACTION_CONTROL:
                 details = """\
*Caps Roll: Mnr→>18, Mod→>15, Mjr→>12, Sev→>9 (Result becomes 20)*"""
            
            embed.add_field(name=dt.value, value=f"{desc}{details}", inline=True)
        # Add spacer fields if needed to align last row (max 3 inline per row)
        num_damage_fields = 1 + len(DamageType) # +1 for Severity field
        if num_damage_fields % 3 == 2: # If 2 fields in last row
             embed.add_field(name="_ _", value="_ _", inline=True) # Add 1 spacer
        
        # --- Weather Effects --- 
        embed.add_field(name="_ _", value="_ _", inline=False) # Section break
        embed.add_field(name="🌦️ Weather Effects", value="Affects all players for the entire leg.", inline=False)
        for w in Weather:
            embed.add_field(name=w.value, value=w.effect, inline=True)
        # Add spacer fields if needed
        num_weather_fields = len(Weather)
        if num_weather_fields % 3 == 1: # If 1 field in last row
             embed.add_field(name="_ _", value="_ _", inline=True)
             embed.add_field(name="_ _", value="_ _", inline=True)
        elif num_weather_fields % 3 == 2: # If 2 fields in last row
             embed.add_field(name="_ _", value="_ _", inline=True)
             
        # --- Police Heat & Raids --- 
        embed.add_field(name="_ _", value="_ _", inline=False) # Section break
        embed.add_field(name="🚓 Police Heat & Raids", value="Manage your heat carefully!", inline=False)
        # Combine police info into a single field
        police_info = (
            f"**Heat Gain:** +1 Heat per Overshoot (any player). Muffler Damage adds bonus heat.\n"
            f"**Raid Check:** Start of Leg: Roll d20. If roll ≤ Heat, it's a Raid!\n"
            f"**Raid Effect:** All dice roll results are DOUBLED for the entire leg.\n"
            f"**Heat Reset:** After a Raid leg concludes, Heat is reduced by 10 (minimum 0)."
        )
        embed.add_field(name="Mechanics", value=police_info, inline=False)

        try:
            await interaction.response.send_message(embed=embed, ephemeral=True)
        except Exception as e:
            print(f"Error sending wiki embed: {e}")
            try: await interaction.followup.send("Error showing wiki.", ephemeral=True)
            except: pass
    # === End Wiki Button ===

# === Tutorial View ===
class TutorialView(discord.ui.View):
    def __init__(self, channel_id: int, creator_id: int):
        super().__init__(timeout=300.0) # Give 5 minutes to read tutorial
        self.channel_id = channel_id
        self.creator_id = creator_id
        self.message: Optional[discord.Message] = None # To delete later
        self.race_started = False # Flag to prevent timeout action if race started
        self.ready_players: set[int] = set()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        button_id = interaction.data.get("custom_id")
        race = active_races.get(self.channel_id)
        if not race:
             # If race ended mid-tutorial, stop interaction
             return False
        
        if button_id == "rpm_wiki_tutorial":
             return True # Anyone can view wiki
        elif button_id == "rpm_ready_from_tutorial":
            # Only allow players currently in the race to ready up
            if interaction.user.id in race.players:
                 # === DYNAMICALLY UPDATE BUTTON STATE ===
                 ready_button = discord.utils.get(self.children, custom_id="rpm_ready_from_tutorial")
                 if ready_button:
                     is_ready = interaction.user.id in self.ready_players
                     ready_button.disabled = is_ready
                     ready_button.label = "Ready ✅" if is_ready else "Ready!"
                 # === END DYNAMIC UPDATE ===
                 return True
            else:
                 await interaction.response.send_message("You are not part of this race.", ephemeral=True)
                 return False
        else:
             # Unknown button or interaction
             return False

    async def _update_tutorial_message(self):
        """Helper to update the tutorial message embed with Ready/Waiting lists."""
        if not self.message or not self.message.embeds:
             print("[Tutorial Update] Error: Message or embed not found.")
             return
             
        race = active_races.get(self.channel_id)
        if not race:
             print("[Tutorial Update] Error: Race not found.")
             return # Race likely ended
             
        embed = self.message.embeds[0]
        
        # --- Calculate Ready/Waiting Lists --- 
        all_player_ids = set(race.players.keys())
        waiting_player_ids = all_player_ids - self.ready_players
        
        ready_mentions = [f"<@{pid}>" for pid in sorted(list(self.ready_players))]
        waiting_mentions = [f"<@{pid}>" for pid in sorted(list(waiting_player_ids))]
        
        ready_list_str = "\n".join(ready_mentions) if ready_mentions else "*None*"
        waiting_list_str = "\n".join(waiting_mentions) if waiting_mentions else "*None*"
        
        # --- Remove existing fields if present --- 
        # Find indices of existing fields to remove (more robust than fixed indices)
        field_indices_to_remove = []
        for i, field in enumerate(embed.fields):
            if field.name in ["⏳ Waiting Players", "✅ Ready Players", "_ _"]: # Remove spacer too
                 field_indices_to_remove.append(i)
                 
        # Remove in reverse order to avoid index shifting issues
        for index in sorted(field_indices_to_remove, reverse=True):
             embed.remove_field(index)
             
        # --- Add updated fields --- 
        embed.add_field(name="⏳ Waiting Players", value=waiting_list_str, inline=True)
        embed.add_field(name="✅ Ready Players", value=ready_list_str, inline=True)
        embed.add_field(name="_ _", value="_ _", inline=True) # Spacer
        
        try:
            # Edit the message with the updated embed and the current view state
            await self.message.edit(embed=embed, view=self)
        except discord.HTTPException as e:
            if e.code != 10008: # Ignore Unknown Message
                 print(f"[Tutorial Update] Error editing message: {e}")
                 
    async def _start_race_logic(self, interaction: Optional[discord.Interaction] = None):
        """Contains the logic to actually start the race after everyone is ready."""
        if self.race_started: return # Prevent double start
        self.race_started = True
        self.stop() # Stop this tutorial view

        print(f"Starting race from tutorial for channel {self.channel_id}")

        # Delete the tutorial message
        if self.message:
            try: await self.message.delete()
            except Exception as e: print(f"Error deleting tutorial message: {e}")
        if self.channel_id in race_messages and "tutorial" in race_messages[self.channel_id]:
            del race_messages[self.channel_id]["tutorial"]

        race = active_races.get(self.channel_id)
        if not race: # Race might have ended
            print(f"Race {self.channel_id} ended before tutorial start logic completed.")
            return 
            
        try:
            first_leg = race.generate_next_leg()
            if first_leg:
                await show_checkpoint_screen(self.channel_id)
            else:
                if race.is_race_complete(): await show_race_end_screen(self.channel_id)
                else: raise ValueError("generate_next_leg failed unexpectedly on tutorial start")
        except Exception as e:
            print(f"Error starting race from tutorial: {e}"); traceback.print_exc()
            if interaction:
                 try: await interaction.followup.send("Error starting race...", ephemeral=True)
                 except: pass # Ignore if interaction expired
            await cleanup_race(self.channel_id, "Error starting race from tutorial.")

    @discord.ui.button(label="Game Wiki", style=discord.ButtonStyle.secondary, custom_id="rpm_wiki_tutorial", row=1)
    async def show_wiki(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Reuse the exact same logic from CheckpointView's wiki button
        embed = discord.Embed(title="📜 RPM Game Wiki 📜", description="Quick reference for game mechanics.", color=discord.Color.purple())
        # --- Damage ---
        embed.add_field(name="🔧 Damage System", value="Caused by Overshoot. Stacks additively (max Severe). Repair costs 1 Max Roll.", inline=False)
        embed.add_field(name="Severity (Miles Over)", value="Minor (1-5)\\nModerate (6-10)\\nMajor (11-15)\\nSevere (16+)", inline=True)
        embed.add_field(name="_ _", value="_ _", inline=True); embed.add_field(name="_ _", value="_ _", inline=True)

        for dt in DamageType: # Assumes DamageType enum is imported
            desc = dt.description
            # Use double backslash for newline within f-string
            if dt == DamageType.ENGINE: desc += f"\\n*Limits: Mnr→4th, Mod→3rd, Mjr→2nd, Sev→1st*"
            elif dt == DamageType.FUEL: desc += f"\\n*Rolls: Mnr→Last 1, Mod→Last 2, Mjr→Last 3, Sev→Last 4*"
            elif dt == DamageType.NAVIGATION: desc += f"\\n*Shifts: Mnr→1st, Mod→1st-2nd, Mjr→1st-3rd, Sev→All*"
            elif dt == DamageType.WINDSHIELD: desc += f"\\n*Fields: Mnr→1, Mod→2, Mjr→3, Sev→3*" # Corrected Severe Windshield
            elif dt == DamageType.MUFFLER: desc += f"\\n*Heat+: Mnr→+1, Mod→+2, Mjr→+3, Sev→+4*"
            elif dt == DamageType.TRACTION_CONTROL:
                 desc += f"\\n*Caps Roll: Mnr→>18, Mod→>15, Mjr→>12, Sev→>9 (Result becomes 20)*"
            embed.add_field(name=dt.value, value=desc, inline=True)

        # Add spacer fields if needed to align last row (max 3 inline per row)
        num_damage_fields = 1 + len(DamageType) # +1 for Severity field
        if num_damage_fields % 3 == 2: # If 2 fields in last row
             embed.add_field(name="_ _", value="_ _", inline=True) # Add 1 spacer

        # --- Weather Effects ---
        embed.add_field(name="_ _", value="_ _", inline=False) # Section break
        embed.add_field(name="🌦️ Weather Effects", value="Affects all players for the entire leg.", inline=False)
        for w in Weather: # Assumes Weather enum is imported
            embed.add_field(name=w.value, value=w.effect, inline=True)
        # Add spacer fields if needed
        num_weather_fields = len(Weather)
        if num_weather_fields % 3 == 1: # If 1 field in last row
             embed.add_field(name="_ _", value="_ _", inline=True)
             embed.add_field(name="_ _", value="_ _", inline=True)
        elif num_weather_fields % 3 == 2: # If 2 fields in last row
             embed.add_field(name="_ _", value="_ _", inline=True)

        # --- Police Heat & Raids ---
        embed.add_field(name="_ _", value="_ _", inline=False) # Section break
        embed.add_field(name="🚓 Police Heat & Raids", value="Manage your heat carefully!", inline=False)
        # Combine police info into a single field
        police_info = (
            f"**Heat Gain:** +1 Heat per Overshoot (any player). Muffler Damage adds bonus heat.\n"
            f"**Raid Check:** Start of Leg: Roll d20. If roll ≤ Heat, it's a Raid!\n"
            f"**Raid Effect:** All dice roll results are DOUBLED for the entire leg.\n"
            f"**Heat Reset:** After a Raid leg concludes, Heat is reduced by 10 (minimum 0)."
        )
        embed.add_field(name="Mechanics", value=police_info, inline=False)

        # === USE UPDATED SEND LOGIC ===
        try:
            # Simplify: Always use send_message for the wiki button interaction response.
            await interaction.response.send_message(embed=embed, ephemeral=True)
        except Exception as e:
             print(f"Error sending wiki embed: {e}")
             # Try followup as a fallback ONLY if the initial send_message failed unexpectedly
             # (e.g., if the interaction genuinely expired before the send_message call)
             try:
                 if not interaction.response.is_done(): # Check before trying followup
                     await interaction.followup.send("Error displaying wiki.", ephemeral=True)
             except: pass # Ignore if followup also fails
        # === END UPDATED SEND LOGIC ===

    @discord.ui.button(label="Ready!", style=discord.ButtonStyle.success, custom_id="rpm_ready_from_tutorial", row=1)
    async def ready_up_tutorial(self, interaction: discord.Interaction, button: discord.ui.Button):
        player_id = interaction.user.id
        race = active_races.get(self.channel_id) # Get current race state
        
        if not race or player_id not in race.players:
             # Should be caught by interaction_check, but double-check
             await interaction.response.send_message("Cannot ready up, race state invalid.", ephemeral=True)
             return
             
        if player_id in self.ready_players:
             # This check might be redundant now due to interaction_check disabling, but keep as safety
             await interaction.response.send_message("You are already marked as ready.", ephemeral=True)
             return
             
        self.ready_players.add(player_id)
        # === REMOVE DIRECT BUTTON MODIFICATION ===
        # button.disabled = True # Handled by interaction_check
        # button.label = "Ready ✅" # Handled by interaction_check
        # === END REMOVAL ===
        
        # Respond immediately to update the button state for the user (interaction_check will apply the change)
        await interaction.response.edit_message(view=self)
        
        # Update the embed with the new ready list AFTER responding
        await self._update_tutorial_message()
        
        # Check if all current players are ready
        current_player_ids = set(race.players.keys())
        if self.ready_players.issuperset(current_player_ids):
            print(f"All {len(current_player_ids)} players ready from tutorial! Starting race.")
            # Use the extracted start logic function
            # Pass interaction so it can potentially send error followups
            await self._start_race_logic(interaction)

    async def on_timeout(self):
        if self.race_started: return # Don't cleanup if race successfully started
        print(f"TutorialView timed out for channel {self.channel_id}")
        # ... (rest of timeout logic: delete message, cleanup_race, send message) ...
        pass # Assume existing logic is okay


# === Car Naming Selection View ===
class CarNameSelectionView(discord.ui.View):
    def __init__(self, player: Player, race: Race, original_interaction: discord.Interaction, channel_id: int):
        super().__init__(timeout=180.0)
        self.player = player
        self.race = race
        self.original_interaction = original_interaction
        self.channel_id = channel_id
        self.chosen_name: Optional[str] = None
        self.message: Optional[discord.Message] = None
        self.current_adjective: Optional[str] = None # Added state
        self.current_noun: Optional[str] = None      # Added state

    # === Define Selects using Decorators ===
    @discord.ui.select(
        placeholder="Choose an adjective...", 
        options=[discord.SelectOption(label=word) for word in config.CAR_ADJECTIVES[:25]], # Provide options here
        custom_id="car_name_adj_view"
    )
    async def adjective_select_callback(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.current_adjective = select.values[0]
        await self.update_message(interaction)

    @discord.ui.select(
        placeholder="Choose a noun...", 
        options=[discord.SelectOption(label=word) for word in config.CAR_NOUNS[:25]], # Provide options here
        custom_id="car_name_noun_view",
        row=1 # Move noun select to row 1
    )
    async def noun_select_callback(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.current_noun = select.values[0]
        await self.update_message(interaction)

    # === Randomize Buttons ===
    @discord.ui.button(label="Random Adj", style=discord.ButtonStyle.secondary, custom_id="car_rand_adj", row=2)
    async def random_adjective_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        if config.CAR_ADJECTIVES:
            self.current_adjective = random.choice(config.CAR_ADJECTIVES)
            await self.update_message(interaction)
        else:
            await interaction.response.send_message("Error: Adjective list empty.", ephemeral=True)

    @discord.ui.button(label="Random Noun", style=discord.ButtonStyle.secondary, custom_id="car_rand_noun", row=2)
    async def random_noun_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        if config.CAR_NOUNS:
            self.current_noun = random.choice(config.CAR_NOUNS)
            await self.update_message(interaction)
        else:
            await interaction.response.send_message("Error: Noun list empty.", ephemeral=True)

    @discord.ui.button(label="Random Both", style=discord.ButtonStyle.secondary, custom_id="car_rand_both", row=2)
    async def random_both_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        adj_chosen = False
        noun_chosen = False
        if config.CAR_ADJECTIVES:
            self.current_adjective = random.choice(config.CAR_ADJECTIVES)
            adj_chosen = True
        if config.CAR_NOUNS:
            self.current_noun = random.choice(config.CAR_NOUNS)
            noun_chosen = True
        
        if adj_chosen or noun_chosen:
            await self.update_message(interaction)
        else:
            await interaction.response.send_message("Error: Both config lists empty.", ephemeral=True)

    # Submit Button Callback (Row 3)
    @discord.ui.button(label="Submit Name", style=discord.ButtonStyle.success, custom_id="car_name_submit", row=3)
    async def submit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Use state variables now
        adjective = self.current_adjective
        noun = self.current_noun

        if adjective and noun:
            self.chosen_name = f"{adjective} {noun}"
            current_race = active_races.get(self.channel_id)
            if current_race and self.player.id in current_race.players:
                current_race.players[self.player.id].car_name = self.chosen_name
                # === Update Start Race Embed ===
                start_view = active_views.get(self.channel_id)
                if isinstance(start_view, StartRaceView):
                    try:
                        await start_view.update_start_message_embed()
                        print(f"Updated start message embed after car naming for {self.player.id}")
                    except Exception as e:
                        print(f"Error updating start message embed after car naming: {e}")
                # === End Update ===
                for item in self.children:
                    item.disabled = True
                try:
                    # Update the message one last time
                    await interaction.response.edit_message(
                        content=f"🚗 Your car has been named: **{self.chosen_name}**!",
                        view=self
                    )
                except discord.HTTPException as e:
                    print(f"Error editing car name message on submit: {e}")
                    pass 
                print(f"Player {self.player.id} named car: {self.chosen_name}")
                self.stop()
            else:
                # Respond ephemerally if race ended/player left
                await interaction.response.send_message("Error: Race ended or you left before submitting.", ephemeral=True)
                self.stop()
        else:
            await interaction.response.send_message("Please select or randomize both an adjective and a noun.", ephemeral=True)

    async def on_timeout(self):
        if self.chosen_name: # Don't edit if they successfully submitted
            return 
            
        print(f"CarNameSelectionView timed out for {self.original_interaction.user.id}")
        # Disable components and edit the message
        for item in self.children:
            item.disabled = True
        try:
            # Need to edit the original message via the stored interaction
            if self.message: # Check if message was stored
                 await self.message.edit(content="⏱️ Car naming timed out.", view=self)
            # Fallback if message wasn't stored (shouldn't happen ideally)
            # else: await self.original_interaction.edit_original_response(content="⏱️ Car naming timed out.", view=self)
        except discord.HTTPException as e:
            # Ignore errors if the original message was deleted or inaccessible
            if e.code not in [10008, 10015]: 
                print(f"Error editing car name message on timeout: {e}")

    # === Helper to Update Message ===
    async def update_message(self, interaction: discord.Interaction):
        """Updates the ephemeral message content based on current selections."""
        adj_display = self.current_adjective or "___"
        noun_display = self.current_noun or "___"
        content = f"Current Name: **{adj_display} {noun_display}**\nChoose from lists, randomize, or submit."
        try:
            await interaction.response.edit_message(content=content, view=self)
        except discord.HTTPException as e:
            # Ignore errors if interaction already responded to or message deleted
            if e.code not in [10008, 10015, 40060]: 
                print(f"Error editing car name message on update: {e}")

# --- End Car Naming Selection View ===


# --- StartRaceView ---
class StartRaceView(discord.ui.View):
    def __init__(self, channel_id: int, creator_id: int):
        super().__init__(timeout=config.SIGNUP_TIME)
        self.channel_id = channel_id
        self.creator_id = creator_id
        self.start_button_pressed = False
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        button_id = interaction.data.get("custom_id")
        is_creator = interaction.user.id == self.creator_id

        # Allow anyone to Join/Leave (callback handles race existence)
        if button_id in ["rpm_join_race", "rpm_leave_race"]:
            return True 

        # All other buttons require the race to exist
        race = active_races.get(self.channel_id)
        if not race:
            # Send ephemeral message if possible (otherwise interaction fails silently)
            try: await interaction.response.send_message("Race setup timed out or was cancelled.", ephemeral=True)
            except discord.HTTPException: pass 
            return False

        # Check creator-only buttons
        creator_only_buttons = ["rpm_start_now", "rpm_cancel_race", "rpm_legs_minus_3", "rpm_legs_plus_3"]
        if button_id in creator_only_buttons:
            if not is_creator:
                await interaction.response.send_message("Only the race organizer can use this button.", ephemeral=True)
                return False
            else:
                return True # Creator is allowed if race exists

        # Check Name Car button
        if button_id == "rpm_name_car":
            # Callback checks if player is in race
            return True # Allow anyone if race exists

        # Check Tutorial button
        if button_id == "rpm_start_with_tutorial":
            # Callback checks if creator is invoking the start action
            return True # Allow anyone if race exists

        # Fallback: Unknown button ID
        print(f"[Warning] Unknown button ID in StartRaceView interaction_check: {button_id}")
        return False # Block unknown buttons

    async def update_start_message_embed(self):
        """Updates the embed of the message associated with this view."""
        race = active_races.get(self.channel_id)
        if not race or not self.message or not self.message.embeds:
             print("[update_start_message_embed] Failed: Race or message/embed missing.")
             return
    
        embed = self.message.embeds[0] 
        
        # --- Update Roster Field (assuming it's the first field) ---
        roster_field_index = -1
        for i, field in enumerate(embed.fields):
             if field.name == "Current Roster":
                 roster_field_index = i
                 break
        
        if roster_field_index != -1:
            roster_lines = []
            for i, p in enumerate(race.players.values()):
                car_name_str = f" ({p.car_name})" if p.car_name else ""
                roster_lines.append(f"{i+1}. <@{p.id}>{car_name_str}")
            roster = "\n".join(roster_lines) or "No players yet."
            embed.set_field_at(roster_field_index, name="Current Roster", value=roster, inline=False)
        else:
            print("[update_start_message_embed] Warning: Roster field not found.")

        # --- Update Leg Count Field (assuming it's the second field) ---
        leg_count_field_index = -1
        for i, field in enumerate(embed.fields):
             if field.name == "Race Length":
                 leg_count_field_index = i
                 break
                 
        if leg_count_field_index != -1:
             # === UPDATE MIN/MAX BUTTON STATES BASED ON CURRENT COUNT ===
             minus_button = discord.utils.get(self.children, custom_id="rpm_legs_minus_3")
             plus_button = discord.utils.get(self.children, custom_id="rpm_legs_plus_3")
             if minus_button: minus_button.disabled = race.max_legs <= 3
             if plus_button: plus_button.disabled = race.max_legs >= config.MAX_POSSIBLE_LEGS # Use a config value
             # === END BUTTON UPDATE ===
             embed.set_field_at(leg_count_field_index, name="Race Length", value=f"**{race.max_legs} Legs**", inline=True)
        else:
            print("[update_start_message_embed] Warning: Leg count field not found.")

        try:
            await self.message.edit(embed=embed, view=self) # Pass self to update button states
        except discord.HTTPException as e:
             print(f"Error updating start message embed: {e}")

    # === ADD LEG ADJUSTMENT BUTTONS ===
    @discord.ui.button(label="Legs -3", style=discord.ButtonStyle.secondary, custom_id="rpm_legs_minus_3", row=0)
    async def legs_minus_3(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check verifies creator and race exists
        race = active_races[self.channel_id] 
        if race.max_legs > 3:
            race.max_legs -= 3
            await interaction.response.defer() # Defer first
            await self.update_start_message_embed() # Update embed and button states
        else:
            # Respond ephemerally if already at min
            await interaction.response.send_message("Cannot reduce race length below 3 legs.", ephemeral=True)

    @discord.ui.button(label="Legs +3", style=discord.ButtonStyle.secondary, custom_id="rpm_legs_plus_3", row=0)
    async def legs_plus_3(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check verifies creator and race exists
        race = active_races[self.channel_id] 
        # Use a configurable max, e.g., config.MAX_POSSIBLE_LEGS (needs adding to config)
        if race.max_legs < config.MAX_POSSIBLE_LEGS: 
            race.max_legs += 3
            await interaction.response.defer()
            await self.update_start_message_embed()
        else:
            await interaction.response.send_message(f"Cannot increase race length beyond {config.MAX_POSSIBLE_LEGS} legs.", ephemeral=True)
    # === END LEG ADJUSTMENT BUTTONS ===

    # ... (join_race_button, leave_race_button) ...
    
    @discord.ui.button(label="Join Race", style=discord.ButtonStyle.success, custom_id="rpm_join_race", row=1)
    async def join_race_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check verified race exists, no need to check again
        race = active_races.get(self.channel_id)
        if not race: # Double check
             await interaction.response.send_message("Race setup seems to have ended.", ephemeral=True)
             return
        if interaction.user.id in race.players:
            await interaction.response.send_message("You're already in the race setup!", ephemeral=True)
            return
    
        player = race.add_player(interaction.user.id, interaction.user.display_name)
        await interaction.response.send_message(f"✅ You've joined the race setup, {player.name}!", ephemeral=True)
        await self.update_start_message_embed() # Update roster display

    @discord.ui.button(label="Leave Race", style=discord.ButtonStyle.secondary, custom_id="rpm_leave_race", row=1)
    async def leave_race_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check verified race exists
        race = active_races.get(self.channel_id)
        if not race: # Double check
             await interaction.response.send_message("Race setup seems to have ended.", ephemeral=True)
             return
        if interaction.user.id not in race.players:
             await interaction.response.send_message("You're not in the race setup!", ephemeral=True)
             return
    
        # Prevent creator leaving solo
        if interaction.user.id == self.creator_id and len(race.players) == 1:
            await interaction.response.send_message("Organizer cannot leave as only player. Cancel instead.", ephemeral=True)
            return
    
        player_name = race.players[interaction.user.id].name
        race.remove_player(interaction.user.id)
        await interaction.response.send_message(f"👋 You've left the race setup, {player_name}.", ephemeral=True)
        await self.update_start_message_embed()

    # ... (START RACE NOW, CANCEL RACE, START WITH TUTORIAL buttons on row 2) ...
    @discord.ui.button(label="START RACE NOW", style=discord.ButtonStyle.green, custom_id="rpm_start_now", row=2)
    async def start_race_now(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check verifies creator and race exists
        race = active_races.get(self.channel_id)
        # No need for redundant checks here as interaction_check handles them
        # if not race: ...
        if len(race.players) < 1:
             await interaction.response.send_message("Need at least 1 player to start.", ephemeral=True)
             return
             
        if self.start_button_pressed: return # Debounce
        self.start_button_pressed = True
        self.stop() # Stop this view/timer

        print(f"Start button pressed by {interaction.user.name} for channel {self.channel_id}")
        
        # Acknowledge interaction before potentially slow message delete
        await interaction.response.defer() # Use defer instead of send_message
        
        # Delete the setup message
        if self.message:
            try:
                await self.message.delete()
                print(f"Deleted start message {self.message.id}")
            except Exception as e: print(f"Error deleting start message: {e}")
        # Clean up message ID reference
        if self.channel_id in race_messages and "start" in race_messages[self.channel_id]:
            del race_messages[self.channel_id]["start"]

        # === ASSIGN DEFAULT NAMES BEFORE FIRST CHECKPOINT ===
        for player in race.players.values():
            assign_default_car_name(player)
        # === END ASSIGN ===

        # Transition to the first checkpoint screen
        try:
            # This generates the first leg data AND increments index to 0
            first_leg = race.generate_next_leg()
            if first_leg:
                # Show the initial checkpoint screen
                await show_checkpoint_screen(self.channel_id)
            else:
                 # This case means the race is immediately complete (max_legs=0?) or error
                 if race.is_race_complete():
                      await show_race_end_screen(self.channel_id)
                 else:
                      raise ValueError("generate_next_leg returned None unexpectedly on manual start")
        except Exception as e:
            print(f"Error starting race: Failed to generate first leg for race in {self.channel_id}: {e}")
            traceback.print_exc()
            # Try to send followup if interaction hasn't expired
            try: await interaction.followup.send("Error starting race: Could not generate first leg.", ephemeral=True)
            except: pass
            # Clean up failed race
            # Use cleanup_race helper instead of manual cleanup
            await cleanup_race(self.channel_id, "Error starting race: Could not generate first leg.")

    @discord.ui.button(label="Cancel Race Setup", style=discord.ButtonStyle.red, custom_id="rpm_cancel_race", row=2)
    async def cancel_race(self, interaction: discord.Interaction, button: discord.ui.Button):
        # interaction_check verifies creator and race exists
        self.stop() # Stop the view/timer

        print(f"Cancel button pressed by {interaction.user.name} for channel {self.channel_id}")
        
        # Acknowledge interaction first
        await interaction.response.defer() # Use defer

        # Delete the setup message
        if self.message:
             try:
                 await self.message.delete()
                 print(f"Deleted start message {self.message.id} on cancel.")
             except Exception as e: print(f"Error deleting start message on cancel: {e}")
        
        # Clean up game state using the helper function
        await cleanup_race(self.channel_id, "Race setup cancelled by organizer.")
            
        # Send confirmation using followup
        try: await interaction.followup.send("Race setup cancelled.", ephemeral=True)
        except: pass # Interaction might have expired

    @discord.ui.button(label="Start with Tutorial", style=discord.ButtonStyle.primary, custom_id="rpm_start_with_tutorial", row=2)
    async def start_with_tutorial(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Check creator only for this action (interaction_check only verifies race exists)
        if interaction.user.id != self.creator_id:
            await interaction.response.send_message("Only the race organizer can start the tutorial mode.", ephemeral=True)
            return
            
        race = active_races.get(self.channel_id)
        # No need for redundant race check here
        # if not race: ...
        if len(race.players) < 1:
             await interaction.response.send_message("Need at least 1 player to start.", ephemeral=True)
             return

        if self.start_button_pressed: return # Debounce
        self.start_button_pressed = True # Mark as started to prevent timeout auto-start
        self.stop() # Stop this StartRaceView

        print(f"Tutorial button pressed by {interaction.user.name} for channel {self.channel_id}")
        
        # === DEFER INTERACTION ===
        await interaction.response.defer() # Acknowledge before potential slow message delete
        # === END DEFER ===

        # Delete the setup message
        if self.message:
            try: await self.message.delete()
            except Exception as e: print(f"Error deleting start message for tutorial: {e}")
        if self.channel_id in race_messages and "start" in race_messages[self.channel_id]:
            del race_messages[self.channel_id]["start"]

        # --- Create Tutorial Embed --- 
        embed = discord.Embed(title="📖 Welcome to RPM: Rally Premiere Marathon!", 
                            description="Get ready for a high-octane, push-your-luck dice race!",
                            color=discord.Color.orange())
        embed.add_field(name="🏁 The Goal", 
                        value="Drive across 9 race legs, getting as close to the target distance (20-40 miles) each leg without going over. Score points based on rank and precision. Most points wins!", 
                        inline=False)
        embed.add_field(name="🎲 Rolling & Gears", 
                        value=f"You have **{config.INITIAL_ROLLS} rolls** per leg (can decrease via repairs). Roll dice by shifting gears (1st=d4 up to 5th=d20). You MUST roll once before shifting, and roll once between shifts. Choose your gear wisely!", 
                        inline=False)
        embed.add_field(name="⏱️ Timing", 
                        value=f"Each Race Leg lasts **{config.LEG_TIME_LIMIT} seconds**. The Checkpoint phase between legs lasts **{config.CHECKPOINT_TIME} seconds**. Don't dawdle!", 
                        inline=False)
        embed.add_field(name="🔧 Damage, 🌦️ Weather, 🚓 Police", 
                        value="Overshooting damages your car! Weather changes how your dice roll! The Police loom around every corner! Use the **[Game Wiki]** button below for full details.", 
                        inline=False)
        embed.set_footer(text="Click Start Race when you're ready!") # Footer should maybe change now?

        # --- Send Tutorial Message with TutorialView --- 
        tutorial_view = TutorialView(self.channel_id, self.creator_id)
        try:
            # Send using interaction.followup since we deferred
            tut_message = await interaction.followup.send(embed=embed, view=tutorial_view, wait=True) 
            tutorial_view.message = tut_message 
            await tutorial_view._update_tutorial_message()
        except Exception as e:
             print(f"Error sending tutorial message: {e}")
             # Attempt to cleanup if send failed
             await cleanup_race(self.channel_id, "Error sending tutorial message.")

    # ... (on_timeout) ...

# ... (cleanup_race) ...

# --- Bot Events and Commands ---

# ... (on_ready) ...

@bot.tree.command(name="startrace", description="Start setup for a new RPM race")
async def startrace(interaction: discord.Interaction):
    # === DEFINE CHANNEL ID ===
    channel_id = interaction.channel_id
    # === END DEFINE ===
    # ... (check if race exists) ...
    if channel_id in active_races:
        # ... (rest of check) ...
        pass
    
    # Create new race
    race = Race() # Creates race with default max_legs from config
    active_races[channel_id] = race
    creator = race.add_player(interaction.user.id, interaction.user.display_name)
    race_messages[channel_id] = {}

    embed = discord.Embed(
        title="RPM: Rally Premiere Marathon Setup",
        description="Use the buttons below to join/leave. The organizer can start or cancel.",
        color=discord.Color.blue()
    )
    # === ADD EMBED FIELDS FOR ROSTER AND LEG COUNT ===
    embed.add_field(name="Current Roster", value=f"1. <@{creator.id}>", inline=False) 
    embed.add_field(name="Race Length", value=f"**{race.max_legs} Legs**", inline=True)
    # === END ADD EMBED FIELDS ===
    embed.set_footer(text=f"Signup ends in {config.SIGNUP_TIME}s")

    view = StartRaceView(channel_id, interaction.user.id)
    # === DISABLE LEG BUTTONS INITIALLY IF AT LIMITS ===
    minus_button = discord.utils.get(view.children, custom_id="rpm_legs_minus_3")
    plus_button = discord.utils.get(view.children, custom_id="rpm_legs_plus_3")
    if minus_button: minus_button.disabled = race.max_legs <= 3
    if plus_button: plus_button.disabled = race.max_legs >= config.MAX_POSSIBLE_LEGS
    # === END DISABLE ===

    await interaction.response.send_message(embed=embed, view=view)
    message = await interaction.original_response()
    race_messages[channel_id]["start"] = message.id
    view.message = message 

# ... (joinrace, leaverace, status) ...
# ... (Core Game Flow Functions: start_race_leg, leg_timer, show_checkpoint_screen, show_race_end_screen) ...
# ... (Run Bot) ...

async def cleanup_race(channel_id: int, message_text: Optional[str] = None):
    """Handles cleaning up all state for a race, including timers, messages, and views."""
    print(f"Cleaning up race state for channel {channel_id}. Reason: {message_text or 'Normal End'}")
    if message_text:
         # ... (send message) ...
         pass
    # === CLEANUP VIEW ===
    active_views.pop(channel_id, None)
    # === END CLEANUP VIEW ===
    # ... (rest of cleanup: timers, races, messages) ...
    if channel_id in race_timers:
        if not race_timers[channel_id].done(): race_timers[channel_id].cancel()
        try: await race_timers[channel_id]
        except asyncio.CancelledError: pass
        if channel_id in race_timers: del race_timers[channel_id]
    if channel_id in active_races: del active_races[channel_id]
    if channel_id in race_messages: del race_messages[channel_id]
    print(f"Race state cleaned up for channel {channel_id}.")

# --- Bot Events and Commands ---

@bot.event
async def on_ready():
    print(f'{bot.user} has connected to Discord!')
    # Add persistent views support if needed, otherwise views are tied to messages
    # bot.add_view(StartRaceView(-1, -1)) # Example - Requires proper handling
    # bot.add_view(GameView(None, -1))      # Need a way to map message_id back to Race
    # bot.add_view(CheckpointView(None, -1))
    print("Attempting to sync commands...")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} command(s)")
    except Exception as e:
        print(f"Error syncing commands: {e}")
        traceback.print_exc()

@bot.tree.command(name="joinrace", description="Join the current race setup (use button ideally)")
async def joinrace(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    if channel_id not in active_races or "start" not in race_messages.get(channel_id, {}):
        await interaction.response.send_message("No race setup is currently active! Use `/startrace`.", ephemeral=True)
        return
    
    race = active_races[channel_id]
    if interaction.user.id in race.players:
        await interaction.response.send_message("You're already in the race setup!", ephemeral=True)
        return

    player = race.add_player(interaction.user.id, interaction.user.display_name)
    await interaction.response.send_message(f"✅ You've joined the race setup, {player.name}!", ephemeral=True)

    # Update the start message roster manually (since no view instance is available here)
    start_msg_id = race_messages[channel_id]["start"]
    channel = bot.get_channel(channel_id)
    start_message = await fetch_message(channel, start_msg_id)
    if start_message and start_message.embeds:
        # Corrected multi-line string and indentation
        roster = "\n".join([f"{i+1}. <@{p.id}>" for i, p in enumerate(race.players.values())])
        embed = start_message.embeds[0]
        # Make sure field exists before setting
        if len(embed.fields) > 0:
             embed.set_field_at(0, name="Current Roster", value=roster or "No players yet.", inline=False)
        else:
             embed.add_field(name="Current Roster", value=roster or "No players yet.", inline=False)
        try: 
            await start_message.edit(embed=embed)
        except discord.HTTPException as e: 
            print(f"Error updating start msg from /join: {e}")


@bot.tree.command(name="leaverace", description="Leave the current race setup (use button ideally)")
async def leaverace(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    if channel_id not in active_races or "start" not in race_messages.get(channel_id, {}):
         await interaction.response.send_message("No race setup is currently active!", ephemeral=True)
         return
         
    race = active_races[channel_id]
    if interaction.user.id not in race.players:
        await interaction.response.send_message("You're not in the race setup!", ephemeral=True)
        return
        
    # Cannot easily check creator ID here without view/storing it
    # Assume button logic handles creator leaving solo

    player_name = race.players[interaction.user.id].name
    race.remove_player(interaction.user.id)
    await interaction.response.send_message(f"👋 You've left the race setup, {player_name}.", ephemeral=True)

    # Update the start message roster manually
    start_msg_id = race_messages[channel_id]["start"]
    channel = bot.get_channel(channel_id)
    start_message = await fetch_message(channel, start_msg_id)
    if start_message and start_message.embeds:
        # Corrected multi-line string and indentation
        roster = "\n".join([f"{i+1}. <@{p.id}>" for i, p in enumerate(race.players.values())]) or "No players yet."
        embed = start_message.embeds[0]
        # Make sure field exists
        if len(embed.fields) > 0:
             embed.set_field_at(0, name="Current Roster", value=roster, inline=False)
        else:
             embed.add_field(name="Current Roster", value=roster, inline=False)
        try: 
            await start_message.edit(embed=embed)
        except discord.HTTPException as e: 
            print(f"Error updating start msg from /leave: {e}")


@bot.tree.command(name="status", description="View your current race status (if in a race)")
async def status(interaction: discord.Interaction):
    # --- Start Full Implementation --- 
    race, player = await get_race_and_player(interaction)
    
    if not race:
         await interaction.response.send_message("No race active in this channel.", ephemeral=True)
         return
    if not player:
        # Optionally show general race status if user isn't playing?
        # For now, require player to be in race for personal status.
        await interaction.response.send_message("You are not in this race. Use `/startrace` or join setup.", ephemeral=True)
        return

    # Build detailed status embed for the player
    embed = discord.Embed(title=f"📊 Status for {player.name} 📊", color=discord.Color.blue())
    
    embed.add_field(name="Total Points", value=player.points, inline=True)
    embed.add_field(name="Max Rolls / Leg", value=player.max_rolls_allowed, inline=True)
    
    # --- Show current damage (Uses New Names via .value) --- 
    damage_text = "None"
    if player.damage:
         # Using d.type.value implicitly shows new names
         damage_text = "\n".join([f"• {d.type.value} ({d.severity.value})" for d in player.damage])
    embed.add_field(name="🔧 Current Damage", value=damage_text, inline=False)
    # --- End Damage Status ---
    
    # Show current leg progress if in an active leg
    if race.current_leg_index >= 0 and race.current_leg_index < len(race.legs):
         leg = race.legs[race.current_leg_index]
         leg_status = (
             f"**Leg:** {race.current_leg_index + 1} ({leg.name}) | Target: {leg.target_distance}\n"
             f"**Your Progress:** {player.total_distance} / {leg.target_distance}\n"
             f"**Rolls Left:** {player.rolls_remaining} / {player.max_rolls_allowed}\n"
             f"**Current Gear:** {player.current_gear.name} (d{player.current_gear.die_size})\n"
         )
         status = config.STATUS_EMOJIS["Active"]
         if player.is_held: status = config.STATUS_EMOJIS["Held"]
         if player.has_overshot: status = config.STATUS_EMOJIS["Overshot"]
         leg_status += f"**Status:** {status}"
         
         embed.add_field(name="Current Leg Status", value=leg_status, inline=False)
         
         # Show roll history for current leg
         if player.roll_history:
             roll_hist_text = " + ".join([f"{val}^{gear.value}" for gear, val in player.roll_history])
             embed.add_field(name="Roll History (This Leg)", value=roll_hist_text, inline=False)
         
    else:
         embed.add_field(name="Current Leg", value="Not in active leg (Checkpoint or Race End)", inline=False)
         
    await interaction.response.send_message(embed=embed, ephemeral=True)
    # --- End Full Implementation ---


# --- Core Game Flow Functions ---

async def start_race_leg(channel_id: int, leg_index: int):
    if channel_id not in active_races:
        print(f"Cannot start leg {leg_index + 1}: Race not found for channel {channel_id}")
        return

    race = active_races[channel_id]
    if leg_index < 0 or leg_index >= len(race.legs):
        print(f"Cannot start leg: Invalid index {leg_index} for race in channel {channel_id}")
        channel = bot.get_channel(channel_id)
        if channel: await channel.send("Error starting leg: Invalid state detected.")
        await cleanup_race(channel_id, "Invalid leg index for start.") # Use cleanup helper
        return

    leg = race.legs[leg_index] # Get leg object

    # Clean up previous message IDs
    if "checkpoint" in race_messages.get(channel_id, {}): del race_messages[channel_id]["checkpoint"]
    if "race" in race_messages.get(channel_id, {}):
        print(f"Warning: Overwriting existing race message ID for leg {leg_index+1} in channel {channel_id}")
        del race_messages[channel_id]["race"]

    print(f"Starting leg {leg_index + 1} ({leg.name}) in channel {channel_id}")
    # Create view - __init__ sets initial countdown state
    view = GameView(race, channel_id)
    active_views[channel_id] = view
    channel = bot.get_channel(channel_id)
    if not channel:
        print(f"Cannot start leg: Channel {channel_id} not found.")
        active_views.pop(channel_id, None)
        # No race object to clean up if channel is gone?
        return

    embed = discord.Embed(title="Loading Leg...", color=discord.Color.orange())
    message = None # Initialize message variable
    try:
         # Send message with initial "3... 2... 1..." state
         message = await channel.send(embed=embed, view=view)
         race_messages[channel_id]["race"] = message.id
         await update_race_message(channel_id, race, view) # Update embed content

         # === SCHEDULE BUTTON UPDATE ===
         async def update_button_after_delay(target_view, target_message):
             await asyncio.sleep(3)
             # Check if the view is still the active one for this channel
             # and if the message still exists
             current_view = active_views.get(channel_id)
             # Also check if countdown is still marked active (might have been cancelled by race ending early)
             if current_view == target_view and target_view.countdown_active and target_message:
                 target_view.countdown_active = False
                 target_view._update_go_button_state()
                 try:
                     await target_message.edit(view=target_view)
                     print(f"Updated button to GO! for leg {leg_index + 1}, channel {channel_id}")
                 except discord.HTTPException as e:
                     # Ignore if message was deleted or interaction failed
                     if e.code not in [10008]: # Ignore Unknown Message
                         print(f"Error updating button to GO!: {e}")
             else:
                 print(f"Button update cancelled/skipped for leg {leg_index + 1}, channel {channel_id} (view/message changed or countdown ended)")

         # Pass the specific view and message instances to the task
         if message:
             asyncio.create_task(update_button_after_delay(view, message))
         else:
              print(f"Error: Could not schedule button update, message object is None.")
         # === END SCHEDULE ===

         # === CALCULATE WINDSHIELD INDICES AT LEG START ===
         # Define the indices of fields that *can* be obscured
         potential_indices = [0, 1, 2] # Progress, Rolls Left, Current Gear
         # Index 3 is Speedometer - DO NOT OBSCURE
         # Roll History field is not obscured either.
         severity_map = {
             DamageSeverity.MINOR: 1, DamageSeverity.MODERATE: 2,
             DamageSeverity.MAJOR: 3, DamageSeverity.SEVERE: 4
         }
         print(f"[Leg Start {leg_index+1}] Calculating windshield indices for players (eligible: {potential_indices})...")
         for player in race.players.values():
             player.obscured_hud_indices.clear() # Ensure clear before calculating
             windshield_damage = player._get_damage(DamageType.WINDSHIELD)
             if windshield_damage:
                 # Map severity to number of fields to obscure (max 3 eligible fields)
                 num_obscured = severity_map.get(windshield_damage.severity, 0)
                 num_to_obscure = min(num_obscured, len(potential_indices)) # Clamp to max available
                 if num_to_obscure > 0:
                      # Sample from the eligible indices
                      player.obscured_hud_indices = random.sample(potential_indices, num_to_obscure)
                      print(f"[Leg Start] Calculated Windshield indices for {player.id}: {player.obscured_hud_indices}")
                 # else: # No obscuring needed if num_to_obscure is 0
             # else: Player has no windshield damage
         # === END WINDSHIELD CALCULATION ===

         # Start the leg timer
         if channel_id in race_timers:
             if not race_timers[channel_id].done(): race_timers[channel_id].cancel()
         race_timers[channel_id] = asyncio.create_task(leg_timer(channel_id, leg_index))
         print(f"Leg timer started for leg {leg_index + 1}, channel {channel_id}")
    except Exception as e:
         print(f"Error during start_race_leg for channel {channel_id}: {e}")
         traceback.print_exc()
         await cleanup_race(channel_id, "Error starting race leg.")


async def leg_timer(channel_id: int, expected_leg_index: int):
    """Timer for the race leg. Waits and then forces end if not already completed."""
    try:
        await asyncio.sleep(config.LEG_TIME_LIMIT)
        
        # --- Timer Expired --- 
        print(f"Leg timer expired for leg {expected_leg_index + 1}, channel {channel_id}")
        
        # Check if race and leg are still valid
        if channel_id not in active_races:
            print(f"Timer expired, but race {channel_id} no longer exists.")
            return
        race = active_races[channel_id]
        # If the race has already moved on, this timer is stale
        if race.current_leg_index != expected_leg_index:
             print(f"Timer expired for leg {expected_leg_index + 1}, but race is on {race.current_leg_index + 1}. Ignoring timer.")
             return

        print(f"Timer expired: Forcing end of leg {expected_leg_index + 1} for {channel_id}.")
        
        # Hold players who haven't finished
        if expected_leg_index < len(race.legs):
             leg = race.legs[expected_leg_index]
             held_info = []
             for player in race.players.values():
                 if not (player.is_held or player.has_overshot or player.rolls_remaining <= 0):
                     player.is_held = True
                     held_info.append(f"<@{player.id}> ({player.total_distance}/{leg.target_distance})")
             
             if held_info:
                  channel = bot.get_channel(channel_id)
                  if channel: 
                       try: await channel.send(f"⏰ Time's up! Auto-holding: {', '.join(held_info)}")
                       except Exception as e: print(f"Error sending auto-hold message: {e}")
        else:
             print(f"Warning: leg_timer expired but expected_leg_index {expected_leg_index} out of bounds.")

        # Remove the GameView from the message 
        if "race" in race_messages.get(channel_id, {}):
            msg_id = race_messages[channel_id]["race"]
            channel = bot.get_channel(channel_id)
            message = await fetch_message(channel, msg_id)
            if message: 
                try: 
                    print(f"Editing race message {msg_id} on timer expiry to remove view.")
                    await message.edit(view=None)
                except discord.HTTPException as e: 
                     print(f"Non-critical error editing race msg view on timer expiry: {e}")
                     pass # Ignore if message already deleted or other issue

        # Transition to checkpoint phase (handles timer removal from dict)
        await transition_to_checkpoint(channel_id)

    except asyncio.CancelledError:
        # Leg finished early, timer was cancelled
        print(f"Leg timer cancelled for leg {expected_leg_index + 1}, channel {channel_id}.")
        # No state change needed here, transition_to_checkpoint handles cleanup
    except Exception as e:
         print(f"Unexpected error in leg_timer for channel {channel_id}, leg {expected_leg_index + 1}: {e}")
         traceback.print_exc()
         # Attempt emergency transition
         if channel_id in active_races and active_races[channel_id].current_leg_index == expected_leg_index:
             print("Attempting emergency transition to checkpoint...")
             await transition_to_checkpoint(channel_id)
    # === CLEANUP VIEW ===
    active_views.pop(channel_id, None)
    # === END CLEANUP VIEW ===


async def show_checkpoint_screen(channel_id: int):
    """Shows the checkpoint screen (embed + view) between legs."""
    if channel_id not in active_races: return
    race = active_races[channel_id]
    
    # Clean up previous race message ID
    if "race" in race_messages.get(channel_id, {}): 
        # Optional: Edit previous race message to say "Leg Ended"?
        del race_messages[channel_id]["race"]
    # Ensure no checkpoint message ID exists yet
    if "checkpoint" in race_messages.get(channel_id, {}): 
        print(f"Warning: Overwriting existing checkpoint message ID for channel {channel_id}")
        del race_messages[channel_id]["checkpoint"]
    
    view = CheckpointView(race, channel_id) 
    active_views[channel_id] = view
    channel = bot.get_channel(channel_id)
    if not channel: 
        active_views.pop(channel_id, None)
        return
    
    embed = discord.Embed(title="Loading Checkpoint...", color=discord.Color.orange())
    message = None 
    try:
        message = await channel.send(embed=embed, view=view)
        race_messages[channel_id]["checkpoint"] = message.id
        
        # === ADD PRE-UPDATE CHECK ===
        print(f"[Show Checkpoint] PRE-UPDATE Check. View type in active_views[{channel_id}]: {type(active_views.get(channel_id))}")
        # === END PRE-UPDATE CHECK ===

        # Update the message with the actual checkpoint info
        await update_checkpoint_message(channel_id, race, view)
        print(f"Checkpoint screen displayed for channel {channel_id}, timeout: {view.timeout}s")
        
        # === ENABLE READY, WIKI, **AND REPAIR** BUTTONS AFTER LOAD ===
        if message: 
            ready_button = discord.utils.get(view.children, custom_id="rpm_ready")
            wiki_button = discord.utils.get(view.children, custom_id="rpm_wiki")
            repair_button = discord.utils.get(view.children, custom_id="rpm_repair") # Find repair button
            
            buttons_changed = False
            if ready_button:
                ready_button.disabled = False
                buttons_changed = True
            if wiki_button:
                wiki_button.disabled = False
                buttons_changed = True
            if repair_button:
                repair_button.disabled = False # Enable repair button
                buttons_changed = True
                
            if buttons_changed:
                try:
                    await message.edit(view=view)
                    print(f"Enabled Ready, Wiki, and Repair buttons for checkpoint {channel_id}.")
                except discord.HTTPException as e:
                    if e.code != 10008:
                        print(f"Error enabling buttons via edit: {e}")
            else:
                 print(f"Warning: Could not find buttons to enable in checkpoint view {channel_id}.")
        # === END ENABLE ===

    except Exception as e:
        print(f"Error during show_checkpoint_screen for channel {channel_id}: {e}")
        traceback.print_exc()
        # Cleanup view if message failed to send or update failed critically
        if message is None and channel_id in active_views: 
            active_views.pop(channel_id, None)
        await cleanup_race(channel_id, "Error showing checkpoint screen.")


async def show_race_end_screen(channel_id: int):
    """Shows the final race end screen with details and cleans up."""
    if channel_id not in active_races: return
    race = active_races[channel_id]
    channel = bot.get_channel(channel_id)
    if not channel:
        print(f"Cannot show end screen: Channel {channel_id} not found.")
        await cleanup_race(channel_id, "Channel not found for end screen.")
        return
    
    standings = race.get_standings()
    if not standings:
        await channel.send("🏁 Race ended with no participants. 🏁")
        await cleanup_race(channel_id, "No participants at end.")
        return
        
    winner = standings[0][0] # Winner is the Player object

    # === Construct Winner Description ===
    car_name_str = f", the **{winner.car_name}**," if winner.car_name else ""
    description = f"<@{winner.id}> drove **{race.total_distance_covered} Miles**, enduring **{race.severe_weather_events_occurred} weather events** and **{race.police_raids_occurred} raids by the police**."
    
    if not winner.damage_history:
        description += f"\nTheir beautiful car{car_name_str} is in perfect condition!"
    else:
        damage_names = sorted([dt.value.lower().replace(' damage', '') for dt in winner.damage_history])
        if len(damage_names) == 1: damage_str = damage_names[0]
        elif len(damage_names) == 2: damage_str = f"{damage_names[0]} and {damage_names[1]}"
        else: damage_str = ", ".join(damage_names[:-1]) + f", and {damage_names[-1]}"
        # === INCLUDE CAR NAME IN DAMAGE DESCRIPTION ===
        description += f"\nDamage was sustained to their car{car_name_str} affecting its **{damage_str}**."
        # === END INCLUDE ===
    
    description += f"\n\nFor winning the Rally Premiere Marathon, <@{winner.id}> wins **infinity dollars!**"
    # === End Winner Description ===

    embed = discord.Embed(
        title=f"🏆 {winner.name.upper()} has won the Rally Premiere Marathon! 🏆",
        description=description, 
        color=discord.Color.gold()
    )
    
    # --- Podium --- 
    podium_text = ""
    medals = ["🥇", "🥈", "🥉"]
    for i, (player, points) in enumerate(standings[:3]):
        podium_text += f"{medals[i]} <@{player.id}> ({points} pts)\n"
    embed.add_field(name="🏁 PODIUM 🏁", value=podium_text.strip() or "N/A", inline=False)

    # --- Honorable Mentions --- 
    if len(standings) > 3:
        mentions_text = ""
        for i, (player, points) in enumerate(standings[3:], 4):
            mentions_text += f"**{i}th** - <@{player.id}> ({points} pts)\n"
        if mentions_text:
             embed.add_field(name="HONORABLE MENTIONS", value=mentions_text.strip(), inline=False)
    
    # --- Race History with Truncation --- 
    MAX_HISTORY_LENGTH = 1000 # Keep under Discord's 1024 limit for field values
    history_lines = []
    for i, leg in enumerate(race.legs):
        line = f"**Leg {i+1}:** {leg.name} ({leg.target_distance} mi) - {leg.weather.value}"
        if leg.is_police_raid: line += " (Raid!)"
        # TODO: Add leg winner if stored (requires changes to Race/end_leg)
        history_lines.append(line)
        
    full_history_text = "\n".join(history_lines)
    history_text_to_display = ""

    if len(full_history_text) <= MAX_HISTORY_LENGTH:
        history_text_to_display = full_history_text
    else:
        # Truncate needed
        ellipsis = "\n...\n"
        # Calculate rough character budget per part, leaving space for ellipsis
        char_budget_per_part = (MAX_HISTORY_LENGTH - len(ellipsis)) // 2
        
        start_lines = []
        current_start_len = 0
        start_index = 0
        while start_index < len(history_lines) and current_start_len + len(history_lines[start_index]) + 1 < char_budget_per_part:
            start_lines.append(history_lines[start_index])
            current_start_len += len(history_lines[start_index]) + 1 # +1 for newline
            start_index += 1
            
        end_lines = []
        current_end_len = 0
        end_index = len(history_lines) - 1
        while end_index >= 0 and current_end_len + len(history_lines[end_index]) + 1 < char_budget_per_part:
             # Check if we've crossed over the start index
             if end_index < start_index:
                 break 
             end_lines.append(history_lines[end_index])
             current_end_len += len(history_lines[end_index]) + 1
             end_index -= 1
             
        # Combine the parts
        start_part = "\n".join(start_lines)
        end_part = "\n".join(reversed(end_lines)) # Reverse since we added backwards
        
        # Check if truncation actually happened / makes sense
        # If start_index ended up >= end_index+1, no gap exists, use full text if possible (unlikely given initial check)
        # Or if the truncated version is somehow longer (also unlikely)
        # For simplicity, we'll just construct the truncated version if len > limit
        history_text_to_display = start_part + ellipsis + end_part
        
        # Final safety check - if somehow still too long, brutally truncate
        if len(history_text_to_display) > MAX_HISTORY_LENGTH:
             history_text_to_display = history_text_to_display[:MAX_HISTORY_LENGTH - 3] + "..."

    embed.add_field(name="📜 Race History 📜", value=history_text_to_display.strip() or "No legs completed.", inline=False)
    # --- End Race History --- 

    try:
         await channel.send(embed=embed)
    except discord.HTTPException as e:
         print(f"Error sending final results embed: {e}")

    await cleanup_race(channel_id, message_text=None)


# --- Run Bot ---
try:
    print("Starting bot...")
    bot.run(TOKEN)
except discord.errors.PrivilegedIntentsRequired as e:
    print(f"Error: {e}")
    print("Please enable the required privileged intents in the Discord Developer Portal:")
    print("1. Go to https://discord.com/developers/applications/")
    print("2. Select your bot application")
    print("3. Go to the 'Bot' section")
    print("4. Enable 'PRESENCE INTENT', 'SERVER MEMBERS INTENT', and 'MESSAGE CONTENT INTENT'")
    sys.exit(1)
except Exception as e:
    print(f"Error running bot: {e}")
    traceback.print_exc()
    sys.exit(1) 