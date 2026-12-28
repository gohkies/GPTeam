# Environment
import os
import sys

from dotenv import load_dotenv

from .config import load_config
from .model_name import ChatModelName

load_dotenv()

config = load_config()

if "--simulated" in sys.argv and config.trading:
    config.trading.prices = "simulated"


TIME_SPEED_MULTIPLIER = 1000
# Memory
RECENCY_WEIGHT = 1
SIMILARITY_WEIGHT = 1
IMPORTANCE_WEIGHT = 1
REFLECTION_MEMORY_COUNT = 50
REFLECTION_IMPORTANCE_THRESHOLD = 500
PLAN_LENGTH = "24 hours"
DEFAULT_LOCATION_ID = config.default_location_id
DEFAULT_WORLD_ID = config.world_id
ANNOUNCER_DISCORD_TOKEN = os.getenv("ANNOUNCER_DISCORD_TOKEN")

# Models. Claude is used with --claude, or when only an Anthropic key is set.
USE_CLAUDE = "--claude" in sys.argv or bool(
    os.getenv("ANTHROPIC_API_KEY") and not os.getenv("OPENAI_API_KEY")
)
DEFAULT_FAST_MODEL = os.getenv("FAST_MODEL") or (
    ChatModelName.CLAUDE_FAST.value if USE_CLAUDE else ChatModelName.GPT_FAST.value
)
DEFAULT_SMART_MODEL = (
    DEFAULT_FAST_MODEL
    if "--turbo" in sys.argv
    else os.getenv("SMART_MODEL")
    or (
        ChatModelName.CLAUDE_SMART.value
        if USE_CLAUDE
        else ChatModelName.GPT_SMART.value
    )
)

# The world runs until it is stopped, and every model call costs money, so each
# run ends after this many calls. 0 means no limit.
MAX_MODEL_CALLS = int(os.getenv("MAX_MODEL_CALLS") or 500)

# Tools
DISCORD_ENABLED = bool(ANNOUNCER_DISCORD_TOKEN)
