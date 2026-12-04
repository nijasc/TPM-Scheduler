"""Delivering Discord messages without ever slowing the supervisor down.

Messages are queued and sent one at a time by a background task. Network
trouble and Discord rate limits are retried; anything that still cannot be
delivered after a while is dropped, because a stale alert is just noise.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Dict, Optional, Tuple

from .messages import Message
from .webhook import DiscordWebhook, WebhookError

log = logging.getLogger("nijasc_tpm.notify")

MAX_QUEUE = 60
MAX_AGE = 15 * 60
MAX_ATTEMPTS = 5


class Target:
    def __init__(self, url: str, username: str = "", avatar_url: str = "", mention_id: str = ""):
        self.url = url
        self.username = username
        self.avatar_url = avatar_url
        self.mention_id = mention_id


def build_payload(message: Message, target: Target) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"embeds": [message.embed]}
    if target.username:
        payload["username"] = target.username
    if target.avatar_url:
        payload["avatar_url"] = target.avatar_url
    if message.ping and target.mention_id:
        payload["content"] = "<@%s>" % target.mention_id
        payload["allowed_mentions"] = {"parse": [], "users": [target.mention_id]}
    else:
        payload["content"] = ""
        # Nothing in an embed may ever ping anyone.
        payload["allowed_mentions"] = {"parse": []}
    return payload


class _Job:
    __slots__ = ("message", "slot", "replace", "final", "created")

    def __init__(self, message: Optional[Message], slot: Optional[str], replace: bool, final: bool):
        self.message = message      # None = just forget the slot
        self.slot = slot
        self.replace = replace
        self.final = final
        self.created = time.monotonic()


class Notifier:
    def __init__(self, resolve_target: Callable[[], Optional[Target]]):
        self._resolve_target = resolve_target
        self._queue: "asyncio.Queue[Optional[_Job]]" = asyncio.Queue()
        self._task: Optional["asyncio.Task[None]"] = None
        # slot name -> (webhook url, message id) of what was actually posted
        self._slots: Dict[str, Tuple[str, str]] = {}
        # slot names that have (or will have, once the queue is worked off) a message
        self._open_slots: set = set()
        self._closing = False
        self._last_error = ""
        self.sent = 0
        self.failed = 0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    def send(self, message: Message, *, slot: Optional[str] = None, replace: bool = False,
             final: bool = False) -> None:
        """Queue a message.

        ``slot`` remembers the posted message under a name. With ``replace``
        the message already in that slot is edited instead of posting a new
        one (falling back to a new post if it is gone). ``final`` closes the
        slot afterwards, so the next message for it is posted fresh.

        Slot bookkeeping is done by the worker in queue order, so a "replace"
        queued right behind the original post still finds it.
        """
        if self._closing:
            return
        if self._queue.qsize() >= MAX_QUEUE:
            self.failed += 1
            log.warning("Discord queue is full; dropping a message")
            return
        if slot:
            if final:
                self._open_slots.discard(slot)
            else:
                self._open_slots.add(slot)
        self._queue.put_nowait(_Job(message, slot, replace, final))

    def forget(self, slot: str) -> None:
        """Close a slot (in queue order) without posting anything."""
        self._open_slots.discard(slot)
        if not self._closing:
            self._queue.put_nowait(_Job(None, slot, False, True))

    def has(self, slot: str) -> bool:
        """True if a message for this slot is posted or on its way."""
        return slot in self._open_slots

    async def close(self, timeout: float = 8.0) -> None:
        """Send what is queued (within ``timeout``) and stop."""
        self._closing = True
        if self._task is None:
            return
        self._queue.put_nowait(None)
        try:
            await asyncio.wait_for(asyncio.shield(self._task), timeout)
        except asyncio.TimeoutError:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None

    # -- worker ---------------------------------------------------------

    async def _run(self) -> None:
        while True:
            job = await self._queue.get()
            if job is None:
                return
            try:
                await self._deliver(job)
            except asyncio.CancelledError:
                raise
            except Exception:  # never let a bug here take the supervisor down
                self.failed += 1
                log.exception("unexpected error while sending a Discord message")

    async def _deliver(self, job: _Job) -> None:
        if job.message is None:
            if job.slot:
                self._slots.pop(job.slot, None)
            return
        loop = asyncio.get_running_loop()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if time.monotonic() - job.created > MAX_AGE:
                self.failed += 1
                log.warning("dropping a Discord message that could not be sent for 15 minutes")
                return
            target = self._resolve_target()
            if target is None:
                return
            try:
                hook = DiscordWebhook(target.url)
            except ValueError as exc:
                self._report("Discord webhook is not usable: %s" % exc)
                self.failed += 1
                return
            payload = build_payload(job.message, target)
            try:
                await loop.run_in_executor(None, self._send_blocking, hook, job, payload)
                self.sent += 1
                self._last_error = ""
                return
            except WebhookError as exc:
                if not exc.retryable or attempt == MAX_ATTEMPTS:
                    self.failed += 1
                    self._report("Discord message not sent: %s" % exc)
                    return
                delay = exc.retry_after if exc.retry_after is not None else min(30.0, 2.0 * attempt ** 2)
                delay = max(0.5, min(float(delay), 60.0))
                if self._closing:
                    if attempt >= 2:
                        self.failed += 1
                        return
                    delay = min(delay, 2.0)
                log.info("Discord message delayed (%s); retrying in %.0fs", exc, delay)
                await asyncio.sleep(delay)

    def _send_blocking(self, hook: DiscordWebhook, job: _Job, payload: Dict[str, Any]) -> None:
        slot = job.slot
        if slot and job.replace:
            stored = self._slots.get(slot)
            if stored and stored[0] == hook.url:
                try:
                    hook.edit(stored[1], payload)
                    if job.final:
                        self._slots.pop(slot, None)
                    return
                except WebhookError as exc:
                    if exc.retryable:
                        raise
                    # The old message is gone or cannot be edited: post a new one.
                    self._slots.pop(slot, None)
        message_id = hook.send(payload)
        if slot:
            if message_id and not job.final:
                self._slots[slot] = (hook.url, message_id)
            else:
                self._slots.pop(slot, None)

    def _report(self, text: str) -> None:
        # Avoid filling the log with the same failure over and over.
        if text != self._last_error:
            self._last_error = text
            log.warning(text)
