# RPM: Rally Premiere Marathon

A Discord bot implementation of the Rally Premiere Marathon racing game.

## Overview

RPM is a real-time push-your-luck dice-rolling racing game played in Discord where players compete in an illegal cross-country road race. Players must maximize their limited dice rolls by shifting gears while dealing with vehicle damage, weather conditions, and police presence.

## Setup

1. Clone this repository
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Create a `.env` file with your Discord bot token:
   ```
   DISCORD_TOKEN=your_bot_token_here
   ```
4. Run the bot:
   ```bash
   python bot.py
   ```

## Game Commands

- `/startrace` - Start a new race
- `/joinrace` - Join the current race
- `/leaverace` - Leave the current race
- `/roll` - Roll your next die (button during active legs)
- `/gearup` - Shift to next gear up (button during active legs)
- `/geardown` - Shift to next gear down (button during active legs)
- `/hold` - Lock in your current total (button during active legs)
- `/status` - View current race status
- `/repair` - Repair your car damage (button during Checkpoints)

## Game Rules

See the [Documentation/RPM_ Rally Premiere Marathon.md](Documentation/RPM_%20Rally%20Premiere%20Marathon.md) file for complete game rules and mechanics. 