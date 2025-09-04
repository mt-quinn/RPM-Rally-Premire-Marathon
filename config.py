from typing import Dict, List, Tuple

# Game Constants
MAX_LEGS = 9
INITIAL_ROLLS = 7
LEG_TIME_LIMIT = 60  # seconds
CHECKPOINT_TIME = 30  # seconds
SIGNUP_TIME = 180  # seconds
MAX_POSSIBLE_LEGS = 90 
CAR_ADJECTIVES = [
    "Arctic", "Azure", "Blazing", "Bucking", "Chrome",
    "Crimson", "Dusty", "Electric", "Ghost", "Golden",
    "Iron", "Lucky", "Midnight", "Nomad", "Phantom",
    "Quantum", "Renegade", "Rogue", "Rusty", "Screaming",
    "Shadow", "Silent", "Solar", "Steel", "Turbo"
]

CAR_NOUNS = [
    "Bandit", "Bolt", "Bucket", "Comet", "Demon",
    "Drifter", "Falcon", "Fury", "Hammer", "Juggernaut",
    "Mirage", "Nova", "Outlaw", "Pioneer", "Runner",
    "Serpent", "Spectre", "Star", "Streak", "Titan",
    "Viper", "Voyager", "Warthog", "Whisper", "Zephyr"
]

# Gear Settings
GEARS = {
    "FIRST": 4,   # First Gear: d4
    "SECOND": 6,  # Second Gear: d6
    "THIRD": 8,   # Third Gear: d8
    "FOURTH": 10, # Fourth Gear: d10
    "FIFTH": 20   # Fifth Gear: d20
}
TC_THRESHOLD = 18 


# Weather Probabilities
WEATHER_PROBABILITIES = {
    "Clear Skies": 0.5,
    "Rain": 0.125,
    "Fog": 0.125,
    "Sweltering": 0.125,
    "Black Ice": 0.125
}

# Damage Settings
DAMAGE_THRESHOLDS = {
    "Minor": (1, 5),
    "Moderate": (6, 10),
    "Major": (11, 15),
    "Severe": (16, float('inf'))
}

# Point System
POSITION_POINTS = {
    1: 10,
    2: 8,
    3: 7,
    4: 6,
    5: 5
}
DEFAULT_POSITION_POINTS = 4

PRECISION_BONUSES = {
    "Exact": (0, 5),      # Within 0 miles
    "Close": (1, 3),      # Within 2 miles
    "Near": (3, 2)        # Within 5 miles
}

POINT_MULTIPLIERS = {
    "First Third": (0, 2, 1.0),
    "Middle Third": (3, 5, 1.5),
    "Final Third": (6, 8, 2.0)
}

# Race Leg Names
LEG_NAMES = [
    "Wooded Way",
    "City Streets",
    "Suburban Sprawl",
    "Highway Sprint",
    "Mountainside Climb",
    "Desert Flats",
    "Canyon Run",
    "Train Tracks",
    "Country Backroads"
]

# Emoji Indicators
STATUS_EMOJIS = {
    "Active": "🟡",
    "Held": "🟢",
    "Overshot": "🔴"
}

POSITION_EMOJIS = {
    1: "1️⃣",
    2: "2️⃣",
    3: "3️⃣",
    4: "4️⃣",
    5: "5️⃣",
    6: "6️⃣",
    7: "7️⃣",
    8: "8️⃣",
    9: "9️⃣"
}

# Damage Types and Effects
DAMAGE_TYPES = {
    "Engine": {
        "Minor": "Can't use Fifth Gear (max Fourth Gear/d10)",
        "Moderate": "Can't use above Third Gear (max d8)",
        "Major": "Can't use above Second Gear (max d6)",
        "Severe": "Stuck in First Gear (only d4)"
    },
    "Fuel": {
        "Minor": "Last roll must be in Fifth Gear",
        "Moderate": "Last two rolls must be in Fifth Gear",
        "Major": "Last three rolls must be in Fifth Gear",
        "Severe": "Last four rolls must be in Fifth Gear"
    },
    "Transmission": {
        "Minor": "Can only shift gears 3 times maximum",
        "Moderate": "Can only shift gears 2 times maximum",
        "Major": "Can only shift gears 1 time maximum",
        "Severe": "Cannot shift gears at all (stuck in First Gear)"
    },
    "Tire": {
        "Minor": "First roll must be in First Gear",
        "Moderate": "First two rolls must be in First Gear",
        "Major": "First three rolls must be in First Gear",
        "Severe": "First four rolls must be in First Gear"
    },
    "Navigation": {
        "Minor": "First gear shift is randomized",
        "Moderate": "First two gear shifts are randomized",
        "Major": "First three gear shifts are randomized",
        "Severe": "All gear shifts are randomized"
    }
} 