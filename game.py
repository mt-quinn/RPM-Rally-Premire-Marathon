import random
import enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Set, Union
import config
import math # Added for ceiling rounding in scoring

class Gear(enum.Enum):
    FIRST = 1
    SECOND = 2
    THIRD = 3
    FOURTH = 4
    FIFTH = 5
    
    @property
    def die_size(self):
        # Ensure the gear name exists in the config
        return config.GEARS.get(self.name, 0)

class Weather(enum.Enum):
    CLEAR_SKIES = "Clear Skies"
    RAIN = "Rain"
    FOG = "Fog"
    SWELTERING = "Sweltering"
    BLACK_ICE = "Black Ice"
    
    @property
    def effect(self):
        effects = {
            Weather.CLEAR_SKIES: "Normal racing conditions",
            Weather.RAIN: "Roll twice, take higher result",
            Weather.FOG: "Roll twice, take lower result",
            Weather.SWELTERING: "Must shift gears after every roll",
            Weather.BLACK_ICE: "Rolls > 15 cause automatic overshoot"
        }
        # Use self directly as key
        return effects.get(self, "Unknown weather effect")

class DamageType(enum.Enum):
    ENGINE = "Engine Damage"
    FUEL = "Fuel System Damage"
    NAVIGATION = "Navigation System Damage"
    WINDSHIELD = "Windshield Damage"
    MUFFLER = "Muffler Damage"
    TRACTION_CONTROL = "Traction Control Damage"

    @property
    def description(self):
        descriptions = {
            DamageType.ENGINE: "Limits max gear.",
            DamageType.FUEL: "Forces 5th gear for last rolls.",
            DamageType.NAVIGATION: "Randomizes gear shifts.",
            DamageType.WINDSHIELD: "Obscures HUD fields.",
            DamageType.MUFFLER: "Increases Heat penalty on overshoot.",
            DamageType.TRACTION_CONTROL: "Any roll result over X becomes 20."
        }
        return descriptions.get(self, "Unknown damage effect.")

class DamageSeverity(enum.Enum):
    MINOR = "Minor"
    MODERATE = "Moderate"
    MAJOR = "Major"
    SEVERE = "Severe"
    
    # Helper to get severity level for comparison/stacking
    @property
    def level(self):
        return list(DamageSeverity).index(self)

@dataclass
class Damage:
    type: DamageType
    severity: DamageSeverity

@dataclass
class Player:
    id: int
    name: str
    car_name: Optional[str] = None
    current_gear: Gear = Gear.FIRST
    total_distance: int = 0
    # Store Gear, List of rolls performed, Final result
    roll_history: List[Tuple[Gear, List[int], int]] = field(default_factory=list)
    is_held: bool = False
    has_overshot: bool = False
    points: int = 0
    rolls_remaining: int = config.INITIAL_ROLLS
    max_rolls_allowed: int = config.INITIAL_ROLLS
    damage: List[Damage] = field(default_factory=list)
    shifts_this_leg: int = 0
    last_action: Optional[str] = None
    obscured_hud_indices: List[int] = field(default_factory=list)
    damage_history: Set[DamageType] = field(default_factory=set)

    def _get_damage(self, damage_type: DamageType) -> Optional[Damage]:
        """Helper to find damage of a specific type."""
        for d in self.damage:
            if d.type == damage_type:
                return d
        return None

    def _max_gear_allowed(self) -> Gear:
        """Calculates the maximum gear allowed based on Engine Damage."""
        engine_damage = self._get_damage(DamageType.ENGINE)
        if engine_damage:
            if engine_damage.severity == DamageSeverity.SEVERE:
                return Gear.FIRST
            elif engine_damage.severity == DamageSeverity.MAJOR:
                return Gear.SECOND
            elif engine_damage.severity == DamageSeverity.MODERATE:
                return Gear.THIRD
            elif engine_damage.severity == DamageSeverity.MINOR:
                return Gear.FOURTH
        return Gear.FIFTH

    def can_shift_up(self) -> bool:
        # Basic checks
        if self.current_gear == Gear.FIFTH or self.is_held or self.has_overshot:
            return False
        # Must roll at least once before any shift
        if not self.roll_history:
            return False
        # Check Engine damage limit
        max_gear = self._max_gear_allowed()
        if self.current_gear.value >= max_gear.value:
            return False
        # Navigation damage doesn't prevent shifting, just randomizes it later
        return True

    def can_shift_down(self) -> bool:
        # Basic checks
        if self.current_gear == Gear.FIRST or self.is_held or self.has_overshot:
            return False
        # Must roll at least once before any shift
        if not self.roll_history:
            return False
        # Engine damage doesn't prevent downshifts unless already at max gear allowed by damage
        # Navigation damage doesn't prevent shifting
        return True

    def _get_available_gears(self) -> List[Gear]:
        """Returns a list of gears the player can currently select manually."""
        available = []
        max_gear_val = self._max_gear_allowed().value
        for gear in Gear:
            if gear.value <= max_gear_val:
                available.append(gear)
        return available

    def _perform_shift(self, target_gear: Gear):
        """Internal helper to actually change gear and count the shift."""
        if self.current_gear != target_gear:
            self.current_gear = target_gear
            self.shifts_this_leg += 1

    def shift_up(self) -> bool:
        if not self.can_shift_up():
            return False

        nav_damage = self._get_damage(DamageType.NAVIGATION)
        randomize_shift = False
        if nav_damage:
            if nav_damage.severity == DamageSeverity.SEVERE:
                randomize_shift = True
            elif nav_damage.severity == DamageSeverity.MAJOR and self.shifts_this_leg < 3:
                randomize_shift = True
            elif nav_damage.severity == DamageSeverity.MODERATE and self.shifts_this_leg < 2:
                randomize_shift = True
            elif nav_damage.severity == DamageSeverity.MINOR and self.shifts_this_leg < 1:
                randomize_shift = True

        if randomize_shift:
            # Fuel damage override check
            if self._get_damage(DamageType.FUEL):
                randomize_shift = False
            else:
                available_up = [g for g in self._get_available_gears() if g.value > self.current_gear.value]
                if not available_up: return False
                target_gear = random.choice(available_up)
                self._perform_shift(target_gear)
                return True
        
        # If not randomized (or overridden by Fuel)
        target_gear = Gear(self.current_gear.value + 1)
        if target_gear.value <= self._max_gear_allowed().value:
             self._perform_shift(target_gear)
             return True
        return False

    def shift_down(self) -> bool:
        if not self.can_shift_down():
            return False

        nav_damage = self._get_damage(DamageType.NAVIGATION)
        randomize_shift = False
        if nav_damage:
            if nav_damage.severity == DamageSeverity.SEVERE:
                randomize_shift = True
            elif nav_damage.severity == DamageSeverity.MAJOR and self.shifts_this_leg < 3:
                randomize_shift = True
            elif nav_damage.severity == DamageSeverity.MODERATE and self.shifts_this_leg < 2:
                randomize_shift = True
            elif nav_damage.severity == DamageSeverity.MINOR and self.shifts_this_leg < 1:
                randomize_shift = True

        if randomize_shift:
            # Fuel damage override check
            if self._get_damage(DamageType.FUEL):
                randomize_shift = False
            else:
                available_down = [g for g in self._get_available_gears() if g.value < self.current_gear.value]
                if not available_down: return False
                target_gear = random.choice(available_down)
                self._perform_shift(target_gear)
                return True
        
        # If not randomized
        target_gear = Gear(self.current_gear.value - 1)
        self._perform_shift(target_gear)
        return True # Can always shift down if not at Gear.FIRST

    def _get_forced_gear(self) -> Optional[Gear]:
        """Checks Fuel damage to see if gear is forced for this roll."""
        # Check Fuel Damage (Forced High Gear)
        fuel_damage = self._get_damage(DamageType.FUEL)
        if fuel_damage:
            rolls_left = self.max_rolls_allowed - len(self.roll_history)
            forced_rolls = 0
            if fuel_damage.severity == DamageSeverity.SEVERE: forced_rolls = 4
            elif fuel_damage.severity == DamageSeverity.MAJOR: forced_rolls = 3
            elif fuel_damage.severity == DamageSeverity.MODERATE: forced_rolls = 2
            elif fuel_damage.severity == DamageSeverity.MINOR: forced_rolls = 1
            if rolls_left <= forced_rolls:
                return Gear.FIFTH
        
        return None

    def roll(self, weather: Weather, is_police_raid: bool) -> Tuple[int, bool, bool]:
        """
        Performs a roll considering current gear, damage, weather, and police raids.
        Updates roll_history with the gear used, the raw rolls, and the final value.
        Returns: (final_value, was_overshot, requires_shift_after)
        """
        if self.rolls_remaining <= 0 or self.is_held or self.has_overshot:
            return 0, self.has_overshot, False

        # --- Determine Gear for this Roll ---
        original_gear = self.current_gear
        forced_gear = self._get_forced_gear()
        
        gear_to_roll = forced_gear if forced_gear else self.current_gear
        
        # Apply Engine Damage Limit if gear wasn't forced by Fuel damage
        if not forced_gear or forced_gear != Gear.FIFTH:
             max_gear = self._max_gear_allowed()
             if gear_to_roll.value > max_gear.value:
                 gear_to_roll = max_gear # Cap gear by engine damage if possible

        # Update current gear if forced (Fuel overrides Nav randomization)
        if forced_gear and forced_gear != self.current_gear:
            self.current_gear = forced_gear

        # --- Roll the Dice ---
        die_size = gear_to_roll.die_size
        if die_size <= 0: return 0, self.has_overshot, False # Safety check

        roll1 = random.randint(1, die_size)
        rolls_performed = [roll1] # Start with the first roll
        value_after_weather = roll1 # Start with the raw roll

        # Weather Effects
        if weather == Weather.RAIN:
            roll2 = random.randint(1, die_size)
            rolls_performed.append(roll2)
            value_after_weather = max(roll1, roll2)
        elif weather == Weather.FOG:
            roll2 = random.randint(1, die_size)
            rolls_performed.append(roll2)
            value_after_weather = min(roll1, roll2)
        # Black Ice overshoot check comes later
        
        # Traction Control Damage
        traction_damage = self._get_damage(DamageType.TRACTION_CONTROL)
        if traction_damage:
            threshold = 0
            if traction_damage.severity == DamageSeverity.MINOR: threshold = 18
            elif traction_damage.severity == DamageSeverity.MODERATE: threshold = 15
            elif traction_damage.severity == DamageSeverity.MAJOR: threshold = 12
            elif traction_damage.severity == DamageSeverity.SEVERE: threshold = 9
            
            if threshold > 0 and value_after_weather > threshold:
                print(f"[Traction Control] Player {self.id} roll {value_after_weather} capped to 20 due to {traction_damage.severity.value} damage (threshold {threshold}).")
                value_after_weather = 20 # Cap the result

        # Police Raid Effect
        final_value = value_after_weather # Store pre-raid value for overshoot check if needed
        if is_police_raid:
            final_value *= 2

        # --- Update State ---
        self.roll_history.append((gear_to_roll, rolls_performed, final_value))
        self.total_distance += final_value
        self.rolls_remaining -= 1

        # --- Check Overshoot ---
        # Initial overshoot check from roll value + Black Ice
        immediate_overshoot = False
        if weather == Weather.BLACK_ICE and gear_to_roll == Gear.FIFTH and roll1 > 15:
            # Design Doc: "Any roll result over 15 causes automatic overshoot"
            # Interpretation: Check the *original* d20 result before doubling/weather mods
            immediate_overshoot = True
            
        # Check total distance overshoot happens after applying damage
        # Overshoot flag will be set in apply_damage if total distance exceeds target

        # --- Determine Post-Roll Requirements ---
        # Sweltering Weather: Forces shift unless Fuel damage overrides
        requires_shift_after = False
        if weather == Weather.SWELTERING and not forced_gear:
             requires_shift_after = True

        # Return the final value applied to distance, overshoot status, shift requirement
        return final_value, immediate_overshoot, requires_shift_after

    def apply_damage(self, overshoot_amount: int, race: 'Race') -> Optional[Damage]:
        """Applies damage based on overshoot amount and updates race heat considering Muffler damage."""
        self.has_overshot = True
        
        # --- Calculate Heat Penalty (Including Muffler Damage) --- 
        base_heat_penalty = 1
        muffler_bonus_heat = 0
        muffler_damage = self._get_damage(DamageType.MUFFLER)
        if muffler_damage:
            # Increase heat penalty by +1 per severity level (Minor=1, Mod=2, Maj=3, Sev=4)
            muffler_bonus_heat = muffler_damage.severity.level + 1 
        total_heat_penalty = base_heat_penalty + muffler_bonus_heat
        race.increment_heat(total_heat_penalty) # Pass total penalty to race
        # --- End Heat Calculation --- 

        # Determine damage severity
        severity = DamageSeverity.MINOR
        severity_level = 0
        if overshoot_amount >= 16:
            severity = DamageSeverity.SEVERE
            severity_level = 3
        elif overshoot_amount >= 11:
            severity = DamageSeverity.MAJOR
            severity_level = 2
        elif overshoot_amount >= 6:
            severity = DamageSeverity.MODERATE
            severity_level = 1
        
        # Determine damage type
        damage_type = random.choice(list(DamageType))
        
        # === ADD TO DAMAGE HISTORY ===
        self.damage_history.add(damage_type)
        # === END ADD ===

        # Check if player already has this damage type
        existing_damage_index = -1
        for i, d in enumerate(self.damage):
            if d.type == damage_type:
                existing_damage_index = i
                break
        
        if existing_damage_index != -1:
            # Upgrade severity - Max out at Severe
            current_severity_level = self.damage[existing_damage_index].severity.level
            new_severity_level = min(current_severity_level + severity_level + 1, DamageSeverity.SEVERE.level) # +1 because levels are 0-indexed
            new_severity = list(DamageSeverity)[new_severity_level]
            
            # Only update if severity increases
            if new_severity_level > current_severity_level:
                 self.damage[existing_damage_index] = Damage(damage_type, new_severity)
                 return self.damage[existing_damage_index]
            else:
                 return self.damage[existing_damage_index] # Return existing if no upgrade
        else:
            # Add new damage
            new_damage = Damage(damage_type, severity)
            self.damage.append(new_damage)
            return new_damage
            
    def repair(self):
        """Repairs all damage at the cost of one max roll."""
        if self.damage and self.max_rolls_allowed > 1:
            self.damage = []
            self.max_rolls_allowed -= 1
            # Also reset current rolls_remaining to the new max if necessary
            self.rolls_remaining = min(self.rolls_remaining, self.max_rolls_allowed)
            return True
        return False

    def reset_for_new_leg(self):
        self.current_gear = Gear.FIRST
        self.total_distance = 0
        self.roll_history.clear() # Use clear() on the list
        self.is_held = False
        self.has_overshot = False
        self.shifts_this_leg = 0
        self.rolls_remaining = self.max_rolls_allowed
        self.last_action = None
        self.obscured_hud_indices.clear()

@dataclass
class RaceLeg:
    name: str
    target_distance: int
    weather: Weather
    is_police_raid: bool = False
    heat_at_start: int = 0 # Store heat at the start for raid check/display
    underdog: Optional[Player] = None
    leader: Optional[Player] = None
    
    def determine_underdog_and_leader(self, players: Dict[int, Player]) -> Tuple[Optional[Player], Optional[Player]]:
        if not players:
            return None, None
        if len(players) == 1:
            player = next(iter(players.values()))
            return player, player
        
        # Find the player with the least points (underdog)
        # Handle ties by choosing one arbitrarily (e.g., first one found)
        underdog = min(players.values(), key=lambda p: p.points)
        
        # Find the player with the most points (leader)
        leader = max(players.values(), key=lambda p: p.points)
        
        return underdog, leader

@dataclass
class Race:
    players: Dict[int, Player] = field(default_factory=dict)
    legs: List[RaceLeg] = field(default_factory=list)
    current_leg_index: int = -1
    race_heat: int = 0 # Current heat level for the race
    total_distance_covered: int = 0 # Sum of target distances of completed legs
    police_raids_occurred: int = 0
    severe_weather_events_occurred: int = 0
    leg_score_breakdown: Dict[int, Dict[str, Union[int, float]]] = field(default_factory=dict)
    max_legs: int = config.MAX_LEGS # Initialize with default, allow modification
    
    def add_player(self, player_id: int, player_name: str) -> Player:
        player = Player(id=player_id, name=player_name)
        self.players[player_id] = player
        return player
    
    def remove_player(self, player_id: int):
        if player_id in self.players:
            del self.players[player_id]
            
    def increment_heat(self, amount: int = 1):
        """Increments race heat by the specified amount."""
        self.race_heat += amount
        print(f"[Game] Race Heat increased by {amount} to {self.race_heat}") # Added logging
    
    def generate_next_leg(self) -> Optional[RaceLeg]:
        """Generates and prepares the next leg, returns None if race is over."""
        if self.is_race_complete():
             return None # Race already finished

        leg_number = self.current_leg_index + 2 # 1-based leg number

        if leg_number > self.max_legs:
            return None # Should not happen if is_race_complete is checked, but safety

        # Generate a new leg if it doesn't exist (should always be true here)
        name = self._get_next_leg_name()
        target_distance = random.randint(20, 40)
        
        # Determine weather
        weather = Weather.CLEAR_SKIES # Default
        if leg_number > 1: # First leg is always Clear Skies
            weather = self._determine_weather()
        
        # Check for police raid
        # "At the start of each leg, roll a d20. If roll <= current heat"
        raid_roll = random.randint(1, 20)
        is_police_raid = raid_roll <= self.race_heat
        heat_at_start = self.race_heat # Record heat before potential reset
        
        # Create the leg
        leg = RaceLeg(name=name, target_distance=target_distance, weather=weather, 
                      is_police_raid=is_police_raid, heat_at_start=heat_at_start)
        
        # Add to legs list *before* incrementing index
        self.legs.append(leg)
        
        # Move to the next leg index
        self.current_leg_index += 1
        
        # Determine underdog and leader for the *new* leg
        current_leg = self.legs[self.current_leg_index]
        current_leg.underdog, current_leg.leader = current_leg.determine_underdog_and_leader(self.players)
        
        # Reset players for the new leg
        for player in self.players.values():
            player.reset_for_new_leg()
        
        # Update race stats *after* creating the leg
        if current_leg.is_police_raid:
            self.police_raids_occurred += 1
            self.race_heat = max(0, self.race_heat - 10) # Reduce heat after raid leg *starts*
        
        if current_leg.weather != Weather.CLEAR_SKIES:
            self.severe_weather_events_occurred += 1
        
        return current_leg
    
    def _get_next_leg_name(self) -> str:
        # === NEW GENERATION LOGIC ===
        first_words = []
        second_words = []
        for name in config.LEG_NAMES:
            parts = name.split(" ", 1) # Split only on the first space
            if len(parts) == 2:
                first_words.append(parts[0])
                second_words.append(parts[1])
            else:
                # Handle names with only one word or unexpected format
                first_words.append(name) 
                # Optionally add a default second word or handle differently
                # For now, let's prevent errors by ensuring second_words isn't empty later
                if not second_words: second_words.append("Dash") # Add a fallback

        # Ensure lists are not empty to avoid random.choice error
        if not first_words: first_words = ["Generic"] 
        if not second_words: second_words = ["Route"] 
        
        # Randomly combine
        chosen_first = random.choice(first_words)
        chosen_second = random.choice(second_words)
        
        return f"{chosen_first} {chosen_second}"
        # === END NEW LOGIC ===
    
    def _determine_weather(self) -> Weather:
        """Determines weather for the next leg based on probabilities."""
        roll = random.random()
        cumulative = 0
        
        # Ensure iteration order is consistent if needed, though dicts are ordered Python 3.7+
        for weather_name, probability in config.WEATHER_PROBABILITIES.items():
            cumulative += probability
            if roll <= cumulative:
                try:
                    # Convert the string name from config back to Weather enum member
                    return Weather(weather_name) 
                except ValueError:
                    print(f"Warning: Invalid weather name '{weather_name}' in config probabilities.")
                    return Weather.CLEAR_SKIES # Fallback
        
        return Weather.CLEAR_SKIES # Fallback if probabilities don't sum to 1 or other issue
    
    def end_leg(self) -> Dict[int, Dict[str, Union[int, float]]]:
        """Calculates points for the *just completed* leg, updates player totals, and stores breakdown."""
        if self.current_leg_index < 0 or self.current_leg_index >= len(self.legs):
            print("Warning: end_leg called with invalid current_leg_index.")
            return {}
        
        leg = self.legs[self.current_leg_index]
        self.leg_score_breakdown.clear() # Clear previous leg's breakdown
        
        valid_players = [p for p in self.players.values() if not p.has_overshot]
        if not valid_players:
            self.total_distance_covered += leg.target_distance
            return {} # No points awarded

        valid_players.sort(key=lambda p: (abs(p.total_distance - leg.target_distance), -p.total_distance))
        
        point_multiplier = self.get_point_multiplier()
        
        for i, player in enumerate(valid_players):
            rank = i + 1
            base_pos_points = 0
            precision_bonus = 0
            underdog_bonus = 0
            
            # 1. Base points for position
            base_pos_points = config.POSITION_POINTS.get(rank, config.DEFAULT_POSITION_POINTS)
            
            # 2. Precision bonus
            distance_diff = abs(player.total_distance - leg.target_distance)
            if distance_diff == 0: precision_bonus = 5
            elif distance_diff <= 2: precision_bonus = 3
            elif distance_diff <= 5: precision_bonus = 2

            # 3. Underdog bonus
            if leg.underdog and leg.leader and player.id == leg.underdog.id and leg.leader.id in self.players:
                leader_player = self.players[leg.leader.id]
                leader_rank = -1
                try:
                     leader_rank = valid_players.index(leader_player)
                except ValueError: # Leader overshot
                     leader_rank = float("inf") 
                # Underdog wins if leader overshot OR underdog placed higher (lower index/rank)
                if leader_player.has_overshot or i < leader_rank:
                     underdog_bonus = 8
            
            # Calculate subtotal and final points
            subtotal = base_pos_points + precision_bonus + underdog_bonus
            final_points = math.ceil(subtotal * point_multiplier)
            
            # Store breakdown
            self.leg_score_breakdown[player.id] = {
                "rank": rank,
                "base_pos": base_pos_points,
                "precision": precision_bonus,
                "underdog": underdog_bonus,
                "subtotal": subtotal,
                "multiplier": point_multiplier,
                "final": final_points
            }
            
            # Update player's total points
            player.points += final_points

        self.total_distance_covered += leg.target_distance
        return self.leg_score_breakdown
    
    def get_point_multiplier(self) -> float:
        # Leg index is 0-based
        leg_number = self.current_leg_index + 1
        # === USE SELF.MAX_LEGS FOR THIRDS ===
        first_third_end = math.ceil(self.max_legs / 3)
        second_third_end = math.ceil(self.max_legs * 2 / 3)
        
        if leg_number <= first_third_end:
            return 1.0
        elif leg_number <= second_third_end:
            return 1.5
        else:
            return 2.0
        # === END USE ===
    
    def is_race_complete(self) -> bool:
        # Race is complete AFTER the final leg (index max_legs - 1) has finished 
        # and we are trying to generate the *next* one.
        # So, check if the current index is already at or beyond the max number of legs.
        # === USE SELF.MAX_LEGS ===
        return self.current_leg_index >= self.max_legs
        # === END USE ===
    
    def get_standings(self) -> List[Tuple[Player, int]]:
        """Returns a list of (Player, points) sorted by points descending."""
        # Create tuples of (player, points) for sorting
        player_points = [(p, p.points) for p in self.players.values()]
        # Sort by points descending
        player_points.sort(key=lambda item: item[1], reverse=True)
        return player_points 