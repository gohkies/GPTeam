import inspect
import json
import os
from dataclasses import dataclass
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ValidationError

from src.tools.context import ToolContext
from src.tools.document import (
    ReadDocumentToolInput,
    SaveDocumentToolInput,
    SearchDocumentsToolInput,
    read_document,
    save_document,
    search_documents,
)
from src.utils.models import ModelCallLimitReached
from src.utils.parameters import DISCORD_ENABLED, config
from src.world.context import WorldContext

from .directory import consult_directory
from .human import ask_human
from .name import ToolName
from .send_message import SpeakToolInput, speak
from .trading import (
    ProposeTradeInput,
    ReviewTradeInput,
    list_proposals,
    market_data,
    portfolio,
    propose_trade,
    research_stock,
    review_trade,
)
from .wait import wait
from .web import ask_wolfram, search_web


@dataclass
class CustomTool:
    name: str
    description: str
    func: Callable
    # The fields of a JSON input. Without it, the tool takes plain text.
    args_schema: Optional[type[BaseModel]] = None
    requires_context: bool = False
    # Only for agents that list the tool in their authorized_tools
    requires_authorization: bool = False

    async def run(self, agent_input: str, tool_context: ToolContext) -> str:
        if self.args_schema:
            try:
                data = json.loads(agent_input)
                kwargs = dict(self.args_schema.model_validate(data))
            except (ValidationError, ValueError) as e:
                fields = ", ".join(self.args_schema.model_fields)
                return f"Error: the input must be a JSON object with the keys {fields}. {e}"
        else:
            kwargs = {"agent_input": agent_input}

        if self.requires_context:
            kwargs["tool_context"] = tool_context

        try:
            result = self.func(**kwargs)
            return str(await result if inspect.isawaitable(result) else result)
        except ModelCallLimitReached:
            raise
        except Exception as e:
            return f"Error: {type(e).__name__}: {e}"


def get_tools(
    context: WorldContext,
    agent_id: str | UUID,
    authorized_tools: list[ToolName] = [],
) -> list[CustomTool]:
    """The tools that the agent may use, where it is now"""
    location_id = context.get_agent_location_id(agent_id=agent_id)
    location_name = context.get_location_name(location_id=location_id)
    agents_at_location = context.get_agents_at_location(location_id=location_id)

    # names of other agents at location
    other_agent_names = (
        ", ".join(
            a["full_name"] for a in agents_at_location if str(a["id"]) != str(agent_id)
        )
        or "nobody"
    )

    tools = [
        CustomTool(
            name=ToolName.SPEAK.value,
            func=speak,
            description=f'say something in the {location_name}. The following people are also in the {location_name} and are the only people who will hear what you say: [{other_agent_names}] You can say something to everyone in the {location_name}, or address a specific person at your location. Input should be a json string with two keys: "recipient" and "message". The value of "recipient" should be a string of the recipients name or "everyone" if speaking to everyone, and the value of "message" should be a string. If you are waiting for a response, just keep using the \'wait\' tool. Example input: {{"recipient": "Jonathan", "message": "Hello Jonathan!"}}',
            args_schema=SpeakToolInput,
            requires_context=True,
        ),
        CustomTool(
            name=ToolName.WAIT.value,
            func=wait,
            description="Useful for when you are waiting for something to happen. Input a very detailed description of what exactly you are waiting for. Start your input with 'I am waiting for...' (e.g. I am waiting for any type of meeting to start in the conference room).",
            requires_context=True,
        ),
        CustomTool(
            name=ToolName.COMPANY_DIRECTORY.value,
            func=consult_directory,
            description="A directory of all the people you can speak with, detailing their names and bios. Useful for when you need help from another person. Takes an empty string as input.",
            requires_context=True,
        ),
        CustomTool(
            name=ToolName.SAVE_DOCUMENT.value,
            func=save_document,
            description="""Write a document, replacing any document with the same title. Useful for when you need to save a document for later use. Input should be a json string with two keys: "title" and "document". The value of "title" should be a string, and the value of "document" should be a string.""",
            args_schema=SaveDocumentToolInput,
            requires_context=True,
        ),
        CustomTool(
            name=ToolName.READ_DOCUMENT.value,
            func=read_document,
            description="""Read text from an existing document. Useful for when you need to read a document that you have saved. Input should be a json string with one key: "title". The value of "title" should be a string.""",
            args_schema=ReadDocumentToolInput,
            requires_context=True,
        ),
        CustomTool(
            name=ToolName.SEARCH_DOCUMENTS.value,
            func=search_documents,
            description="""Search previously saved documents. Useful for when you need to read a document who's exact name you forgot. Input should be a json string with one key: "query". The value of "query" should be a string.""",
            args_schema=SearchDocumentsToolInput,
            requires_context=True,
        ),
    ]

    if os.getenv("SERPAPI_API_KEY"):
        tools.append(
            CustomTool(
                name=ToolName.SEARCH.value,
                func=search_web,
                description="search the web for information. input should be the search query.",
            )
        )

    if os.getenv("WOLFRAM_ALPHA_APPID"):
        tools.append(
            CustomTool(
                name=ToolName.WOLFRAM_APLHA.value,
                func=ask_wolfram,
                description="A wrapper around Wolfram Alpha. Useful for when you need to answer questions about Math, Science, Technology, Culture, Society and Everyday Life. Input should be a search query.",
            )
        )

    # The world runs in a background process that can't read the keyboard, so
    # humans can only be asked on Discord
    if DISCORD_ENABLED:
        tools.append(
            CustomTool(
                name=ToolName.HUMAN.value,
                func=ask_human,
                description="You can ask a human for guidance when you think you got stuck or you are not sure what to do next. The input should be a question for the human.",
                requires_context=True,
            )
        )

    if config.trading:
        tools += [
            CustomTool(
                name=ToolName.MARKET_DATA.value,
                func=market_data,
                description="Whether the market is open, and the price, recent moves and usual swings of everything you can trade. Takes an empty string as input.",
            ),
            CustomTool(
                name=ToolName.RESEARCH_STOCK.value,
                func=research_stock,
                description="Have the research team study one stock. Analysts report, one side argues for buying and the other against, and you get a rating of buy, hold or sell, with a stop and a target for a buy. It is slow and costs money, so use market-data first and pick the most promising stock. Input should be the symbol only.",
                requires_context=True,
                requires_authorization=True,
            ),
            CustomTool(
                name=ToolName.PORTFOLIO.value,
                func=portfolio,
                description="The team's cash, positions, latest results and risk limits. Takes an empty string as input.",
            ),
            CustomTool(
                name=ToolName.LIST_PROPOSALS.value,
                func=list_proposals,
                description="The latest trade proposals, with their status and any review. Takes an empty string as input.",
            ),
            CustomTool(
                name=ToolName.PROPOSE_TRADE.value,
                func=propose_trade,
                description='Propose a trade for review. Nothing is traded until a colleague approves it. Input should be a json string with the keys "symbol", "side" ("buy" or "sell") and "reason". A buy also needs "stop" (the price to give up at) and "target" (the price to take the profit at). The number of shares is worked out for you: the most that the limits allow for a buy, and the whole position for a sale. Add "quantity" only to trade fewer. Example input: {"symbol": "ABC", "side": "buy", "stop": 95, "target": 112, "reason": "why this trade, and what would prove it wrong"}',
                args_schema=ProposeTradeInput,
                requires_context=True,
                requires_authorization=True,
            ),
            CustomTool(
                name=ToolName.REVIEW_TRADE.value,
                func=review_trade,
                description='Approve or reject a pending trade proposal. Approving carries it out at once. Input should be a json string with the keys "proposal_id", "approve" (true or false) and "note". Example input: {"proposal_id": 3, "approve": false, "note": "the reason for the decision"}',
                args_schema=ReviewTradeInput,
                requires_context=True,
                requires_authorization=True,
            ),
        ]

    authorized = {tool.value for tool in authorized_tools}
    return [
        tool
        for tool in tools
        if not tool.requires_authorization or tool.name in authorized
    ]
