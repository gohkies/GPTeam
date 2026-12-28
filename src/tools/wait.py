from pydantic import BaseModel, Field

from src.tools.context import ToolContext
from src.utils.prompt import Prompter, PromptString

from ..utils.models import ChatModel
from ..utils.parameters import DEFAULT_FAST_MODEL


class HasHappenedLLMResponse(BaseModel):
    has_happened: bool = Field(description="Whether the event has happened or not")
    date_occured: str = Field(
        description="The date and time the event occured, in this format: %Y-%m-%d %H:%M:%S. Empty if it has not happened."
    )


async def wait(agent_input: str, tool_context: ToolContext) -> str:
    """Check whether the event the agent is waiting for has occurred."""
    memories = [f"{m.description} @ {m.created_at}" for m in tool_context.memories]

    response = await ChatModel(DEFAULT_FAST_MODEL).parse(
        Prompter(
            PromptString.HAS_HAPPENED,
            {
                "memory_descriptions": "-" + "\n-".join(memories),
                "event_description": agent_input,
            },
        ).prompt,
        HasHappenedLLMResponse,
    )

    if response.has_happened:
        return f"The event I was waiting for occured at {response.date_occured}. No need to wait anymore."
    return "The event I was waiting for has not happened yet. Waiting..."
