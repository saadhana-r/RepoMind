"""Which language model writes the answers, and how to reach it.

Every provider offers an OpenAI-compatible endpoint, so one client covers them all.
"""
import os
import re
from dataclasses import dataclass

import openai
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from sqlalchemy.orm import Session

from app.config import OLLAMA_URL
from app.database.models import Settings


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    model: str
    cost: str
    privacy: str
    base_url: str = ""
    key_url: str = ""
    key_env: str = ""
    # Room for source code in one question, and for the reply. Small limits keep free tiers usable.
    context_chars: int = 60_000
    max_tokens: int = 8_000
    history: int = 3


PROVIDERS = {p.id: p for p in (
    Provider("ollama", "Local model (Ollama)", "qwen2.5-coder:1.5b", "Free, no account",
             "Runs on this computer. Code and questions never leave it. Answers are basic, can be wrong and often lack citations.",
             base_url=f"{OLLAMA_URL}/v1", context_chars=7_000, max_tokens=800, history=1),
    Provider("gemini", "Google Gemini", "gemini-3.8-flash", "Free tier with a daily limit",
             "Questions and code excerpts go to Google. On the free tier, Google may use them to improve its products.",
             base_url="https://generativelanguage.googleapis.com/v1beta/openai/", key_url="https://aistudio.google.com/apikey",
             key_env="GEMINI_API_KEY"),
    # Groq counts the prompt and the reply together against 8,000 tokens a minute.
    Provider("groq", "Groq", "openai/gpt-oss-120b", "Free tier with a per-minute limit",
             "Questions and code excerpts go to Groq.",
             base_url="https://api.groq.com/openai/v1", key_url="https://console.groq.com/keys",
             key_env="GROQ_API_KEY", context_chars=12_000, max_tokens=3_000, history=1),
)}


@dataclass(frozen=True)
class Choice:
    provider: Provider
    model: str
    key: str | None = None


class LLMError(Exception):
    """A connection problem worth showing to the user as is."""


def _saved(db: Session) -> Settings | None:
    return db.get(Settings, 1)


def key_for(db: Session, provider: Provider) -> str | None:
    saved = _saved(db)
    return (saved.keys.get(provider.id) if saved else None) or (os.getenv(provider.key_env) if provider.key_env else None) or None


def usable(db: Session, provider: Provider) -> bool:
    return provider.id == "ollama" or key_for(db, provider) is not None


def current(db: Session) -> Choice | None:
    """The choice made in Settings, else whatever the environment configures. None: search only."""
    saved = _saved(db)
    if saved and saved.provider:
        provider = PROVIDERS.get(saved.provider)
        return Choice(provider, saved.model or provider.model, key_for(db, provider)) if provider and usable(db, provider) else None
    if saved and saved.provider == "":
        return None  # turned off on purpose
    wanted = os.getenv("REPOMIND_LLM_PROVIDER")
    for provider in ([PROVIDERS[wanted]] if wanted in PROVIDERS else [p for p in PROVIDERS.values() if p.id != "ollama"]):
        if usable(db, provider):
            model = os.getenv("REPOMIND_LLM_MODEL") if wanted == provider.id else None
            return Choice(provider, model or provider.model, key_for(db, provider))
    return None


def chat_model(choice: Choice) -> BaseChatModel:
    provider = choice.provider
    return ChatOpenAI(
        model=choice.model, base_url=provider.base_url, api_key=choice.key or "none", streaming=True,
        timeout=600, max_retries=1, extra_body={"max_tokens": provider.max_tokens},
    )


def test(choice: Choice) -> None:
    """Checks the key and the model by listing models, which is free everywhere."""
    provider = choice.provider
    try:
        client = openai.OpenAI(base_url=provider.base_url, api_key=choice.key or "none", timeout=15, max_retries=0)
        names = {m.id.removeprefix("models/") for m in client.models.list()}
    except Exception as error:
        raise LLMError(explain(error, choice)) from None
    if choice.model not in names:
        raise LLMError(
            f"Ollama is running, but {choice.model} isn't downloaded. Run: docker compose exec ollama ollama pull {choice.model}"
            if provider.id == "ollama" else f"{provider.name} accepted the key, but has no model named {choice.model}.")


def explain(error: Exception, choice: Choice) -> str:
    name = choice.provider.name
    status = getattr(error, "status_code", None)
    message = re.sub(r"\s+", " ", str(getattr(error, "message", "") or error))[:300]
    if choice.key:
        message = message.replace(choice.key, "[key]")
    if status in (401, 403) or (status == 400 and "api key" in message.lower()):
        return f"{name} rejected the key. Check it in AI settings."
    if status == 404:
        return f"{name} has no model named {choice.model}. Choose another in AI settings."
    if status == 413:
        return f"{name} says the question is too large for its limits. Ask something narrower, or use another provider."
    if status == 429:
        return f"{name}'s usage limit was reached. Wait and ask again, or switch provider in AI settings."
    if status in (500, 502, 503, 504, 529):
        return f"{name} is too busy to answer with {choice.model} right now. Try again in a few minutes, or choose another model in AI settings."
    if status:
        return f"{name} returned an error: {message}"
    if isinstance(error, openai.APIConnectionError):
        return ("Ollama isn't answering. Start RepoMind with the local AI option." if choice.provider.id == "ollama"
                else f"Couldn't reach {name}. Check the internet connection.")
    if isinstance(error, openai.OpenAIError):
        return f"{name} isn't set up. Add a key in AI settings."
    return "Something went wrong while writing the answer. The server log has details."
