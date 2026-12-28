"""Calls to the chat models, with plain text or schema-validated replies."""

from typing import Optional, TypeVar

from pydantic import BaseModel, ValidationError

from .parameters import DEFAULT_FAST_MODEL, DEFAULT_SMART_MODEL, MAX_MODEL_CALLS

T = TypeVar("T", bound=BaseModel)

MAX_OUTPUT_TOKENS = 16000


class ModelCallLimitReached(Exception):
    """The run has used all the model calls it is allowed."""


class ModelReplyError(Exception):
    """The model returned nothing usable (refused, cut off or off-schema)."""


class CallCounter:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0

    def take(self):
        if self.limit and self.used >= self.limit:
            raise ModelCallLimitReached(
                f"Stopped after {self.used} model calls. Raise MAX_MODEL_CALLS in .env to run for longer."
            )
        self.used += 1


call_counter = CallCounter(MAX_MODEL_CALLS)


class OpenAIBackend:
    def __init__(self):
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI()

    async def complete(self, model: str, prompt: str, effort: str) -> str:
        response = await self.client.responses.create(
            model=model,
            input=prompt,
            reasoning={"effort": effort},
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        return response.output_text

    async def parse(
        self, model: str, prompt: str, schema: type[T], effort: str
    ) -> Optional[T]:
        response = await self.client.responses.parse(
            model=model,
            input=prompt,
            text_format=schema,
            reasoning={"effort": effort},
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        return response.output_parsed


class AnthropicBackend:
    # If a safety classifier declines a request, let the API retry it on
    # another model instead of failing the agent's turn.
    options = {
        "max_tokens": MAX_OUTPUT_TOKENS,
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }

    def __init__(self):
        from anthropic import AsyncAnthropic

        self.client = AsyncAnthropic()

    def _options(self, model: str) -> dict:
        # Haiku has no server-side fallback
        if "haiku" in model:
            return {"max_tokens": MAX_OUTPUT_TOKENS}
        return self.options

    async def complete(self, model: str, prompt: str, effort: str) -> str:
        response = await self.client.beta.messages.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort},
            **self._options(model),
        )
        if response.stop_reason != "end_turn":
            return ""
        return "".join(b.text for b in response.content if b.type == "text")

    async def parse(
        self, model: str, prompt: str, schema: type[T], effort: str
    ) -> Optional[T]:
        response = await self.client.beta.messages.parse(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            output_format=schema,
            output_config={"effort": effort},
            **self._options(model),
        )
        if response.stop_reason != "end_turn":
            return None
        return response.parsed_output


_backends: dict[str, object] = {}


def get_backend(model: str):
    provider = "anthropic" if model.startswith("claude") else "openai"
    if provider not in _backends:
        _backends[provider] = (
            AnthropicBackend() if provider == "anthropic" else OpenAIBackend()
        )
    return _backends[provider]


class ChatModel:
    """A chat model. The SDKs already retry network errors and rate limits."""

    def __init__(self, model: str = DEFAULT_SMART_MODEL):
        self.model = model
        self.effort = "low" if model == DEFAULT_FAST_MODEL else "medium"

    async def complete(self, prompt: str) -> str:
        call_counter.take()
        text = await get_backend(self.model).complete(self.model, prompt, self.effort)
        if not text:
            raise ModelReplyError(f"{self.model} returned no text")
        return text

    async def parse(self, prompt: str, schema: type[T], attempts: int = 2) -> T:
        """Get a reply that matches the schema."""
        error: Optional[Exception] = None
        for _ in range(attempts):
            call_counter.take()
            try:
                parsed = await get_backend(self.model).parse(
                    self.model, prompt, schema, self.effort
                )
            except (ValidationError, ValueError) as e:
                error = e
                continue
            if parsed is not None:
                return parsed
        raise ModelReplyError(
            f"{self.model} returned no usable {schema.__name__}"
        ) from error
