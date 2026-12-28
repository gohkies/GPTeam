import logging
from pathlib import Path

AGENT_LOG_FILE = Path("src/web/logs/agent.txt")


def init_logging():
    """Start the agent log afresh"""
    AGENT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    AGENT_LOG_FILE.write_text("", encoding="utf-8")


def get_agent_logger():
    # Create a logger
    logger = logging.getLogger("agent")
    logger.setLevel(logging.INFO)

    # Prevent log messages from being passed to the root logger or any other ancestor logger
    logger.propagate = False

    # Remove all handlers associated with the logger object.
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)

    AGENT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    handler = logging.FileHandler(AGENT_LOG_FILE, encoding="utf-8")
    handler.setLevel(logging.INFO)

    # Add the handlers to the logger
    logger.addHandler(handler)

    return logger


agent_logger = get_agent_logger()
