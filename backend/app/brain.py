"""The Voqalize brain: one class for both the driver and the fleet manager.

Voqalize handles the microphone, speech recognition, turn-taking and the voice.
This brain sees text only. Each turn it asks the ``CoPilot`` what to say and which
screen actions to send, dispatches those actions to the page, and speaks the line.

The page tells the brain who is calling through ``init`` at connect time::

    {"role": "driver", "truck_id": "T2", "lang": "hi"}
    {"role": "manager", "lang": "en"}

Languages: the recogniser runs ``audira-multi`` over Hindi, Tamil and English, so
a driver can switch mid-call. When the reply language changes, both legs (speech
in and speech out) move together in one ``configure`` call.
"""

from __future__ import annotations
import asyncio

from collections.abc import AsyncGenerator

from loguru import logger

from voqalize.sdk import Brain, RequestRejected, Session, Speech, SpeechChunk, SpeechEnd, SpeechStart, UserMessage
from voqalize.sdk.wire import Config, IdleConfig, SttConfig, TtsConfig

from . import llm
from .copilot import CoPilot, Reply
from .lang import SUPPORTED
from .store import Store

# Rohan's voice speaks English and the Indic languages we use, so the voice never
# changes; only the language does.
VOICE = "aurivox-1/rohan"
STT_MODEL = "audira-multi"
# Wait a little longer through pauses: drivers speak in bursts over road noise.
PATIENCE = 8


def config_for(lang: str) -> Config:
    others = [x for x in SUPPORTED if x != lang]
    return Config(
        stt=SttConfig(model=STT_MODEL, languages=[lang, *others], patience=PATIENCE),
        tts=TtsConfig(voice=VOICE, language=lang),
        # Give the floor back after a false barge-in (cab noise) instead of waiting forever.
        idle=IdleConfig(timeout_ms=12000),
    )


class CoPilotBrain(Brain):
    def __init__(self, store: Store) -> None:
        self.store = store
        self.copilot: CoPilot | None = None
        self.spoken_lang: str | None = None

    async def on_session_start(self, session: Session) -> None:
        init = session.init or {}
        self.copilot = CoPilot(
            self.store,
            role=str(init.get("role", "driver")),
            truck_id=str(init.get("truck_id", "T2")),
            lang=str(init.get("lang") or "") or None,
        )
        await self._speak_in(session, self.copilot.lang)

    async def _speak_in(self, session: Session, lang: str) -> None:
        if lang == self.spoken_lang:
            return
        try:
            await session.configure(config_for(lang))
            self.spoken_lang = lang
        except RequestRejected as e:
            # Keep talking in whatever is configured rather than dropping the call.
            logger.warning("configure for {} rejected: {}", lang, e)

    def _apply(self, session: Session, reply: Reply) -> None:
        for action in reply.actions:
            session.dispatch(action)

    async def greet(self, session: Session) -> str | None:
        assert self.copilot is not None
        reply = self.copilot.greet()
        self._apply(session, reply)
        return reply.text

    async def on_user_message(self, session: Session, msg: UserMessage) -> AsyncGenerator[Speech, None]:
        assert self.copilot is not None
        reply = await asyncio.to_thread(self.copilot.handle, msg.text, msg.language)
        if reply.intent == "fallback" and llm.enabled():
            said = await llm.answer(msg.text, reply.lang, self.copilot.role, self.copilot.truck_id)
            if said:
                reply.text, reply.intent = said, "llm"
        await self._speak_in(session, reply.lang)
        self._apply(session, reply)
        if reply.text:
            yield SpeechStart()
            yield SpeechChunk(reply.text)
            yield SpeechEnd()

    async def on_user_idle(self, session, idle) -> AsyncGenerator[Speech, None]:
        # Stay quiet: a driver who says nothing is concentrating on the road.
        return
        yield  # pragma: no cover
