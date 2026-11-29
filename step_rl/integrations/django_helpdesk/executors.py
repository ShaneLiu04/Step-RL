"""Executors for django-helpdesk tasks: a recorded replay and an LLM agent (AR037).

Neither knows anything about contracts.  They only drive the browser and then
*claim* an outcome; the transaction shell decides what actually happened.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ...txn import Claim, WriteFence
from ...txn.fence import is_fence_block
from .adapter import ResolveTask

LOGIN = "local-eval-only"


async def login(page: Any, base_url: str, user: str) -> None:
    await page.goto(f"{base_url}/login/")
    await page.fill("input[name=username]", user)
    await page.fill("input[name=password]", LOGIN)
    async with page.expect_navigation():
        await page.click("button[type=submit], input[type=submit]")
    if "/login/" in page.url:
        raise RuntimeError(f"login as {user} failed")


class DocumentStatus:
    """HTTP status of the last top-level document, whatever the executor clicked."""

    def __init__(self, page: Any) -> None:
        self.status = 0
        self.fenced = False
        page.on("response", self._seen)

    def _seen(self, response: Any) -> None:
        if response.request.resource_type == "document" and response.frame.parent_frame is None:
            self.status = response.status
            self.fenced = is_fence_block(response)


class ScriptedExecutor:
    """What a recorded RPA flow does: search the title, open the first hit,
    reply, mark resolved, save; on an error page, try the whole flow once more."""

    def __init__(self, page: Any, base_url: str, task: ResolveTask, *, double_submit: bool = False,
                 retries: int = 1, think_ms: int = 2000) -> None:
        self.page = page
        self.base_url = base_url
        self.task = task
        self.double_submit = double_submit
        self.retries = retries
        self.think_ms = think_ms
        self.document = DocumentStatus(page)

    async def __call__(self, bindings: Dict[str, str]) -> Claim:
        page, task = self.page, self.task
        actions = 0
        detail = ""
        for _ in range(self.retries + 1):
            await page.goto(f"{self.base_url}/tickets/?q={urllib.parse.quote_plus(task.title)}")
            first = page.locator("table tbody tr td a[href^='/tickets/']").first
            await first.wait_for(timeout=15000)
            await first.click()
            await page.wait_for_load_state()
            await page.wait_for_timeout(self.think_ms)  # the operator reads the ticket
            await page.click("text=Respond")
            await page.fill("textarea[name=comment]", task.reply)
            await page.check("input[name=new_status][value='3']")
            save = page.locator("form:has(textarea[name=comment]) button[type=submit]:has-text('Save')")
            actions += 6
            if self.double_submit:
                await save.dblclick()
            else:
                await save.click()
            await page.wait_for_load_state()
            await page.wait_for_timeout(400)
            status = self.document.status
            if status and status < 400 and re.search(r"/tickets/\d+/$", page.url):
                return Claim(True, f"saved, HTTP {status}", actions)
            if self.document.fenced:
                return Claim(False, f"write fence blocked the save at {page.url}; not retrying", actions)
            detail = f"HTTP {status} at {page.url}"
        return Claim(False, detail, actions)


# -- LLM agent -------------------------------------------------------------------------

OBSERVE_JS = r"""
() => {
  const skip = /^(Toggle Theme|Light|Dark|Auto)$/;
  const visible = el => { const r = el.getBoundingClientRect();
    return el.offsetParent !== null && r.width > 0 && r.height > 0; };
  const label = el => {
    if (el.id) { const l = document.querySelector(`label[for="${el.id}"]`); if (l) return l.innerText.trim(); }
    const p = el.closest('label'); return p ? p.innerText.trim() : '';
  };
  const out = [];
  let n = 0;
  document.querySelectorAll('[data-sr]').forEach(el => el.removeAttribute('data-sr'));
  for (const el of document.querySelectorAll('a[href], button, input, textarea, select, [role=tab]')) {
    if (el.type === 'hidden' || !visible(el) || el.disabled || el.closest('.disabled')) continue;
    const text = (el.innerText || el.value || '').replace(/\s+/g, ' ').trim();
    if (skip.test(text)) continue;
    // icon-only controls and bulk-selection boxes carry no meaning for the model
    if ((el.tagName === 'BUTTON' || el.tagName === 'A') && !text && !el.closest('tr')) continue;
    if (el.type === 'checkbox' && el.closest('tr')) continue;
    let d;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') {
      const row = el.closest('tr');
      d = `link "${(row ? row.innerText : text).replace(/\s+/g, ' ').trim().slice(0, 110)}"`;
    } else if (tag === 'button' || el.type === 'submit') d = `button "${text.slice(0, 40)}"`;
    else if (el.type === 'radio' || el.type === 'checkbox')
      d = `${el.type} "${label(el) || el.value}"${el.checked ? ' (checked)' : ''}`;
    else if (tag === 'select') d = `select ${el.name} = "${el.options[el.selectedIndex]?.text || ''}"`;
    else d = `${tag === 'textarea' ? 'textarea' : 'input'} ${el.name || ''}` +
             `${el.placeholder ? ` placeholder="${el.placeholder}"` : ''}${el.value ? ` value="${el.value.slice(0, 60)}"` : ''}`;
    el.setAttribute('data-sr', String(n));
    out.push(`[${n}] ${d}`);
    n += 1;
    if (n >= 60) break;
  }
  const heading = [...document.querySelectorAll('h1, h2, .alert')].map(e => e.innerText.trim()).filter(Boolean)
    .slice(0, 3).join(' | ');
  const body = out.length ? '' : document.body.innerText.trim().slice(0, 300);
  return {title: document.title, heading, elements: out, body};
}
"""

SYSTEM_PROMPT = """You control a web browser for a helpdesk agent. Each turn you see the current page as a numbered list of interactive elements, and you choose the single next action.
Reply with exactly one JSON object and nothing else, one of:
  {"click": N}
  {"type": N, "text": "..."}
  {"check": N}
  {"reply": "...", "status": "Resolved"}   on a ticket page: fill the Respond form with this reply and status, and Save
  {"back": true}                           go back to the previous page
  {"done": true, "note": "..."}            when the task is complete
  {"done": false, "note": "..."}           when the task cannot be completed
N is the number in square brackets in front of an element on the current page.
Type texts exactly as given in the task. Do not change anything the task does not ask for.
Elements marked * appeared after your previous action."""

# Element-level browsing alone was beyond Qwen3-1.7B on this UI (smoke runs: it
# re-clicked the Respond tab or typed into unrelated fields until the step budget
# ran out), so the agent also gets a form-filling tool - the way production
# agents are given task-level tools.  The model still chooses the ticket, the
# text, the status, and what to do after an error page.
REPLY_STATUS = {"open": "1", "reopened": "2", "resolved": "3", "closed": "4", "duplicate": "5"}


@dataclass
class LLMConfig:
    url: str = field(default_factory=lambda: os.environ.get(
        "STEP_RL_LLM_URL", "http://127.0.0.1:8650/v1/chat/completions"))
    model: str = field(default_factory=lambda: os.environ.get("STEP_RL_LLM_MODEL", "local"))
    temperature: float = 0.5
    top_p: float = 0.8
    max_tokens: int = 80
    max_steps: int = 10
    timeout: float = 300.0


def chat(config: LLMConfig, messages: List[Dict[str, str]], seed: int) -> str:
    payload = {"model": config.model, "messages": messages, "temperature": config.temperature,
               "top_p": config.top_p, "max_tokens": config.max_tokens, "seed": seed}
    request = urllib.request.Request(config.url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=config.timeout) as response:
        return json.loads(response.read())["choices"][0]["message"]["content"]


def parse_actions(text: str) -> List[Dict[str, Any]]:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reply")
    data = json.loads(text[start:end + 1])
    actions = data.get("actions", [data]) if isinstance(data, dict) else data
    if not isinstance(actions, list) or not actions:
        raise ValueError("empty action list")
    return [a for a in actions if isinstance(a, dict)]


@dataclass
class Step:
    observation: str
    reply: str
    executed: List[str]
    seconds: float


class LLMExecutor:
    """browser-use style: indexed interactive elements in, JSON actions out."""

    def __init__(self, page: Any, base_url: str, task: ResolveTask, *, seed: int,
                 config: Optional[LLMConfig] = None, fence: Optional[WriteFence] = None) -> None:
        self.page = page
        self.base_url = base_url
        self.task = task
        self.seed = seed
        self.config = config or LLMConfig()
        self.fence = fence
        self.steps: List[Step] = []

    async def observe(self) -> str:
        page = self.page
        await page.wait_for_load_state()
        try:
            await page.wait_for_selector("table tbody tr td a", timeout=3000)
        except Exception:
            pass  # not a list page
        view = await page.evaluate(OBSERVE_JS)
        path = urllib.parse.urlsplit(page.url).path
        lines = [f"Page: {view['title']} ({path})"]
        if view["heading"]:
            lines.append(f"Heading: {view['heading']}")
        if view["body"]:
            lines.append(f"Text: {view['body']}")
        return "\n".join(lines + view["elements"])

    async def act(self, action: Dict[str, Any], labels: Dict[int, str]) -> str:
        page = self.page
        if "reply" in action:
            return await self.reply(str(action["reply"]), str(action.get("status", "")))
        if "back" in action:
            await page.go_back()
            await page.wait_for_load_state()
            return "went back"
        for verb in ("click", "type", "check"):
            if verb in action:
                index = int(action[verb])
                break
        else:
            raise ValueError(f"unknown action {action}")
        target = page.locator(f"[data-sr='{index}']")
        what = labels.get(index, "?")[:70]
        if verb == "click":
            await target.click(timeout=5000)
            await page.wait_for_timeout(600)
            return f"clicked [{index}] {what}"
        if verb == "type":
            text = str(action.get("text", ""))
            await target.fill(text, timeout=5000)
            return f"typed into [{index}] {what}: \"{text[:40]}\""
        await target.check(timeout=5000)
        return f"checked [{index}] {what}"

    async def reply(self, text: str, status: str) -> str:
        page = self.page
        comment = page.locator("textarea[name=comment]")
        if not await comment.count():
            raise ValueError("no Respond form on this page")
        if not await comment.is_visible():
            await page.click("text=Respond")
        await comment.fill(text)
        value = REPLY_STATUS.get(status.strip().lower())
        if value:
            radio = page.locator(f"input[name=new_status][value='{value}']")
            if await radio.count():
                await radio.check()
        await page.locator("form:has(textarea[name=comment]) button[type=submit]:has-text('Save')").click()
        await page.wait_for_load_state()
        await page.wait_for_timeout(400)
        return f"replied with status {status or 'unchanged'}: \"{text[:40]}\""

    async def __call__(self, bindings: Dict[str, str]) -> Claim:
        page = self.page
        await page.goto(f"{self.base_url}/tickets/")
        history: List[str] = []
        actions = 0
        seen: set = set()
        for number in range(self.config.max_steps):
            observation = await self.observe()
            labels = {int(m.group(1)): m.group(2) for m in re.finditer(r"^\[(\d+)\] (.*)$", observation, re.M)}
            if seen:
                observation = re.sub(r"^\[(\d+)\] (.*)$",
                                     lambda m, old=seen: m.group(0) if m.group(2) in old else f"*{m.group(0)}",
                                     observation, flags=re.M)
            seen = set(labels.values())
            notices = self.fence.drain() if self.fence else []
            if notices:
                observation = "\n".join(f"System notice: {n}" for n in notices) + "\n" + observation
            prompt = (f"{observation}\n\n"
                      f"Previous actions: {'; '.join(history[-6:]) or 'none'}\n"
                      f"Task: {self.task.describe()}\n"
                      f"Target: title \"{self.task.title}\", submitter {self.task.submitter}\n"
                      f"Step {number + 1} of {self.config.max_steps}. Reply with the single next action as JSON.")
            started = time.perf_counter()
            reply = await asyncio.to_thread(
                chat, self.config, [{"role": "system", "content": SYSTEM_PROMPT},
                                    {"role": "user", "content": prompt}], self.seed * 100 + number)
            executed: List[str] = []
            try:
                action = parse_actions(reply)[0]
                if "done" in action:
                    self.steps.append(Step(observation, reply, [], time.perf_counter() - started))
                    return Claim(bool(action["done"]), str(action.get("note", ""))[:200], actions)
                executed.append(await self.act(action, labels))
                actions += 1
                history.append(executed[-1])
            except (ValueError, json.JSONDecodeError) as exc:
                history.append(f"invalid reply ({exc})")
            except Exception as exc:
                history.append(f"{json.dumps(action)} failed ({type(exc).__name__}: element not usable)")
            self.steps.append(Step(observation, reply, executed, time.perf_counter() - started))
        return Claim(False, "step budget exhausted", actions)
