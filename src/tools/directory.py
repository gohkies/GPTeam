from ..tools.context import ToolContext


def consult_directory(
    tool_context: ToolContext,
    agent_input: str = None,
):
    """Shows a list of all the other agents"""
    agents = tool_context.context.agents

    directory = ""

    for agent in agents:
        if str(agent["id"]) == str(tool_context.agent_id):
            continue

        directory += (
            f"{agent['full_name']}\n"
            f"---------------------\n"
            f"Bio: {agent['public_bio']}\n"
            f"---------------------\n\n"
        )

    return directory
