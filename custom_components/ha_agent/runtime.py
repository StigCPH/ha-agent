"""Persistent previews and single-flight school-plan analysis."""
import asyncio
from datetime import datetime, timedelta
import re
import uuid
from typing import Any
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import ACTIVITY_SIGNAL, DOMAIN, SIGNAL
from .plan import plain_text, source_key, task_instructions, validate_plan, PLAN_SCHEMA

MAX_EXCHANGES = 20
MAX_CHATS = 12
CHAT_GAP = timedelta(minutes=30)
# What a conversation was about, for its icon on the TV: the first that matches its questions.
CHAT_ICONS = (
    ("pin", r"hvor er|kort|placering|position|adresse|where is|map"),
    ("phone", r"telefon|mobil|phone|galaxy|iphone"),
    ("temp", r"temperatur|grader|varm|kold|frost|°"),
    ("weather", r"vejr|regn|sne|blæs|weather"),
    ("camera", r"kamera|camera|video"),
    ("light", r"\blys|lampe|light"),
    ("music", r"musik|spotify|sang|music|afspil"),
    ("list", r"indkøb|liste|husk|handle|shopping"),
    ("calendar", r"kalender|aftale|i morgen|uge|skole|calendar"),
    ("film", r"film|serie|stargate|fortæl om|præsent"),
)


def _time(text):
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def chat_summary(chat):
    """Title, icon and size of one conversation, for the TV's list of earlier ones."""
    exchanges = chat.get("exchanges") or []
    first = next((e["question"] for e in exchanges if e.get("question")), "") or (exchanges[0]["answer"] if exchanges else "")
    title = re.sub(r"^(hej |hey )?jarvis[,!.]?\s*", "", first.strip(), flags=re.IGNORECASE).rstrip("?.! ")
    title = title[:1].upper() + title[1:]
    if len(title) > 42:
        title = title[:40].rsplit(" ", 1)[0] + " …"
    words = " ".join(e.get("question") or "" for e in exchanges).casefold()
    icon = next((name for name, pattern in CHAT_ICONS if re.search(pattern, words)), "chat")
    return {"id": chat["id"], "title": title or "Samtale", "icon": icon, "first": first[:120],
            "at": exchanges[0]["at"] if exchanges else None, "count": len(exchanges)}


def chat_active_at(chat):
    """When a conversation was last used: its newest exchange, or when it was started or opened again."""
    times = [_time(chat.get("touched"))]
    if chat.get("exchanges"):
        times.append(_time(chat["exchanges"][-1]["at"]))
    times = [t for t in times if t is not None]
    return max(times) if times else None


def current_chat(chats, now=None):
    """The conversation going on: the one used last, if that was less than half an hour ago."""
    now = now or dt_util.utcnow()
    used = [(chat_active_at(c), c) for c in chats]
    used = [(t, c) for t, c in used if t is not None and now - t < CHAT_GAP]
    return max(used, key=lambda pair: pair[0])[1] if used else None


def earlier_chats(chats, now=None):
    """The other conversations that were said something in, the last used first."""
    current = current_chat(chats, now)
    others = [c for c in chats if c is not current and c.get("exchanges")]
    return sorted(others, key=lambda c: chat_active_at(c) or datetime.min.replace(tzinfo=dt_util.UTC), reverse=True)


def start_chat(chats, now=None, asked_by=None):
    """A new, empty conversation that the next exchange goes into. asked_by: the words that asked for it;
    that exchange is an instruction, not part of the new conversation, so it is left out."""
    chat = {"id": uuid.uuid4().hex[:8], "exchanges": [], "touched": (now or dt_util.utcnow()).isoformat()}
    if asked_by:
        chat["skip"] = asked_by
    kept = [c for c in chats if c.get("exchanges")]
    return (kept + [chat])[-MAX_CHATS:], chat


def continue_chat(chats, chat_id, now=None):
    """Make an earlier conversation the one going on; returns None when there is no such conversation."""
    if not any(c["id"] == chat_id for c in chats):
        return None
    when = (now or dt_util.utcnow()).isoformat()
    return [dict(c, touched=when, continued=when) if c["id"] == chat_id else c for c in chats]


def remember_in_chats(chats, question, answer, at, who=None):
    """Put a finished exchange in the conversation going on; half an hour of quiet starts a new one."""
    moment = _time(at)
    target = current_chat(chats, moment) if moment else None
    if target is None:
        target = {"id": uuid.uuid4().hex[:8], "exchanges": []}
        chats = (chats + [target])[-MAX_CHATS:]
    if target.get("skip"):
        # The first exchange after "start en ny samtale": that request itself, left out.
        changed = {k: v for k, v in target.items() if k != "skip"}
        if target["skip"] == question or not target["exchanges"]:
            return [changed if c is target else c for c in chats]
    updated = remember_exchange(target["exchanges"], question, answer, at, who)
    if updated is target["exchanges"]:
        return chats
    changed = dict(target, exchanges=updated)
    changed.pop("continued", None)  # said something: it is simply the conversation now
    return [changed if c is target else c for c in chats]


def remember_exchange(log, question, answer, at, who=None):
    """Add a finished question and answer to the log. A longer answer to the same question replaces the
    shorter one, because the page reports the answer again as it grows and after tool calls."""
    question = (question or "").strip()
    question = "" if question == "…" else question
    answer = (answer or "").strip()
    if not answer:
        return log
    if log and log[-1]["answer"] == answer:
        return log
    entry = {"question": question, "answer": answer, "at": at}
    if who:
        entry["who"] = who
    last = log[-1] if log else None
    if last and (answer.startswith(last["answer"]) or (question and last["question"] == question)):
        return log[:-1] + [dict(entry, question=question or last["question"], **({"who": last["who"]} if last.get("who") and not who else {}))]
    return (log + [entry])[-MAX_EXCHANGES:]


class Runtime:
    def __init__(self, hass: HomeAssistant, entry, client):
        self.hass, self.entry, self.client = hass, entry, client
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.preview")
        self.preview: dict[str, Any] = {}
        self.attempts: dict[str, str] = {}
        self.last_response: dict[str, Any] = {}
        self.lock = asyncio.Lock()
        self.activity: dict[str, Any] = {"state": "idle"}
        self.exchanges: list[dict[str, Any]] = []
        self.chats: list[dict[str, Any]] = []
        self.chat_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.chats")
        # Your own instructions for Jarvis live, edited on the dashboard; None until first saved there.
        self.instructions: str | None = None
        self.instructions_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.instructions")

    def set_activity(self, **values):
        """What the conversation agent is doing now, for the Conversation sensor."""
        self.activity = values
        if values.get("answer") and values.get("live", "idle") == "idle":
            at = values.get("answered_at") or dt_util.utcnow().isoformat()
            self.exchanges = remember_exchange(self.exchanges, values.get("question"), values.get("answer"), at)
            chats = remember_in_chats(self.chats, values.get("question"), values.get("answer"), at, values.get("who"))
            if chats is not self.chats:
                self.chats = chats
                self.chat_store.async_delay_save(lambda: {"chats": self.chats}, 10)
        canvas = self.hass.data.get(f"{DOMAIN}_tv")
        if canvas is not None:
            canvas.follow_activity(values)
        async_dispatcher_send(self.hass, ACTIVITY_SIGNAL + self.entry.entry_id)

    async def load(self):
        saved = await self.store.async_load() or {}
        self.preview = saved.get("preview", {})
        self.attempts = saved.get("attempts", {})
        self.last_response = saved.get("last_response", {})
        self.chats = (await self.chat_store.async_load() or {}).get("chats", [])
        self.instructions = (await self.instructions_store.async_load() or {}).get("text")
        if self.chats and self.chats[-1]["exchanges"]:
            self.exchanges = list(self.chats[-1]["exchanges"])

    async def save(self):
        await self.store.async_save({"preview": self.preview, "attempts": self.attempts, "last_response": self.last_response})
        async_dispatcher_send(self.hass, SIGNAL + self.entry.entry_id)

    async def analyze(self, source_entity=None, week_offset=None, force=False):
        async with self.lock:
            settings = {**self.entry.data, **self.entry.options}
            entity = source_entity or settings.get("source_entity")
            if not entity:
                raise ValueError("Choose a school-plan source entity first")
            offset = settings.get("week_offset", 1) if week_offset is None else week_offset
            if offset not in (0, 1):
                raise ValueError("Week offset must be 0 or 1")
            attribute = "ugeplan_next" if offset else "ugeplan"
            state = self.hass.states.get(entity)
            raw = state.attributes.get(attribute) if state else None
            if not isinstance(raw, str) or state.state in ("unavailable", "unknown"):
                raise ValueError("The selected school plan is unavailable")
            text = plain_text(raw)
            if len(text) < 40 or len(text) > 40000:
                raise ValueError("The school plan is empty or too large")
            today = dt_util.now().date()
            start = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
            key = source_key(text, start, self.client.agent)
            if self.preview.get("source_key") == key and not force:
                return {**self.preview, "cached": True}
            if key in self.attempts and not force:
                raise ValueError("This source already has an unfinished/failed attempt. Review it before explicitly retrying with force.")
            self.attempts[key] = "pending"
            # Bound retained attempts; no source text or tokens are stored here.
            self.attempts = dict(list(self.attempts.items())[-30:])
            await self.save()
            try:
                reply = await self.client.generate(
                    [{"role": "user", "content": task_instructions(text, start)}], PLAN_SCHEMA,
                )
                # Retain a completed provider response before semantic validation,
                # so rejected evidence can be reviewed without another paid call.
                self.last_response = {**reply, "source_key": key}
                await self.save()
                result = validate_plan(reply["data"], text, start)
                self.preview = {
                    **result, "source_key": key, "source_entity": entity,
                    "source_attribute": attribute, "analyzed_at": dt_util.utcnow().isoformat(),
                    "response_id": reply["response_id"], "usage": reply["usage"],
                    "reminders_enabled": False,
                }
                self.attempts.pop(key, None)
            except Exception:
                self.attempts[key] = "failed_or_uncertain"
                await self.save()
                raise
            await self.save()
            return {**self.preview, "cached": False}
