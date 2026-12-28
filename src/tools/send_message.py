from pydantic import BaseModel, Field

from src.agent.message import AgentMessage
from src.tools.context import ToolContext

from ..utils.parameters import DISCORD_ENABLED


class SpeakToolInput(BaseModel):
    recipient: str = Field(..., description="recipient of message")
    message: str = Field(..., description="content of message")


async def speak(recipient: str, message: str, tool_context: ToolContext):
    """Emits a message event to the Events table
    And triggers discord to send a message to the appropriate channel
    """
    context = tool_context.context

    try:
        agent_message = AgentMessage.from_agent_input(
            f"{recipient}; {message}", tool_context.agent_id, context
        )
    except Exception as e:
        if "Could not find agent" in str(e):
            return "Could not find agent with that name. Try checking the directory."
        raise

    if DISCORD_ENABLED:
        from ..utils.discord import send_message

        discord_message = await send_message(
            context.get_discord_token(agent_message.sender_id),
            context.get_channel_id(agent_message.location.id),
            message,
        )
        agent_message.discord_id = str(discord_message.id)

    event = await context.add_event(agent_message.to_event())

    return event.description
