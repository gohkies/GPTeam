from src.agent.message import AgentMessage
from src.event.base import MessageEventSubtype
from src.tools.context import ToolContext

from ..utils.discord import send_message


async def ask_human(agent_input: str, tool_context: ToolContext):
    """Ask the humans in the Discord channel of the agent's location"""
    context = tool_context.context
    agent_message = AgentMessage.from_agent_input(
        agent_input,
        tool_context.agent_id,
        context,
        type=MessageEventSubtype.AGENT_TO_HUMAN,
    )

    discord_message = await send_message(
        context.get_discord_token(agent_message.sender_id),
        context.get_channel_id(agent_message.location.id),
        agent_message.get_event_message(),
    )
    agent_message.discord_id = str(discord_message.id)

    event = await context.add_event(agent_message.to_event())

    return event.description
