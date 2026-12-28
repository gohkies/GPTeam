from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from src.utils.logging import agent_logger
from src.world.context import WorldContext

from ..memory.base import SingleMemory
from ..tools.base import CustomTool
from ..tools.context import ToolContext
from ..tools.name import ToolName
from ..utils.formatting import print_to_console
from ..utils.models import ChatModel
from ..utils.prompt import Prompter, PromptString
from .message import get_conversation_history
from .plans import PlanStatus, SinglePlan


class NextStep(BaseModel):
    """What the agent does next on its plan"""

    thought: str = Field(description="Your reasoning about what to do next, briefly")
    outcome: Literal["use_tool", "done", "need_help"]
    tool: str = Field(description="The name of the tool to use, or empty")
    tool_input: str = Field(description="The input for the tool, or empty")
    result: str = Field(description="The outcome of the task, or empty")


class PlanExecutorResponse(BaseModel):
    status: PlanStatus
    output: str
    scratchpad: list[dict] = []


class PlanExecutor:
    """Takes one step of a plan at a time for an agent."""

    def __init__(
        self,
        agent_id: UUID,
        world_context: WorldContext,
        directives: Optional[list[str]] = None,
        relevant_memories: Optional[list[SingleMemory]] = None,
    ) -> None:
        self.agent_id = agent_id
        self.context = world_context
        self.directives = directives or []
        self.relevant_memories = relevant_memories or []

    def _log(self, title: str, content: str):
        name = self.context.get_agent_full_name(self.agent_id)
        color = self.context.get_agent_color(self.agent_id)
        one_line = " ".join(content.split())
        agent_logger.info(f"[{name}] [{color}] [{title}] {one_line}")
        print_to_console(f"[{name}] {title}: ", color, content)

    async def execute(
        self, plan: SinglePlan, tools: list[CustomTool]
    ) -> PlanExecutorResponse:
        steps = list(plan.scratchpad)

        prompt = Prompter(
            PromptString.EXECUTE_PLAN,
            {
                "your_name": self.context.get_agent_full_name(self.agent_id),
                "your_private_bio": self.context.get_agent_private_bio(self.agent_id),
                "directives": "\n".join(f"- {d}" for d in self.directives) or "None",
                "location_context": self.context.location_context_string(self.agent_id),
                "relevant_memories": "\n".join(
                    f"{memory.description} [{memory.created_at}]"
                    for memory in self.relevant_memories
                )
                or "None",
                "conversation_history": await get_conversation_history(
                    self.agent_id, self.context
                )
                or "None",
                "tools": "\n".join(f"{t.name}: {t.description}" for t in tools),
                "tool_names": ", ".join(t.name for t in tools),
                "input": plan.make_plan_prompt(),
                "progress": "\n\n".join(
                    f"Thought: {s['thought']}\nTool: {s['tool']}\nInput: {s['tool_input']}\nResult: {s['observation']}"
                    for s in steps
                )
                or "Nothing yet",
            },
        ).prompt

        step = await ChatModel().parse(prompt, NextStep)
        self._log("Thought", step.thought)

        if step.outcome == "done":
            return PlanExecutorResponse(
                status=PlanStatus.DONE, output=step.result, scratchpad=steps
            )
        if step.outcome == "need_help":
            return PlanExecutorResponse(
                status=PlanStatus.FAILED, output=step.result, scratchpad=steps
            )

        # Look only among the tools this agent was offered, so that naming
        # another agent's tool doesn't give access to it
        tool_name = step.tool.lower().strip().replace(" ", "-")
        tool = next((t for t in tools if t.name == tool_name), None)
        self._log("Action", f"{tool_name} {step.tool_input}")

        if tool is None:
            observation = f"Tool: '{tool_name}' is not found in tool list"
        else:
            observation = await tool.run(
                step.tool_input,
                ToolContext(
                    agent_id=self.agent_id,
                    context=self.context,
                    memories=self.relevant_memories,
                ),
            )
        self._log("Action Response", observation)

        entry = {
            "thought": step.thought,
            "tool": tool_name,
            "tool_input": step.tool_input,
            "observation": observation,
        }

        # If this is the second wait in a row, replace the first
        waiting = ToolName.WAIT.value
        if steps and steps[-1]["tool"] == waiting and tool_name == waiting:
            steps[-1] = entry
        else:
            steps.append(entry)

        return PlanExecutorResponse(
            status=PlanStatus.IN_PROGRESS, output=observation, scratchpad=steps
        )
