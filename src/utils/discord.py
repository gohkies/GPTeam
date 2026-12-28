import asyncio
import sys

import hikari
from aiohttp import ServerDisconnectedError

from src.event.base import Event, EventType, MessageEventSubtype
from src.utils.database.base import Tables
from src.utils.database.client import get_database
from src.utils.parameters import ANNOUNCER_DISCORD_TOKEN

_rest = None


async def send_message(token, channel_id, message, retries=3, delay=5):
    global _rest
    if _rest is None:
        _rest = hikari.RESTApp()
        await _rest.start()

    for attempt in range(retries):
        try:
            async with _rest.acquire(token, "BOT") as client:
                return await client.create_message(channel_id, message)
        except (asyncio.TimeoutError, ServerDisconnectedError):
            if attempt == retries - 1:
                raise
            await asyncio.sleep(delay)


async def announce_bot_move(bot_name: str, left_channel_id: str, enter_channel_id):
    await send_message(
        ANNOUNCER_DISCORD_TOKEN, left_channel_id, f"{bot_name} left the room."
    )
    await send_message(
        ANNOUNCER_DISCORD_TOKEN, enter_channel_id, f"{bot_name} entered the room."
    )


async def record_human_message(
    channel_id: str,
    message_id: str,
    author: str,
    author_id: str,
    content: str,
    timestamp,
    reply_to_id: str = None,
    reply_to_content: str = None,
) -> bool:
    """Save what a human wrote in a location's channel, for the agents there"""
    database = await get_database()
    locations = await database.get_by_field(
        Tables.Locations, "channel_id", str(channel_id)
    )
    if len(locations) == 0:
        return False
    location_id = locations[0]["id"]

    # Only the witnesses of an event learn about it
    agents = await database.get_by_field(Tables.Agents, "location_id", str(location_id))
    witness_ids = [agent["id"] for agent in agents]

    subtype = MessageEventSubtype.HUMAN_IN_CHANNEL
    description = f"{author} (human) said: {content}"
    metadata = {"discord_id": str(message_id), "human_id": str(author_id)}

    if reply_to_id is not None:
        asked = await database.get_messages_by_discord_id(str(reply_to_id))
        if len(asked) > 0:
            subtype = MessageEventSubtype.HUMAN_AGENT_REPLY
            description = f'{author} (human) replied to "{reply_to_content}": {content}'
            metadata["referenced_event_id"] = str(asked[0]["id"])
            metadata["referenced_agent_id"] = str(asked[0]["agent_id"])

    event = Event(
        type=EventType.MESSAGE,
        subtype=subtype,
        description=description,
        location_id=str(location_id),
        timestamp=timestamp,
        metadata=metadata,
        witness_ids=witness_ids,
    )
    await database.insert(Tables.Events, event.db_dict())
    return True


def discord_listener():
    if not ANNOUNCER_DISCORD_TOKEN:
        return
    print("Starting Discord listener")
    sys.stdout = open("discord_server.out", "a", buffering=1)
    sys.stderr = open("discord_server_errors.out", "a", buffering=1)
    print("Starting Discord listener")
    bot = hikari.GatewayBot(
        token=ANNOUNCER_DISCORD_TOKEN,
        intents=(hikari.Intents.ALL_UNPRIVILEGED | hikari.Intents.MESSAGE_CONTENT),
    )

    @bot.listen()
    async def inbound_message(event: hikari.GuildMessageCreateEvent) -> None:
        # Do not respond to bots nor webhooks pinging us, only user accounts
        if not event.is_human:
            return

        message = event.message
        asked = message.referenced_message
        await record_human_message(
            channel_id=str(message.channel_id),
            message_id=str(message.id),
            author=message.author.username,
            author_id=str(message.author.id),
            content=message.content or "",
            timestamp=message.timestamp,
            reply_to_id=str(asked.id) if asked else None,
            reply_to_content=asked.content if asked else None,
        )

    bot.run()
