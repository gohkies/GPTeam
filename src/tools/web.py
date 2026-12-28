"""Optional tools that look things up on the internet."""

import os

import httpx


async def search_web(agent_input: str) -> str:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            "https://serpapi.com/search.json",
            params={
                "engine": "google",
                "q": agent_input,
                "api_key": os.environ["SERPAPI_API_KEY"],
            },
        )
    if response.is_error:
        # The error text of an httpx exception would include the key
        return f"Search failed with status {response.status_code}"
    results = response.json()

    answer = results.get("answer_box", {})
    lines = [str(answer[k]) for k in ("answer", "snippet") if answer.get(k)]
    lines += [
        f"{r.get('title')}: {r.get('snippet', '')} ({r.get('link')})"
        for r in results.get("organic_results", [])[:5]
    ]
    return "\n".join(lines) or "No results found"


async def ask_wolfram(agent_input: str) -> str:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            "https://api.wolframalpha.com/v1/result",
            params={"appid": os.environ["WOLFRAM_ALPHA_APPID"], "i": agent_input},
        )
    if response.is_error:
        return f"Wolfram Alpha had no answer (status {response.status_code})"
    return response.text
