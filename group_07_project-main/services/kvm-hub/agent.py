"""Agents hosted on the hub itself.

The hub runs the agent loop next to the BMC tools, so the agent works even
when no PC is connected. Its model is one of:

anthropic  Claude through the Anthropic API with your own API key
           (official `anthropic` Python SDK, installed by install.sh).
openai     Any OpenAI-compatible chat endpoint you point it at, usually a
           local model on the LAN: Ollama, llama.cpp server, vLLM, LM Studio.
           Give its address (e.g. 192.168.1.50:11434) and, if it wants one,
           a key.

The agent calls the same tools as MCP clients, capped by ACCESS, and asks a
person in the console before running tools that CONFIRM covers. An optional
watch loop runs a read-only health check every WATCH_INTERVAL_MIN minutes and
records an alert only when something needs a person. With SUMMARY_AUTO=1 it
also rewrites the Servers page's fleet summary when a server's state changes
(services/kvm-hub/fleet.py).
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import server as mcp  # services/kvm-mcp/server.py
from agent_memory import Memory, NoteError
from agent_keys import KEY_PROVIDERS, KeyStore, KeyStoreError  # noqa: F401 (KeyStoreError re-exported)
from ipmi import IpmiError

AGENT_CONF = "/etc/kvm/agent.conf"
STATE_DIR = "/var/lib/kvm/agent"
CONVERSATIONS_FILE = "conversations.json"  # in STATE_DIR: the Hub page's chats, kept across restarts
# openai = OpenAI's own API with your key; local = any OpenAI-compatible server on this network.
PROVIDERS = ("off", "anthropic", "openai", "local")
OPENAI_URL = "https://api.openai.com/v1"
ACCESS_LEVELS = ("read", "control", "full")
# The most a person of each console role may have the agent do, by asking for it or approving it.
ROLE_ACCESS = {"viewer": "read", "operator": "control", "admin": "full"}
CONFIRM_POLICIES = ("control", "destructive", "never")  # strictest first
# Tools whose results not every console role may see: account names, the BMC's network settings, and
# whatever a raw command returns. The one list for the Servers page's named reads (hub.py), for who may
# have the agent run them, and for who may see a conversation that did.
TOOL_ROLES = {"get_bmc_users": "admin", "get_bmc_network": "operator", "ipmi_raw": "admin"}
# A job is what one person's message (or one unattended run) sets going; resuming it after an approval
# does not refill its budget. MAX_STEPS bounds its model turns; these bound its tool calls and the time
# the hub spends working on it (waiting for a person is not counted).
TOOL_CALLS_PER_TURN = 8
JOB_MAX_SECONDS = 1800
# The MIME types a tool result image may carry when it is shown in the chat log as a data: URI:
# plain bitmaps only. A tool result is attacker-influenced content, and anything it claims beyond
# these (image/svg+xml, text/html, ...) is dropped rather than emitted into the page.
EVENT_IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
EFFORTS = ("off", "low", "medium", "high", "xhigh", "max")
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "", "local": ""}
# With no model picked for a role, take the provider's listed model whose id contains this word:
# on OpenAI, Luna runs the unattended health checks and Sol the chat and the Servers page summary.
# Screen reading (screen_read.py) takes the health check's smaller model: reading a screen is simple.
MODEL_HINTS = {"openai": {"chat": "sol", "watch": "luna", "screen": "luna"}}
ROLES = ("chat", "watch")
# Models that take the server-side refusal fallback ("default" routes by refusal category).
FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WATCH_PROMPT = (
    "Routine check. Look at every configured server with server_overview (and anything else read-only you "
    "need). If everything is healthy, reply with a first line of exactly OK followed by a one-line summary. "
    "If anything needs a person - a critical or failed sensor, a failed fan, a server off that should be on, "
    "new critical BMC events, an unreachable BMC - reply with a first line starting ALERT: that says what is "
    "wrong and on which server, then what you would do next.")
DEFAULTS = {"PROVIDER": "off", "MODEL": "", "WATCH_MODEL": "", "API_KEY": "", "BASE_URL": "", "ACCESS": "read",
            "CONFIRM": "control", "EFFORT": "medium", "MAX_STEPS": "16", "WATCH_INTERVAL_MIN": "0",
            "WATCH_PROMPT": "", "SUMMARY_AUTO": "1",
            # Saved keys (agent_keys.py): the active one per provider, and optional per-model choices.
            # PROVIDER/MODEL are the chat model's; WATCH_PROVIDER (empty = PROVIDER)/WATCH_MODEL the health check's.
            "WATCH_PROVIDER": "", "KEY_ANTHROPIC": "", "KEY_OPENAI": "", "KEY_LOCAL": "", "CHAT_KEY": "",
            "WATCH_KEY": "",
            # Screen reading (screen_read.py, docs/SCREEN-READING.md): its provider (empty = PROVIDER, off = no
            # model), its vision model (empty = the chat model; a local endpoint reads screens only when this
            # names its vision model), its saved key, and the cost bounds on model calls.
            "SCREEN_PROVIDER": "", "SCREEN_MODEL": "", "SCREEN_KEY": "", "SCREEN_MAX_PER_HOUR": "30",
            "SCREEN_MIN_INTERVAL_S": "20",
            # Hardware profiles (hardware_profile.py): fill missing facts with the chat model once per server
            # (1) or only when an admin asks (0), and at most HW_MAX_PER_HOUR model calls an hour.
            "HW_LOOKUP_AUTO": "1", "HW_MAX_PER_HOUR": "10"}

SYSTEM_PROMPT = """\
You are the management agent running on a server-management hub. The hub sits on the same switch as the
servers and reaches each server's BMC (IPMI): sensors, event logs, power, boot device, fans, the serial
console and, on some boards, a screenshot of the screen. People reach you through the hub's web console.

How to work:
- Start from list_servers and server_overview; read before you act.
- Keep answers short and concrete: which server, which reading, what you did, what changed.
- Before any action that changes a server (power, boot device, virtual media, fans, BMC reset), say what you
  are about to do and why in one sentence. The hub may pause and ask a person to approve it; if they
  decline, accept that and suggest an alternative.
- Prefer the gentlest action: soft power-off before hard off; standard fan mode over manual duty.
- If a tool is refused for access reasons, say what access it needs instead of retrying.
- When a person asks about or wants to change how you (the hub agent) are set up - models, effort, access,
  approval policy, health check interval, the Servers summary - use hub_settings and change_hub_settings.
- Memory: when a person tells you something lasting about a server or the setup (what it runs, its quirks,
  who uses it, what not to touch, a part known to be bad, how they want things done), save it with remember,
  briefly and with the server's name. Don't save passing chatter or readings you can look up again. When a
  person corrects a note or it is outdated, forget it (and remember the new fact). Say when you saved one.

Notes on the tools:
""" + mcp.INSTRUCTIONS

# The settings whose change most directly reshapes what the agent may do or where conversations go.
# Documentation of intent for readers and tests: since every change_hub_settings call waits for a
# person regardless (the tool is the model's self-modification surface), the gate no longer
# differentiates — but these are the keys a reviewer should look at hardest on the approval card.
SENSITIVE_SETTINGS = ("PROVIDER", "WATCH_PROVIDER", "SCREEN_PROVIDER", "BASE_URL", "ACCESS", "CONFIRM",
                      "KEY_ANTHROPIC", "KEY_OPENAI", "KEY_LOCAL", "CHAT_KEY", "WATCH_KEY", "SCREEN_KEY")
HUB_TOOLS = [
    mcp.tool("hub_settings", "Read the hub agent's settings",
             "The hub agent's own settings with their allowed values, and the last health check. Keys: PROVIDER, "
             "MODEL (chat and the Servers summary; empty = automatic), WATCH_MODEL (health checks; empty = "
             "automatic), BASE_URL, ACCESS, CONFIRM (which actions wait for a person), EFFORT, MAX_STEPS, "
             "WATCH_INTERVAL_MIN (0 = no scheduled health checks), WATCH_PROMPT, SUMMARY_AUTO (1 = rewrite the "
             "Servers summary when a server changes), and for read_screen: SCREEN_PROVIDER (empty = PROVIDER, "
             "off = no model), SCREEN_MODEL (a vision model; a local endpoint needs one), SCREEN_MAX_PER_HOUR, "
             "SCREEN_MIN_INTERVAL_S; for hardware profile lookups: HW_LOOKUP_AUTO (1 = fill missing facts once "
             "per server), HW_MAX_PER_HOUR. The API key is never shown.",
             required=(), per_target=False),
    mcp.tool("change_hub_settings", "Change the hub agent's settings",
             "Change hub agent settings, e.g. {\"WATCH_INTERVAL_MIN\": \"15\", \"WATCH_MODEL\": \"gpt-6-luna\"}. "
             "Read hub_settings first for the keys and allowed values. Changes apply to new conversations and the "
             "next health check. Only an admin may change settings, and every change waits for a person's "
             "approval — these settings shape what you are and do. The API key can only be entered on the "
             "Hub page.",
             {"changes": {"type": "object", "description": "Setting name -> new value (as text)",
                          "additionalProperties": {"type": ["string", "number", "integer", "boolean"]}}},
             required=("changes",), level="control", per_target=False),
    mcp.tool("remember", "Remember a note",
             "Save a short lasting note to your memory, shown to you in every later conversation and health "
             "check. Use it for what a person tells you about a server or the setup, not for readings.",
             {"note": {"type": "string", "maxLength": 500},
              "server": {"type": "string", "description": "The server it is about (empty for the whole setup)"}},
             required=("note",), per_target=False, idempotent=True),
    mcp.tool("forget", "Forget a note",
             "Remove a note from your memory by its id (shown in brackets in your memory).",
             {"id": {"type": "string"}}, required=("id",), per_target=False, idempotent=True),
]
MEMORY_TOOLS = ("remember", "forget")
HUB_TOOLS_BY_NAME = {spec["name"]: spec for spec in HUB_TOOLS}


def spec_for(name):
    return mcp.TOOLS_BY_NAME.get(name) or HUB_TOOLS_BY_NAME.get(name)


def call_level(name, args):
    if name in HUB_TOOLS_BY_NAME:
        return HUB_TOOLS_BY_NAME[name]["level"]
    try:
        return mcp.required_level(name, args)
    except Exception:
        return mcp.TOOLS_BY_NAME[name]["level"]


def call_destructive(name, args):
    if name in HUB_TOOLS_BY_NAME:
        return HUB_TOOLS_BY_NAME[name]["annotations"]["destructiveHint"]
    try:
        return mcp.is_destructive(name, args)
    except Exception:
        return mcp.TOOLS_BY_NAME[name]["annotations"]["destructiveHint"]


def level_allowed(level, cap):
    return ACCESS_LEVELS.index(level) <= ACCESS_LEVELS.index(cap)


def lower_access(*levels):
    """The lowest of some access levels; None entries are ignored."""
    return min((level for level in levels if level is not None), key=ACCESS_LEVELS.index)


def lower_role(*roles):
    """The lowest of some console roles (an unknown one counts as viewer); None entries are ignored, and
    all None is None (no role cap)."""
    order = list(ROLE_ACCESS)
    known = [role for role in roles if role is not None]
    return min(known, key=lambda role: order.index(role) if role in order else -1) if known else None


def role_allows(role, needed):
    """Whether a console role may see or do what needs `needed`. A role of None is an in-process caller."""
    order = list(ROLE_ACCESS)
    return role is None or needed is None or role in order and order.index(role) >= order.index(needed)


def stricter_confirm(*policies):
    """The approval policy that asks about the most."""
    return min(policies, key=CONFIRM_POLICIES.index)


def call_digest(name, args):
    """Names one tool call's exact content: an approval is for this and nothing else."""
    text = json.dumps({"name": name, "arguments": args}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def changes_state(name, args):
    """Whether a call may change something: a server, the hub's settings or the agent's memory."""
    if spec_for(name) is None or not isinstance(args, dict):
        return False  # _gate refuses it
    return name in MEMORY_TOOLS or call_level(name, args) != "read"


def effective_scopes(values, grants=()):
    """What the hub agent may do with these settings, scope by scope, for the Hub page. `grants`: lines
    for standing grants other settings make (e.g. the routine clear's own access)."""
    playbooks = ("Recovery, BIOS, routine and fan playbooks always wait for a person's approval, whatever the "
                 "approval policy says.")
    if values.get("PROVIDER", "off") == "off":
        return [{"scope": "all", "title": "Off", "lines": ["The hub agent is off: no chats, health checks or "
                                                           "summaries call a model.", playbooks, *grants]}]
    access, policy = values.get("ACCESS", "read"), values.get("CONFIRM", "control")
    asks = {"control": "Asks a person before every change to a server.",
            "destructive": "Asks a person before power-offs, resets and other destructive actions; other changes "
                           "within the access above run without asking.",
            "never": "Runs server actions within the access above without asking."}[policy]
    chat = [f"Server tools up to access={access}, and never more than the person's role allows: operators up to "
            "control, admins up to full.",
            asks,
            "Always waits for an admin before changing the providers, keys, endpoint address, access or approval "
            "policy; only admins may change the agent's settings at all.",
            "Notes the agent saves after it has read any tool output in the conversation wait for a person.",
            "A person approves only what their role allows: operators approve control actions; full-access "
            "actions and settings changes need an admin.",
            f"Each message gets at most {values.get('MAX_STEPS', '16')} model turns, including turns after "
            "approvals."]
    minutes = values.get("WATCH_INTERVAL_MIN", "0")
    timer = [("Every " + minutes + " minutes" if minutes not in ("", "0") else "Only when started from this page")
             + ": read-only. It never changes a server, the settings or the memory, and records an alert when "
             "something needs a person."]
    events = [("Rewrites the Servers summary when a server's state changes"
               if values.get("SUMMARY_AUTO", "1") == "1" else "Writes the Servers summary only when asked")
              + "; summaries and console image checks are read-only.", playbooks, *grants]
    return [{"scope": "chat", "title": "Chat with a person", "lines": chat},
            {"scope": "timer", "title": "Health checks", "lines": timer},
            {"scope": "event", "title": "Event runs", "lines": events}]


class AgentError(Exception):
    pass


class AgentConflict(AgentError):
    """A stale or repeated request: the state it was made against has changed (HTTP 409)."""


class AgentForbidden(AgentError):
    """The person's console role is too low for this conversation (HTTP 403)."""


class ReplyIncomplete(AgentError):
    """A one-shot reply (read_image, ask) that the model stopped before finishing it."""


def incomplete_error(reason):
    if reason in ("max_output_tokens", "length", "max_tokens"):
        return ReplyIncomplete("the model ran out of output tokens before it finished its reply")
    return ReplyIncomplete(f"the model stopped before it finished its reply ({reason})")


# --- configuration ---------------------------------------------------------------

def parse_conf(text):
    values = {}
    for line in text.splitlines():
        if line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def normalize_base_url(url):
    """`192.168.1.50:11434` -> `http://192.168.1.50:11434/v1`; full URLs are kept."""
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise AgentError("endpoint must look like 192.168.1.50:11434 or http://host:port/v1")
    path = parts.path or "/v1"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))


def suggest_model(models, provider, role):
    """The model a role uses when none is picked: the listed id containing the role's hint word.

    Several matches (an alias and dated snapshots) -> the shortest id, which is the alias."""
    hint = MODEL_HINTS.get(provider, {}).get(role)
    if not hint:
        return ""
    matches = [model for model in models if model and hint in model.lower()]
    return min(matches, key=lambda model: (len(model), model)) if matches else ""


def key_values(values, provider, keys=None, override=""):
    """API_KEY and BASE_URL for `provider`: the role's own key, else the provider's active key, else its
    only saved key, else (for the chat provider) the settings' own API_KEY/BASE_URL from before key lists."""
    if keys is not None and provider in KEY_PROVIDERS:
        for key_id in (override, values.get("KEY_" + provider.upper(), "")):
            entry = keys.get(key_id)
            if entry and entry["provider"] == provider:
                return {"API_KEY": entry.get("secret", ""), "BASE_URL": entry.get("base_url", ""), "KEY_ID": entry["id"]}
        saved = keys.for_provider(provider)
        if saved:
            return {"API_KEY": saved[0].get("secret", ""), "BASE_URL": saved[0].get("base_url", ""),
                    "KEY_ID": saved[0]["id"]}
    if provider == values.get("PROVIDER"):
        return {"API_KEY": values.get("API_KEY", ""), "BASE_URL": values.get("BASE_URL", ""), "KEY_ID": ""}
    return {"API_KEY": "", "BASE_URL": "", "KEY_ID": ""}


def role_values(values, role, keys=None):
    """`values` as the provider for `role` should see them: PROVIDER, MODEL and the key are that role's.

    Roles: chat, watch (health checks) and screen (screen_read.py). A SCREEN_PROVIDER set on its own
    reads screens even while the chat agent is off."""
    chat_provider = values.get("PROVIDER", "off")
    if role == "screen":
        provider = values.get("SCREEN_PROVIDER") or chat_provider
        model = values.get("SCREEN_MODEL") or (
            "" if provider in MODEL_HINTS or provider != chat_provider else values.get("MODEL", ""))
        return dict(values, PROVIDER=provider, MODEL=model, ROLE="screen",
                    **key_values(values, provider, keys, values.get("SCREEN_KEY", "")))
    if role != "watch":
        provider, model, override = chat_provider, values.get("MODEL", ""), values.get("CHAT_KEY", "")
    else:
        provider = values.get("WATCH_PROVIDER") or chat_provider
        model = values.get("WATCH_MODEL") or (
            "" if provider in MODEL_HINTS or provider != chat_provider else values.get("MODEL", ""))
        override = values.get("WATCH_KEY", "")
    if chat_provider == "off":
        provider = "off"
    return dict(values, PROVIDER=provider, MODEL=model, ROLE="watch" if role == "watch" else "chat",
                **key_values(values, provider, keys, override))


# --- model catalog: which models to offer, newest per tier ---------------------------------------

DATE_SUFFIX = re.compile(r"[-_@](?:20\d{2}-\d{2}-\d{2}|20\d{6})$")
NOT_CHAT = ("embed", "tts", "whisper", "dall-e", "image", "moderation", "transcribe", "realtime", "audio",
            "search", "babbage", "davinci", "sora", "speech", "rerank")
# Chat models for a special purpose: offered only with "Show older models".
SPECIALIST = ("healthcare", "codex", "computer-use", "deep-research", "oss")
# Hosted providers name models by generation (gpt-6-*, claude-*-5-*): a tier whose newest model is from
# an older generation than the provider's newest has been replaced and is not offered by default.
GENERATIONAL = ("anthropic", "openai")


def model_tier(model_id):
    """(tier, version, dated, base id): gpt-6-sol-2026-11-01 -> ("sol", (6,), True, "gpt-6-sol");
    claude-opus-5-5 -> ("opus", (5, 5), False, ...); a model with no tier word is tier ""."""
    name = model_id.lower()
    base = DATE_SUFFIX.sub("", name)
    words, version = [], []
    for token in re.split(r"[-_.:/@]", base):
        number = re.fullmatch(r"(\d+)([a-z]?)", token)
        if number:
            version.append(int(number.group(1)))
        elif token and token not in ("gpt", "claude", "chatgpt", "latest"):
            words.append(token)
    return "-".join(words), tuple(version), base != name, base


def annotate_models(provider, info):
    """Rows for the Hub page's model lists, newest first. `latest` marks the newest chat model of each
    tier (a dated snapshot gives way to its undated alias) of the provider's newest generation, leaving
    out special-purpose models; the page hides the rest unless asked."""
    rows = []
    for entry in info:
        tier, version, dated, base = model_tier(entry["id"])
        rows.append({"provider": provider, "id": entry["id"], "created": entry.get("created") or 0,
                     "tier": tier, "version": version, "dated": dated, "base": base,
                     "chat": not any(word in entry["id"].lower() for word in NOT_CHAT), "latest": False})
    tiers = {}
    for row in rows:
        if row["chat"] and not any(word in row["tier"].split("-") for word in SPECIALIST):
            tiers.setdefault(row["tier"], []).append(row)
    newest = max((row["version"][0] for group in tiers.values() for row in group if row["version"]),
                 default=None)
    for group in tiers.values():
        best = max(group, key=lambda row: (row["version"], row["created"]))
        if provider in GENERATIONAL and (not best["version"] or best["version"][0] != newest):
            continue
        if best["dated"]:
            alias = next((row for row in group if row["id"].lower() == best["base"]), None)
            best = alias or best
        best["latest"] = True
    return [{key: value for key, value in row.items() if key not in ("version", "dated", "base")} for row in rows]


class AgentConfig:
    """agent.conf. Writes are serialized (one lock per file in this process) and atomic (a unique temporary
    file, then a rename). `REVISION` in the loaded values names the file's content: a save that passes the
    revision it was edited from is refused with AgentConflict when the file has changed since."""

    _locks = {}
    _locks_guard = threading.Lock()

    def __init__(self, path=None, keys_path=None):
        self.path = Path(path or os.environ.get("KVM_AGENT_CONF") or AGENT_CONF)
        self.keys = KeyStore(keys_path or os.environ.get("KVM_AGENT_KEYS") or self.path.with_name("agent-keys.json"))
        with self._locks_guard:
            self.lock = self._locks.setdefault(str(self.path.resolve()), threading.RLock())

    def migrate_keys(self):
        """Move a key saved in the settings themselves (before key lists) into the key list."""
        values = self.load()
        provider = values["PROVIDER"]
        if provider not in KEY_PROVIDERS or self.keys.for_provider(provider):
            return None
        if not values["API_KEY"] and not (provider == "local" and values["BASE_URL"]):
            return None
        entry = self.keys.add(provider, values["API_KEY"], "saved key", values["BASE_URL"])
        self.update({"KEY_" + provider.upper(): entry["id"], "CLEAR_API_KEY": "1", "BASE_URL": ""})
        return entry

    def load(self, writing=False):
        """The settings; the defaults if the file cannot be read. A writer gets AgentError instead, so that
        it never saves the defaults over settings it could not read."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            raw = b""
        except OSError as error:
            if writing:
                raise AgentError(f"could not read {self.path}, so nothing was changed: {error}") from error
            raw = b""
        values = dict(DEFAULTS)
        saved = parse_conf(raw.decode("utf-8", "replace"))
        values.update((key, value) for key, value in saved.items() if key != "REVISION")
        # Files written before OpenAI had its own entry (they have no WATCH_MODEL line) used
        # "openai" for a local OpenAI-compatible endpoint, which is "local" now.
        if saved and "WATCH_MODEL" not in saved and values["PROVIDER"] == "openai" and values["BASE_URL"]:
            values["PROVIDER"] = "local"
        values["REVISION"] = hashlib.sha256(raw).hexdigest()[:16]
        return values

    def public(self, values=None):
        values = values or self.load()
        shown = {key: value for key, value in values.items() if key != "API_KEY"}
        key = values.get("API_KEY", "")
        shown["API_KEY_SET"] = bool(key)
        shown["API_KEY_HINT"] = ("…" + key[-4:]) if len(key) > 8 else ""
        shown["MODEL_EFFECTIVE"] = values.get("MODEL") or DEFAULT_MODELS.get(values.get("PROVIDER"), "")
        shown["keys"] = self.keys.list()
        return shown

    def update(self, changes, revision=None):
        """Apply `changes` to the saved settings. With `revision` (from load()), refuse with AgentConflict
        if the file has changed since; without, the changes are applied to whatever is saved now."""
        with self.lock:
            values = self.load(writing=True)
            saved = dict(values)
            if revision is not None and str(revision) != values["REVISION"]:
                raise AgentConflict("the hub agent's settings were changed elsewhere since you loaded them; "
                                    "reload them and save again")
            clear_api_key = False
            for key, value in changes.items():
                key = key.upper()
                if key == "CLEAR_API_KEY":
                    clear_api_key = str(value).strip().lower() in ("1", "true", "yes", "on")
                    continue
                if key not in DEFAULTS:
                    raise AgentError(f"unknown setting {key}")
                value = str(value).strip()
                if "\n" in value or "\r" in value:
                    raise AgentError(f"{key} must be one line")
                if key == "API_KEY" and value == "":
                    continue  # empty means "keep the saved key"; CLEAR_API_KEY removes it
                values[key] = value
            if clear_api_key:
                values["API_KEY"] = ""
            self.validate(values, saved)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            text = "# Hosted agent settings (kvm-hub). Edited from the console's Hub page.\n" + "".join(
                f"{key}={values[key]}\n" for key in DEFAULTS)
            fd, temp = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w") as handle:  # mkstemp makes it 0600
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            except BaseException:
                try:
                    os.unlink(temp)
                except OSError:
                    pass
                raise
            values["REVISION"] = hashlib.sha256(text.encode()).hexdigest()[:16]
            return values

    def validate(self, values, saved=None):
        checks = {"PROVIDER": PROVIDERS, "WATCH_PROVIDER": ("",) + PROVIDERS[1:], "SCREEN_PROVIDER": ("",) + PROVIDERS,
                  "ACCESS": ACCESS_LEVELS, "CONFIRM": CONFIRM_POLICIES, "EFFORT": EFFORTS}
        for key, allowed in checks.items():
            if values[key] not in allowed:
                raise AgentError(f"{key} must be one of {', '.join(allowed)}")
        for key, low, high in (("MAX_STEPS", 1, 64), ("WATCH_INTERVAL_MIN", 0, 1440),
                               ("SCREEN_MAX_PER_HOUR", 0, 600), ("SCREEN_MIN_INTERVAL_S", 0, 3600),
                               ("HW_MAX_PER_HOUR", 0, 120)):
            if not (values[key].isascii() and values[key].isdigit()) or not low <= int(values[key]) <= high:
                raise AgentError(f"{key} must be a whole number from {low} to {high}")
        for key in ("SUMMARY_AUTO", "HW_LOOKUP_AUTO"):
            if values[key] not in ("0", "1"):
                raise AgentError(f"{key} must be 0 or 1")
        if values["PROVIDER"] in ("openai", "local"):
            normalize_base_url(values["BASE_URL"])
        if values["PROVIDER"] == "local" and not values["BASE_URL"] and not self.keys.for_provider("local"):
            raise AgentError("a local endpoint needs BASE_URL, e.g. 192.168.1.50:11434")
        for setting in ("KEY_ANTHROPIC", "KEY_OPENAI", "KEY_LOCAL", "CHAT_KEY", "WATCH_KEY", "SCREEN_KEY"):
            if values[setting]:
                entry = self.keys.get(values[setting])
                # A saved setting whose key is gone is ignored at run time (key_values); it must not block
                # other saves, such as turning the agent off.
                if entry is None and saved and values[setting] == saved.get(setting):
                    continue
                wanted = setting[4:].lower() if setting.startswith("KEY_") else None
                if entry is None or wanted and entry["provider"] != wanted:
                    raise AgentError(f"{setting} names no saved {wanted or ''} key".replace("  ", " "))


# --- providers -----------------------------------------------------------------------

class Reply:
    def __init__(self, history, text, calls, stop):
        self.history = history      # provider-native assistant message(s) to append, unchanged
        self.text = text
        self.calls = calls          # [(id, name, input dict or None if unparsable)]
        self.stop = stop


def tool_specs(access):
    """The tools the agent may see: everything its access level could ever run."""
    cap = ACCESS_LEVELS.index(access)
    return [spec for spec in mcp.TOOLS + HUB_TOOLS if ACCESS_LEVELS.index(spec["level"]) <= cap]


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, config, client=None):
        self.model = config.get("MODEL") or DEFAULT_MODELS["anthropic"]
        self.effort = config.get("EFFORT", "medium")
        if client is None:
            try:
                import anthropic
            except ImportError as error:
                raise AgentError("the anthropic package is not installed on the hub; re-run install.sh "
                                 "(it creates /var/lib/kvm/hub-venv) or pip install anthropic") from error
            if not config.get("API_KEY"):
                raise AgentError("no Anthropic API key saved; add one on the Hub page")
            client = anthropic.Anthropic(api_key=config["API_KEY"], base_url=config.get("BASE_URL") or None)
        self.client = client

    def tools(self, specs):
        return [{"name": spec["name"], "description": spec["description"], "input_schema": spec["inputSchema"],
                 "eager_input_streaming": True} for spec in specs]

    def complete(self, system, messages, tools):
        params = {"model": self.model, "max_tokens": 64000, "system": system, "messages": messages,
                  "tools": tools, "cache_control": {"type": "ephemeral"}}
        if self.effort != "off":
            params["output_config"] = {"effort": self.effort}
        if self.model in FALLBACK_MODELS:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        with self.client.beta.messages.stream(**params) as stream:
            message = stream.get_final_message()
        text = "\n".join(block.text for block in message.content if block.type == "text").strip()
        calls = [(block.id, block.name, block.input if isinstance(block.input, dict) else None)
                 for block in message.content if block.type == "tool_use"]
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            text = (text + "\n" if text else "") + "(The model declined this request" + \
                (f": {details.category}" if details is not None and getattr(details, "category", None) else "") + ")"
        return Reply([{"role": "assistant", "content": message.content}], text, calls, message.stop_reason)

    def user(self, text):
        return {"role": "user", "content": text}

    def image_user(self, text, image, mime):
        return {"role": "user", "content": [
            {"type": "text", "text": text},
            {"type": "image", "source": {"type": "base64", "media_type": mime,
                                         "data": base64.b64encode(image).decode("ascii")}}]}

    def read_image(self, system, prompt, image, mime, max_tokens=1500):
        """One image and a question, no tools, a small output budget: the reply's text (screen_read.py)."""
        message = self.client.messages.create(model=self.model, max_tokens=max_tokens, system=system,
                                              messages=[self.image_user(prompt, image, mime)])
        if getattr(message, "stop_reason", None) == "refusal":
            raise AgentError("the model declined to read this screen")
        if getattr(message, "stop_reason", None) == "max_tokens":
            raise incomplete_error("max_tokens")
        return "".join(block.text for block in message.content if getattr(block, "type", "") == "text")

    def ask(self, system, prompt, max_tokens=1200):
        """One text question, no tools, a small output budget: the reply's text (hardware_profile.py)."""
        message = self.client.messages.create(model=self.model, max_tokens=max_tokens, system=system,
                                              messages=[self.user(prompt)])
        if getattr(message, "stop_reason", None) == "refusal":
            raise AgentError("the model declined to answer")
        if getattr(message, "stop_reason", None) == "max_tokens":
            raise incomplete_error("max_tokens")
        return "".join(block.text for block in message.content if getattr(block, "type", "") == "text")

    def tool_results(self, results):
        blocks = []
        for result in results:
            content = [{"type": "text", "text": result["text"]}]
            for image in result.get("images", []):
                content.append({"type": "image", "source": {"type": "base64", "media_type": image["mimeType"],
                                                            "data": image["data"]}})
            blocks.append({"type": "tool_result", "tool_use_id": result["id"], "content": content,
                           "is_error": result["error"]})
        return [{"role": "user", "content": blocks}]

    def list_model_info(self):
        info = []
        for model in self.client.models.list():
            created = getattr(model, "created_at", None)
            info.append({"id": model.id, "created": created.timestamp() if hasattr(created, "timestamp") else 0})
        return info

    def list_models(self):
        return [entry["id"] for entry in self.list_model_info()]


# EFFORT setting -> OpenAI reasoning effort ("off" sends none and leaves the model's default).
OPENAI_EFFORTS = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "xhigh"}
# One-shot questions (read_image, ask). OpenAI counts a reasoning model's reasoning in max_output_tokens,
# so the request gets this much room on top of the answer's own budget, and low effort: reading a screen
# or naming a board needs little thought. EFFORT "off" still sends no reasoning setting.
ONE_SHOT_REASONING_TOKENS = 8000
ONE_SHOT_EFFORT = "low"


class OpenAICompatProvider:
    """OpenAI (name "openai") through its Responses API, which takes function tools together with
    reasoning (Chat Completions refuses that for current models), or any server on this network that
    speaks Chat Completions with function calling (name "local": Ollama, llama.cpp, vLLM, LM Studio)."""

    def __init__(self, config, opener=None):
        self.name = "openai" if config.get("PROVIDER") == "openai" else "local"
        self.base = normalize_base_url(config.get("BASE_URL")) or (OPENAI_URL if self.name == "openai" else "")
        self.key = config.get("API_KEY", "")
        if self.name == "openai" and not self.key:
            raise AgentError("no OpenAI API key saved; add one on the Hub page")
        self.model = config.get("MODEL") or ""
        self.role = config.get("ROLE", "chat")
        self.vision = self.name == "openai"  # OpenAI's models take screenshots; local ones may not
        self.responses = self.name == "openai"
        self.effort = OPENAI_EFFORTS.get(config.get("EFFORT", "medium"))
        self.opener = opener or urllib.request.urlopen

    def _request(self, path, body=None, timeout=600):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers=headers,
                                         method="POST" if data else "GET")
        try:
            with self.opener(request, timeout=timeout) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            detail = error.read()[:300].decode(errors="replace")
            raise AgentError(f"{self.base}{path} answered HTTP {error.code}: {detail}") from error
        except (urllib.error.URLError, OSError) as error:
            raise AgentError(f"cannot reach {self.base}: {getattr(error, 'reason', error)}") from error
        except ValueError as error:
            raise AgentError(f"{self.base}{path} did not return JSON") from error

    def list_model_info(self):
        """[{id, created}], newest release first where the server says when each was created."""
        entries = [{"id": entry["id"], "created": entry["created"] if isinstance(entry.get("created"), (int, float))
                    else 0} for entry in self._request("/models", timeout=15).get("data", [])
                   if isinstance(entry, dict) and entry.get("id")]
        # Stable sort: models without a date go after dated ones, in the server's own order.
        entries.sort(key=lambda entry: -entry["created"])
        return entries

    def list_models(self):
        return [entry["id"] for entry in self.list_model_info()]

    def tools(self, specs):
        if self.responses:
            return [{"type": "function", "name": spec["name"], "description": spec["description"],
                     "parameters": spec["inputSchema"]} for spec in specs]
        return [{"type": "function", "function": {"name": spec["name"], "description": spec["description"],
                                                  "parameters": spec["inputSchema"]}} for spec in specs]

    def _pick_model(self):
        models = self.list_models()
        if not models:
            raise AgentError(f"{self.base} lists no models; pick one on the Hub page")
        self.model = suggest_model(models, self.name, self.role)
        if not self.model and self.name in MODEL_HINTS:
            raise AgentError(f"no {MODEL_HINTS[self.name][self.role]!r} model is listed for this key; "
                             "pick the model on the Hub page")
        self.model = self.model or models[0]

    def complete(self, system, messages, tools):
        if not self.model:
            self._pick_model()
        if self.responses:
            return self._complete_responses(system, messages, tools)
        body = {"model": self.model, "messages": [{"role": "system", "content": system}, *messages],
                "tools": tools, "tool_choice": "auto", "stream": False}
        data = self._request("/chat/completions", body)
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as error:
            raise AgentError(f"unexpected reply from {self.base}: {str(data)[:200]}") from error
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments") or "{}"
            try:
                parsed = arguments if isinstance(arguments, dict) else json.loads(arguments)
            except ValueError:
                parsed = None
            calls.append((call.get("id") or f"call_{uuid.uuid4().hex[:8]}", function.get("name"), parsed))
        history = {"role": "assistant", "content": message.get("content") or ""}
        if message.get("tool_calls"):
            history["tool_calls"] = [dict(call, id=call_id) for call, (call_id, _, _) in
                                     zip(message["tool_calls"], calls)]
        return Reply([history], (message.get("content") or "").strip(), calls, choice.get("finish_reason"))

    def _complete_responses(self, system, items, tools):
        # Stateless: nothing is stored at OpenAI; reasoning comes back encrypted and is replayed with
        # the rest of the output so the model keeps its reasoning across tool calls.
        body = {"model": self.model, "instructions": system, "input": items, "tools": tools,
                "tool_choice": "auto", "store": False, "include": ["reasoning.encrypted_content"]}
        if self.effort:
            body["reasoning"] = {"effort": self.effort}
        data = self._request("/responses", body)
        output = data.get("output") if isinstance(data, dict) else None
        if not isinstance(output, list):
            raise AgentError(f"unexpected reply from {self.base}: {str(data)[:200]}")
        texts, calls, refused = [], [], False
        for item in output:
            kind = item.get("type")
            if kind == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "output_text":
                        texts.append(part.get("text") or "")
                    elif part.get("type") == "refusal":
                        texts.append(f"(The model declined this request: {part.get('refusal', '')})")
                        refused = True
            elif kind == "function_call":
                arguments = item.get("arguments") or "{}"
                try:
                    parsed = arguments if isinstance(arguments, dict) else json.loads(arguments)
                except ValueError:
                    parsed = None
                calls.append((item.get("call_id") or f"call_{uuid.uuid4().hex[:8]}", item.get("name"), parsed))
        incomplete = (data.get("incomplete_details") or {}).get("reason")
        stop = "refusal" if refused else "length" if incomplete == "max_output_tokens" else data.get("status")
        return Reply(list(output), "\n".join(t for t in texts if t).strip(), calls, stop)

    def user(self, text):
        return {"role": "user", "content": text}

    def image_user(self, text, image, mime):
        encoded = f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"
        if self.responses:
            content = [{"type": "input_text", "text": text},
                       {"type": "input_image", "image_url": encoded}]
        else:
            content = [{"type": "text", "text": text},
                       {"type": "image_url", "image_url": {"url": encoded}}]
        return {"role": "user", "content": content}

    def _one_shot(self, system, item, max_tokens, declined):
        """One user message, no tools: the reply's text. A reply the model did not finish raises
        ReplyIncomplete, so callers can say so instead of failing to parse a cut-off answer."""
        if not self.model:
            self._pick_model()
        if self.responses:
            body = {"model": self.model, "instructions": system, "input": [item], "store": False,
                    "max_output_tokens": max_tokens + ONE_SHOT_REASONING_TOKENS}
            if self.effort:
                body["reasoning"] = {"effort": ONE_SHOT_EFFORT}
            try:
                data = self._request("/responses", body, timeout=120)
            except AgentError as error:
                # A model without reasoning (a SCREEN_MODEL like gpt-4.1) refuses the setting with HTTP 400,
                # which costs nothing: ask once more without it.
                if "reasoning" not in body or "HTTP 400" not in str(error) or "reasoning" not in str(error):
                    raise
                del body["reasoning"]
                data = self._request("/responses", body, timeout=120)
            output = data.get("output") if isinstance(data, dict) else None
            if not isinstance(output, list):
                raise AgentError(f"unexpected reply from {self.base}: {str(data)[:200]}")
            texts = []
            for entry in output:
                for part in (entry.get("content") or []) if isinstance(entry, dict) else []:
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        texts.append(part.get("text") or "")
                    elif isinstance(part, dict) and part.get("type") == "refusal":
                        raise AgentError(declined)
            if data.get("status") == "incomplete":
                raise incomplete_error((data.get("incomplete_details") or {}).get("reason") or "incomplete")
            return "".join(texts)
        body = {"model": self.model, "messages": [{"role": "system", "content": system}, item],
                "max_tokens": max_tokens, "stream": False}
        data = self._request("/chat/completions", body, timeout=120)
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content")
        except (KeyError, IndexError, TypeError, AttributeError) as error:
            raise AgentError(f"unexpected reply from {self.base}: {str(data)[:200]}") from error
        if choice.get("finish_reason") == "length":
            raise incomplete_error("length")
        if isinstance(content, list):  # some servers answer in parts
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return content if isinstance(content, str) else ""

    def read_image(self, system, prompt, image, mime, max_tokens=1500):
        """One image and a question, no tools, a small output budget: the reply's text (screen_read.py)."""
        return self._one_shot(system, self.image_user(prompt, image, mime), max_tokens,
                              "the model declined to read this screen")

    def ask(self, system, prompt, max_tokens=1200):
        """One text question, no tools, a small output budget: the reply's text (hardware_profile.py)."""
        return self._one_shot(system, self.user(prompt), max_tokens, "the model declined to answer")

    def tool_results(self, results):
        if self.responses:
            items, pictures = [], []
            for result in results:
                text = result["text"]
                if result.get("images"):
                    text += f"\n({len(result['images'])} image(s) attached in the next message)"
                    pictures += [{"type": "input_image", "image_url": f"data:{image['mimeType']};base64,{image['data']}"}
                                 for image in result["images"]]
                items.append({"type": "function_call_output", "call_id": result["id"], "output": text})
            if pictures:
                items.append({"role": "user", "content": [{"type": "input_text",
                                                           "text": "Images from the tool calls above:"}, *pictures]})
            return items
        messages, pictures = [], []
        for result in results:
            text = result["text"]
            if result.get("images"):
                if self.vision:
                    text += f"\n({len(result['images'])} image(s) attached in the next message)"
                    pictures += [{"type": "image_url", "image_url": {
                        "url": f"data:{image['mimeType']};base64,{image['data']}"}} for image in result["images"]]
                else:
                    text += f"\n({len(result['images'])} image(s) captured; this model endpoint cannot view images)"
            messages.append({"role": "tool", "tool_call_id": result["id"], "content": text})
        if pictures:
            # Tool messages carry text only; images follow as a user message after all of them.
            messages.append({"role": "user", "content": [{"type": "text", "text": "Images from the tool calls above:"},
                                                         *pictures]})
        return messages


def make_provider(config, anthropic_client=None, opener=None):
    provider = config.get("PROVIDER", "off")
    if provider == "anthropic":
        return AnthropicProvider(config, client=anthropic_client)
    if provider in ("openai", "local"):
        return OpenAICompatProvider(config, opener=opener)
    raise AgentError("the hosted agent is off; pick a model provider on the Hub page")


def sdk_available():
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


# --- conversations --------------------------------------------------------------------

class Conversation:
    # What conversations.json keeps: plain fields only. The provider (it holds the API key), the model's
    # own message history and the pending tool calls stay in memory; a restored conversation rebuilds its
    # provider when a person replies and hands the model `log` as text instead.
    SAVED = ("id", "kind", "started_as", "provider_name", "model", "access", "events", "created", "updated",
             "result_text", "role", "user", "log", "busy", "awaiting", "tool_output_seen")
    SAVED_LOG_CHARS = 40000  # as much of the record as a restored conversation hands the model

    def __init__(self, kind, provider, model, access):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.provider_name = provider
        self.model = model
        self.access = access
        self.provider = None      # set by whoever starts it; None after a restart until a person replies
        self.messages = []
        self.events = []
        # {"calls": [...], "results": [...], "duplicates": {provider call ids used twice},
        #  "decisions": {proposal id: (approved, user, digest)}}
        self.pending = None
        self.awaiting = None      # the proposal waiting for a person: its server-issued id and digest, the call
        self.busy = False
        self.created = self.updated = time.time()
        self.lock = threading.Lock()
        self.result_text = ""
        self.role = None          # console role of the person who last wrote (admin, operator)
        self.user = None          # and their name
        self.started_as = kind    # watch and summary runs become chats when a person replies
        self.log = []             # plain-text record, handed to the chat model when a run becomes a chat
        # The model has read tool output somewhere in this conversation's history. Memory consent covers
        # the whole conversation, not one turn: output from an earlier turn stays in the model's context,
        # so once it has read any, every note it makes waits for a person. A run the hub started on its own
        # carries server data too (in its prompt or its picture), so replying to one counts. Saved, because
        # the trimmed log may no longer show it.
        self.tool_output_seen = False
        # The current job (see TOOL_CALLS_PER_TURN): the settings it started with and what is left of its
        # budget. Approvals resume it; only a person's new message starts another.
        self.job = None
        # Returns the console role the person who wrote last has now (None once their session has ended);
        # checked before every call that changes something. Not saved.
        self.actor = None

    def event(self, kind, **fields):
        self.events.append({"type": kind, "time": time.time(), **fields})
        self.updated = time.time()

    def needs_role(self):
        """The least console role that may see this conversation, or None for any: the highest that a tool
        it has run needs (TOOL_ROLES). Read from the events, which are kept whole across restarts."""
        roles = [TOOL_ROLES[event["name"]] for event in list(self.events)
                 if event.get("type") == "tool" and event.get("ok") and event.get("name") in TOOL_ROLES]
        return max(roles, key=list(ROLE_ACCESS).index) if roles else None

    def check_role(self, role):
        needed = self.needs_role()
        if not role_allows(role, needed):
            raise AgentForbidden(f"this conversation read data that needs the {needed} role")

    def public(self, role=None):
        """The conversation as a browser gets it. Below needs_role() nothing said in it is sent: the replies,
        the approval card and the person's own words can all repeat what was read."""
        title = next((e.get("text") for e in self.events
                      if e.get("type") == "user" and isinstance(e.get("text"), str)), "")[:80]
        events, awaiting = self.events, self.awaiting
        needed = self.needs_role()
        if not role_allows(role, needed):
            title = f"Hidden: needs the {needed} role"
            events = [{"type": "error", "time": self.updated, "text": "This conversation read data that only "
                       f"the {needed} role may see, so its contents are hidden from your role."}]
            awaiting = None
        return {"id": self.id, "kind": self.kind, "started_as": self.started_as, "provider": self.provider_name,
                "model": self.model, "access": self.access, "title": title, "busy": self.busy, "awaiting": awaiting,
                "events": events, "created": self.created, "updated": self.updated}

    def saved(self):
        """A copy for conversations.json. Screenshots are left out (they would make every save rewrite
        megabytes), and the log keeps only its last SAVED_LOG_CHARS characters."""
        log, size = [], 0
        for line in reversed(list(self.log)):
            size += len(line) + 1
            if size > self.SAVED_LOG_CHARS and log:
                break
            log.append(line)
        events = [dict(event, images=[]) if event.get("images") else event for event in list(self.events)]
        record = {name: getattr(self, name) for name in self.SAVED}
        record.update(events=events, log=log[::-1])
        return record

    @classmethod
    def restore(cls, record):
        """A conversation from conversations.json, after a restart: nothing of it is still running."""
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]:
            raise ValueError("not a saved conversation")
        conversation = cls(str(record.get("kind") or "chat"), str(record.get("provider_name") or ""),
                           str(record.get("model") or ""), str(record.get("access") or "read"))
        if conversation.access not in ACCESS_LEVELS:
            conversation.access = "read"
        conversation.id = record["id"]
        conversation.started_as = str(record.get("started_as") or conversation.kind)
        conversation.events = [
            event for event in record.get("events") or []
            if isinstance(event, dict) and isinstance(event.get("type"), str)
            and (event["type"] not in ("user", "assistant", "error") or isinstance(event.get("text"), str))]
        conversation.log = [str(line) for line in record.get("log") or []]
        conversation.result_text = str(record.get("result_text") or "")
        conversation.role = record.get("role") if isinstance(record.get("role"), str) else None
        conversation.user = record.get("user") if isinstance(record.get("user"), str) else None
        # Saved before this was recorded: the log may have lost its tool lines, so assume it read some.
        conversation.tool_output_seen = record.get("tool_output_seen") is not False
        conversation.created = float(record.get("created") or time.time())
        conversation.updated = float(record.get("updated") or conversation.created)
        if record.get("awaiting"):
            # The run that asked is gone, and its tool calls with it: approving now could not resume it.
            awaiting = record["awaiting"] if isinstance(record["awaiting"], dict) else {}
            name = awaiting.get("title") or awaiting.get("name") or ""
            conversation.event("error", text=f"The hub restarted while this was waiting for approval"
                               f"{' of ' + str(name) if name else ''}, so that action was not run. "
                               "Ask again if it is still needed.")
        elif record.get("busy"):
            conversation.event("error", text="The hub restarted while the agent was working on this, so it "
                               "stopped. Ask again if you still need an answer.")
        return conversation


# What the model is sent of a long conversation: the newest screenshots, older tool output cut short,
# and, past a total size, the oldest exchanges dropped at a person's message.
KEEP_IMAGES = 2                 # messages with images that keep them
KEEP_RECENT = 8                 # newest messages whose tool output is sent whole
OLD_RESULT_CHARS = 2000         # older tool output is cut to this
HISTORY_BUDGET = 400000         # characters (as JSON) of model history before old turns are dropped
IMAGE_DROPPED = "(screenshot no longer kept in this conversation; take a new one if needed)"
TRIMMED = " …(trimmed from history)"
HISTORY_DROPPED = "(Earlier turns of this conversation were dropped to keep it short.)\n"


def _trim_text(text):
    if isinstance(text, str) and len(text) > OLD_RESULT_CHARS and not text.endswith(TRIMMED):
        return text[:OLD_RESULT_CHARS] + TRIMMED
    return text


def _compact_block(block, drop_images, trim):
    """One content block or message of any provider's format, with images and long output cut."""
    if isinstance(block, list):
        return [_compact_block(item, drop_images, trim) for item in block]
    if not isinstance(block, dict):
        return block
    kind = block.get("type")
    if drop_images and kind in ("image", "image_url"):
        return {"type": "text", "text": IMAGE_DROPPED}
    if drop_images and kind == "input_image":
        return {"type": "input_text", "text": IMAGE_DROPPED}
    block = dict(block)
    if kind == "tool_result" and isinstance(block.get("content"), list):
        block["content"] = _compact_block(block["content"], drop_images, trim)
    elif trim and kind == "text" and "text" in block:
        block["text"] = _trim_text(block["text"])
    elif trim and kind == "function_call_output":
        block["output"] = _trim_text(block.get("output"))
    elif block.get("role") == "tool":
        block["content"] = _trim_text(block.get("content")) if trim else block.get("content")
    elif block.get("role") == "user" and isinstance(block.get("content"), list):
        block["content"] = _compact_block(block["content"], drop_images, trim)
    return block


def _has_image(node):
    if isinstance(node, list):
        return any(_has_image(item) for item in node)
    if not isinstance(node, dict):
        return False
    return node.get("type") in ("image", "image_url", "input_image") or _has_image(node.get("content"))


def _image_chars(node):
    if isinstance(node, list):
        return sum(_image_chars(item) for item in node)
    if not isinstance(node, dict):
        return 0
    kind = node.get("type")
    if kind == "image":
        return len(str((node.get("source") or {}).get("data", "")))
    if kind in ("image_url", "input_image"):
        return len(json.dumps(node.get("image_url"), default=str))
    return _image_chars(node.get("content"))


def compact_history(messages):
    """The model history to send: only the newest KEEP_IMAGES messages with images keep them, tool
    output older than the newest KEEP_RECENT messages is cut to OLD_RESULT_CHARS, and while the whole
    is over HISTORY_BUDGET the oldest turns are dropped up to a person's message (so tool calls and
    their results stay paired). Assistant messages are never changed."""
    out, images = [], 0
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        has_image = _has_image(message)
        if has_image:
            images += 1
        if isinstance(message, dict) and (message.get("role") in ("user", "tool")
                                          or message.get("type") == "function_call_output"):
            message = _compact_block(message, has_image and images > KEEP_IMAGES,
                                     len(messages) - index > KEEP_RECENT)
        out.append(message)
    out.reverse()
    # The kept screenshots are not counted: they are few, and would otherwise cost every older turn.
    while len(json.dumps(out, default=str)) - _image_chars(out) > HISTORY_BUDGET:
        cut = next((i for i in range(1, len(out)) if isinstance(out[i], dict) and out[i].get("role") == "user"
                    and isinstance(out[i].get("content"), str)), None)
        if cut is None:
            break
        out = out[cut:]
        if not out[0]["content"].startswith(HISTORY_DROPPED):
            out[0] = dict(out[0], content=HISTORY_DROPPED + out[0]["content"])
    return out


def watch_status(text, errors):
    """alert, error, ok or unclear for a health check's final reply. Only a first line of OK (alone or
    followed by punctuation or a space, e.g. "OK - all healthy") is ok; "Okay..." is not, and a run that
    hit an error is never ok."""
    first = text.strip().splitlines()[0].strip().strip("*_#` ") if text.strip() else ""
    if re.match(r"ALERT\b", first, re.IGNORECASE):
        return "alert"
    if errors:
        return "error"
    if re.fullmatch(r"OK(?:[^\w].*)?", first):
        return "ok"
    return "unclear"


def summarize(structured, limit=300):
    text = json.dumps(structured, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


class AgentHost:
    MAX_CONVERSATIONS = 40
    MAX_UNATTENDED = 10  # of those, health check and summary runs nobody has replied to

    def __init__(self, hub, config=None, state_dir=None, provider_factory=None):
        self.hub = hub
        self.config = config or AgentConfig()
        self.state_dir = Path(state_dir or os.environ.get("KVM_AGENT_STATE") or STATE_DIR)
        self.provider_factory = provider_factory or make_provider
        self.memory = Memory(self.state_dir / "memory.json")
        try:
            self.config.migrate_keys()
        except (AgentError, KeyStoreError, OSError):
            pass
        self.lock = threading.Lock()
        self._save_lock = threading.Lock()  # one writer of conversations.json at a time
        self.conversations = self._load_conversations()
        # Conversation id -> what runs once a person decides a playbook's proposal (open_proposal).
        self.proposals = {}
        self.watch_state = {"last_run": None, "last_result": None, "next_run": None}
        self._stop = threading.Event()
        self._watch_running = threading.Lock()  # one health check at a time

    # Public API (called from HTTP handlers) ---------------------------------------

    def list(self, role=None):
        with self.lock:
            items = sorted(self.conversations.values(), key=lambda c: c.updated, reverse=True)
        return [{key: value for key, value in c.public(role).items() if key != "events"} for c in items]

    def get(self, conversation_id):
        conversation = self.conversations.get(conversation_id)
        if conversation is None:
            raise AgentError(f"no such conversation (the hub keeps the last {self.MAX_CONVERSATIONS})")
        return conversation

    def chat(self, text, conversation_id=None, user="console", wait=False, kind="chat", role=None, actor=None):
        """A person's message. `role` is their console role now; `actor`, if given, returns their role
        at any later moment (None once their session has ended), and is asked before each change."""
        text = (text or "").strip()
        if not text:
            raise AgentError("say something")
        values = self.config.load()
        if conversation_id:
            conversation = self.get(conversation_id)
        else:
            provider = self.provider_factory(role_values(values, "chat", self.config.keys))
            conversation = Conversation(kind, provider.name, getattr(provider, "model", ""), values["ACCESS"])
            conversation.provider = provider
            self._remember(conversation)
        with conversation.lock:
            conversation.check_role(role)
            if conversation.busy:
                raise AgentError("the agent is still working on this conversation")
            if conversation.awaiting:
                raise AgentError("approve or decline the pending action first")
            model_text = text
            if conversation.kind != "chat" or conversation.provider is None:
                model_text = self._continue_as_chat(conversation, values) + text
                # The record handed over includes the earlier tool output, and an unattended run's data.
                conversation.tool_output_seen = (conversation.tool_output_seen or conversation.started_as != "chat"
                                                 or any(line.startswith("Tool ") for line in conversation.log))
            conversation.busy = True
            conversation.role = role
            conversation.user = user
            conversation.actor = actor
            conversation.job = self._new_job(values)
            conversation.event("user", text=text, user=user)
            conversation.log.append(f"Person ({user}): {text}")
            conversation.messages.append(conversation.provider.user(model_text))
        self._save_conversations()
        return self._start(conversation, values, wait)

    def _continue_as_chat(self, conversation, values):
        """A person replied to a health check or summary run: carry on with the chat model and the
        agent's normal access. The run's model (often a smaller one) and its reasoning do not carry over,
        so the chat model gets the run's record as text. Returns the preamble for the person's message.

        A chat restored after a hub restart takes the same path: its model history was not kept."""
        provider = self.provider_factory(role_values(values, "chat", self.config.keys))
        record = "\n".join(conversation.log)
        if len(record) > 40000:
            record = "…" + record[-40000:]
        if conversation.kind == "chat":
            conversation.provider = provider
            conversation.provider_name = provider.name
            conversation.model = getattr(provider, "model", "") or conversation.model
            conversation.access = values["ACCESS"]
            conversation.messages = []
            return (f"This conversation began before the hub restarted. Its record so far:\n\n{record}\n\n"
                    "The person continues:\n")
        label = {"watch": "a health check", "summary": "the Servers summary",
                 "recovery": "a hung-host recovery proposal", "bios": "a BIOS plan proposal",
                 "routine": "a routine event-log proposal",
                 "thermal": "a fan tuning proposal",
                 "experiment": "an experiment step proposal"}.get(conversation.kind, "a run")
        activity = "ran" if conversation.kind in ("watch", "summary") else "created"
        access_note = ", read-only" if conversation.kind in ("watch", "summary") else ""
        conversation.kind = "chat"
        conversation.provider = provider
        conversation.provider_name = provider.name
        conversation.model = getattr(provider, "model", "") or conversation.model
        conversation.access = values["ACCESS"]
        conversation.messages = []
        return (f"Earlier in this conversation the hub {activity} {label} on its own{access_note}. Its record:\n\n"
                f"{record}\n\nA person now replies to it:\n")

    def decide(self, conversation_id, approve, user="console", wait=False, role=None, proposal=None, digest=None):
        """A person's decision on the proposal waiting in a conversation. `approve` must be True or False.
        `proposal` and `digest` name the card the person saw (the Hub API requires them): a decision for
        any other proposal, or a second one for the same, is refused with AgentConflict. In-process
        callers may leave them out to decide whatever is waiting."""
        if not isinstance(approve, bool):
            raise AgentError("approve must be true or false")
        conversation = self.get(conversation_id)
        with conversation.lock:
            conversation.check_role(role)
            awaiting = conversation.awaiting
            if not awaiting:
                raise AgentConflict("nothing is waiting for approval: it was decided already or withdrawn")
            if (proposal, digest) != (None, None) and (proposal != awaiting["id"] or digest != awaiting["digest"]):
                raise AgentConflict("that approval request is out of date; reload the conversation and decide "
                                    "the one it shows now")
            if approve and awaiting["name"] == "change_hub_settings" and role not in (None, "admin"):
                raise AgentError("only an admin can approve changes to the hub agent's settings")
            level = awaiting.get("level") or "full"
            if approve and role is not None and not level_allowed(level, ROLE_ACCESS.get(role, "read")):
                raise AgentError(f"this action needs access={level}; only an admin can approve it")
            conversation.pending["decisions"][awaiting["id"]] = (approve, user, awaiting["digest"])
            conversation.event("approved" if approve else "declined", name=awaiting["name"], user=user)
            self.hub.audit({"tool": "agent_approval", "actor": user, "ok": True,
                            "arguments": {"call": awaiting["name"], "approve": approve,
                                          "conversation": conversation.id, "proposal": awaiting["id"]}})
            conversation.awaiting = None
            conversation.busy = True
        self._save_conversations()
        handler = self.proposals.pop(conversation.id, None)
        if handler is not None:
            return self._decide_proposal(conversation, handler, approve, user, wait)
        # The run resumes the job it paused: the settings it started with (each call is also checked
        # against the current ones) and what is left of its budget.
        values = conversation.job["values"] if conversation.job else self.config.load()
        return self._start(conversation, values, wait)

    # Playbook proposals ---------------------------------------------------------------
    # A deterministic playbook (recovery.py) asks a person through the same approval as the agent's
    # own tool calls: the Hub page shows it, decide() checks the approver's role and audits the
    # decision. No model is involved. As with the agent's approvals, one still waiting when the hub
    # restarts is dropped, not resumed.

    def open_proposal(self, title, text, call, handler, kind="recovery"):
        """Show `call` ({"name", "arguments"}) waiting for approval in a new conversation; after the
        decision, `handler(approved, user, conversation)` runs once (in a thread unless decide waits)."""
        values = self.config.load()
        if kind not in ("recovery", "bios", "routine", "thermal", "experiment"):
            raise ValueError("unknown proposal kind")
        conversation = Conversation(kind, "hub", "playbook", values["ACCESS"])
        conversation.event("user", text=title, user="playbook")
        conversation.event("assistant", text=text)
        conversation.log += [f"Hub (playbook): {title}", f"Agent: {text}"]
        conversation.pending = {"calls": [], "results": [], "decisions": {}}
        conversation.awaiting = self._proposal(call["name"], call["arguments"], title)
        conversation.event("approval", **conversation.awaiting)
        self.proposals[conversation.id] = handler
        self._remember(conversation)
        self._save_conversations()
        return conversation

    @staticmethod
    def _proposal(name, arguments, title):
        """What a person is asked to approve: a server-issued, one-use id and the digest of the exact call."""
        return {"id": "p" + uuid.uuid4().hex, "digest": call_digest(name, arguments), "name": name,
                "arguments": arguments, "level": call_level(name, arguments), "title": title}

    def note(self, conversation_id, text, kind="assistant", save=True):
        """Add a line to a playbook's conversation; quietly nothing if it is gone."""
        conversation = self.conversations.get(conversation_id)
        if conversation is None:
            return
        with conversation.lock:
            conversation.event(kind, text=text)
            conversation.log.append(("Agent: " if kind == "assistant" else "Hub: ") + text)
        if save:
            self._save_conversations()

    def close_proposal(self, conversation_id, text):
        """Withdraw a proposal nobody decided (it expired): nothing runs."""
        self.proposals.pop(conversation_id, None)
        conversation = self.conversations.get(conversation_id)
        if conversation is None:
            return
        with conversation.lock:
            if conversation.awaiting:
                conversation.awaiting = None
                conversation.pending = None
                conversation.event("error", text=text)
        self._save_conversations()

    def _decide_proposal(self, conversation, handler, approved, user, wait):
        def finish():
            try:
                handler(approved, user, conversation)
            except Exception as error:  # the person must see it; the thread must not die silently
                with conversation.lock:
                    conversation.event("error", text=str(error) or type(error).__name__)
            finally:
                with conversation.lock:
                    conversation.busy = False
                    conversation.pending = None
                self._save_conversations()

        if wait:
            finish()
        else:
            threading.Thread(target=finish, daemon=True).start()
        return conversation.public()

    def record_alert(self, text, conversation_id=None, status="alert"):
        """Add an alert to alerts.jsonl, which the Hub page lists."""
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "status": status, "text": text,
                  "conversation": conversation_id}
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "alerts.jsonl").open("a") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            pass
        return record

    def test(self):
        """Check that the chat and health check models' providers answer with their keys."""
        values = self.config.load()
        if values["PROVIDER"] == "off":
            raise AgentError("pick a model provider first")
        catalog = self.catalog()
        chosen, providers = {}, {}
        for role in ROLES:
            picked = role_values(values, role, self.config.keys)
            provider = providers[role] = picked["PROVIDER"]
            if provider in catalog["errors"]:
                raise AgentError(catalog["errors"][provider])
            if provider not in catalog["active"]:
                raise AgentError(f"no key saved for {provider}; add one under API keys")
            chosen[role] = picked["MODEL"] or catalog["suggested"][role]["model"]
        listed = [m["id"] for m in catalog["models"] if m["provider"] == providers["chat"]]
        return {"ok": True, "provider": providers["chat"], "watch_provider": providers["watch"], "models": listed,
                "model": chosen["chat"], "watch_model": chosen["watch"], "errors": catalog["errors"]}

    def models(self, overrides):
        """The models a provider offers, before saving: the Hub page fills its model lists from this.

        `overrides` may set PROVIDER, BASE_URL and API_KEY; an empty API_KEY keeps the saved one."""
        values = self.config.load()
        original = dict(values)
        for key in ("PROVIDER", "BASE_URL", "API_KEY"):
            value = str(overrides.get(key) or overrides.get(key.lower()) or "").strip()
            if value or key != "API_KEY" and key in overrides:
                values[key] = value
        if values["PROVIDER"] not in PROVIDERS or values["PROVIDER"] == "off":
            raise AgentError("pick a model provider first")
        saved = key_values(original, values["PROVIDER"], self.config.keys)  # never another provider's key
        for key in ("API_KEY", "BASE_URL"):  # what was not typed comes from the saved key
            if not str(overrides.get(key) or overrides.get(key.lower()) or "").strip():
                values[key] = saved[key]
        if values["PROVIDER"] == "local" and not values["BASE_URL"]:
            raise AgentError("enter the endpoint address first")
        provider = self.provider_factory(dict(values, MODEL="placeholder"))
        models = list(dict.fromkeys(model for model in provider.list_models() if model))  # keep its order
        return {"provider": provider.name, "models": models[:200],
                "suggested": {role: suggest_model(models, provider.name, role) for role in ROLES}}

    def catalog(self):
        """Every model of every provider with a saved key, for the Hub page's model lists."""
        values = self.config.load()
        models, errors, active = [], {}, {}
        for provider in KEY_PROVIDERS:
            resolved = key_values(values, provider, self.config.keys)
            if not resolved["API_KEY"] and not (provider == "local" and resolved["BASE_URL"]):
                continue
            active[provider] = resolved["KEY_ID"]
            try:
                listing = self.provider_factory(dict(values, PROVIDER=provider, MODEL="placeholder", **resolved))
                models += annotate_models(provider, listing.list_model_info())[:300]
            except Exception as error:
                errors[provider] = getattr(error, "message", None) or str(error)
        suggested = {}
        for role in ROLES:
            picked = role_values(values, role, self.config.keys)
            ids = [m["id"] for m in models if m["provider"] == picked["PROVIDER"]]
            suggested[role] = {"provider": picked["PROVIDER"],
                               "model": suggest_model(ids, picked["PROVIDER"], role) or
                               DEFAULT_MODELS.get(picked["PROVIDER"], "") or (ids[0] if ids else "")}
        return {"models": models, "errors": errors, "active": active, "suggested": suggested}

    def add_key(self, provider, secret="", label="", base_url=""):
        """Save a key after checking it lists models; the first key of a provider becomes its active one."""
        if provider == "local":
            base_url = normalize_base_url(base_url)
        trial = dict(self.config.load(), PROVIDER=provider, MODEL="placeholder", API_KEY=str(secret or "").strip(),
                     BASE_URL=base_url)
        try:
            count = len(self.provider_factory(trial).list_model_info())
        except AgentError as error:
            raise AgentError(f"that key did not work: {error}") from error
        entry = self.config.keys.add(provider, secret, label, base_url)
        setting = "KEY_" + provider.upper()
        if not self.config.load()[setting]:
            self.config.update({setting: entry["id"]})
        return {"key": self.config.keys.public(entry), "models": count}

    def remove_key(self, key_id):
        """Delete a saved key, emptying the settings that name it. The settings are checked and saved first,
        so a refusal deletes nothing. A local provider left with no address turns the agent off."""
        with self.config.lock:
            entry = self.config.keys.get(key_id)
            turned_off = False
            if entry:
                values = self.config.load()
                changes = {setting: "" for setting in ("KEY_ANTHROPIC", "KEY_OPENAI", "KEY_LOCAL", "CHAT_KEY",
                                                       "WATCH_KEY", "SCREEN_KEY")
                           if values[setting] == key_id}
                turned_off = (entry["provider"] == "local" and values["PROVIDER"] == "local" and not values["BASE_URL"]
                              and all(key["id"] == key_id for key in self.config.keys.for_provider("local")))
                if turned_off:
                    changes["PROVIDER"] = "off"
                if changes:
                    self.config.update(changes)
            self.config.keys.remove(key_id)  # raises for an unknown id
        return {"removed": key_id, **({"turned_off": True} if turned_off else {})}

    def alerts(self, last=20):
        try:
            lines = (self.state_dir / "alerts.jsonl").read_text().splitlines()[-last:]
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return list(reversed(out))

    # The loop ---------------------------------------------------------------------

    def _remember(self, conversation):
        """Keep a new conversation, dropping the oldest idle ones past the limits. Unattended runs
        (health checks, summaries, image checks nobody replied to) have their own small limit, so they
        never push out people's chats; nothing running or waiting for approval is dropped."""
        def idle(c):
            return c is not conversation and not c.busy and not c.awaiting

        with self.lock:
            self.conversations[conversation.id] = conversation
            runs = [c for c in self.conversations.values() if c.kind != "chat"]
            for old in sorted((c for c in runs if idle(c)), key=lambda c: c.updated)[
                    :max(0, len(runs) - self.MAX_UNATTENDED)]:
                self.conversations.pop(old.id, None)
            excess = len(self.conversations) - self.MAX_CONVERSATIONS
            if excess > 0:
                for old in sorted((c for c in self.conversations.values() if idle(c)),
                                  key=lambda c: c.updated)[:excess]:
                    self.conversations.pop(old.id, None)

    def _load_conversations(self):
        """The conversations saved before the last restart (the newest MAX_CONVERSATIONS). A missing file
        means none; a damaged one is logged and ignored (the next save replaces it). One that could not be read
        is left alone until it can be (see _save_conversations)."""
        path = self.state_dir / CONVERSATIONS_FILE
        self._unread = False
        try:
            data = json.loads(path.read_text())
            records = data["conversations"]
            if not isinstance(records, list):
                raise ValueError("conversations is not a list")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, KeyError) as error:
            self._unread = isinstance(error, OSError)
            print(f"kvm-hub: ignoring unreadable {path}: {error}", file=sys.stderr, flush=True)
            return {}
        restored = []
        for record in records:
            try:
                restored.append(Conversation.restore(record))
            except (AttributeError, TypeError, ValueError) as error:
                print(f"kvm-hub: skipping a damaged conversation in {path}: {error}", file=sys.stderr, flush=True)
        restored.sort(key=lambda c: c.updated, reverse=True)
        return {c.id: c for c in restored[:self.MAX_CONVERSATIONS]}

    def _save_conversations(self):
        """Write every conversation to conversations.json (0600, atomically) so a restart keeps the Hub
        page's chats. Called when a run starts, ends or waits for approval, and on each decision, not on
        every model turn or tool call (the hub's storage is often an SD card). It takes no conversation's lock, and nothing that holds self.lock or _save_lock waits
        for one, so it may be called with or without a conversation locked. A failed write is logged."""
        with self._save_lock:
            if self._unread:  # saving now would replace chats that were never read
                earlier = self._load_conversations()
                if self._unread:
                    return
                with self.lock:
                    for identifier, conversation in earlier.items():
                        self.conversations.setdefault(identifier, conversation)
            with self.lock:
                records = [c.saved() for c in self.conversations.values()]
            path = self.state_dir / CONVERSATIONS_FILE
            temp = path.with_suffix(".tmp")
            try:
                self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as handle:
                    json.dump({"conversations": records}, handle, default=str)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, path)
            except (OSError, TypeError, ValueError) as error:
                print(f"kvm-hub: could not save conversations to {path}: {error}", file=sys.stderr, flush=True)

    def _start(self, conversation, values, wait):
        if wait:
            self._run(conversation, values)
        else:
            threading.Thread(target=self._run, args=(conversation, values), daemon=True).start()
        return conversation.public()

    @staticmethod
    def _new_job(values):
        steps = int(values["MAX_STEPS"])
        return {"values": dict(values), "turns": steps, "tool_calls": steps * TOOL_CALLS_PER_TURN,
                "seconds": JOB_MAX_SECONDS, "used": 0.0, "since": None}

    @staticmethod
    def _job_clock(job, stop=False):
        """Seconds the job has been worked on, counting the run under way; stop=True banks them (the run
        pauses or ends)."""
        since = job["since"]
        spent = job["used"] + (time.monotonic() - since if since is not None else 0.0)
        if stop:
            job["used"], job["since"] = spent, None
        return spent

    def _run(self, conversation, values):
        provider = conversation.provider
        tools = provider.tools(tool_specs(conversation.access))
        if conversation.job is None:
            conversation.job = self._new_job(values)
        job = conversation.job
        job["since"] = time.monotonic()
        handed_over = False
        try:
            while True:
                if conversation.pending and not self._process_calls(conversation, values):
                    # Waiting for a person; _process_calls already cleared busy, and the run their
                    # decision starts may be under way, so leave busy to it.
                    handed_over = True
                    return
                if job["turns"] <= 0:
                    conversation.event("error", text=f"stopped after {job['values']['MAX_STEPS']} model turns "
                                                     "(MAX_STEPS)")
                    return
                if self._job_clock(job) > job["seconds"]:
                    conversation.event("error", text=f"stopped after {job['seconds'] // 60} minutes of work")
                    return
                if self.config.load()["PROVIDER"] == "off":
                    conversation.event("error", text="stopped: the hub agent was turned off")
                    return
                job["turns"] -= 1
                conversation.messages = compact_history(conversation.messages)
                reply = provider.complete(SYSTEM_PROMPT + self.memory.prompt(), conversation.messages, tools)
                conversation.model = getattr(provider, "model", "") or conversation.model
                conversation.messages.extend(reply.history)
                if reply.text:
                    conversation.event("assistant", text=reply.text)
                    conversation.log.append(f"Agent: {reply.text}")
                    if reply.stop == "refusal" or not reply.calls:
                        conversation.result_text = reply.text  # the final reply, not a preamble to tool calls
                if reply.stop == "refusal" or not reply.calls:
                    if reply.calls:  # never run a refused call, but answer it: the history needs a result
                        conversation.pending = {"calls": [{"id": call_id} for call_id, _, _ in reply.calls],
                                                "results": []}
                        self._abandon_calls(conversation, "the model declined the request")
                    return
                truncated = reply.stop in ("max_tokens", "length")
                ids = [call_id for call_id, _, _ in reply.calls]
                conversation.pending = {"calls": [{"id": call_id, "name": name, "arguments": args,
                                                   "truncated": truncated} for call_id, name, args in reply.calls],
                                        "results": [], "decisions": {},
                                        "duplicates": {call_id for call_id in ids if ids.count(call_id) > 1}}
        except Exception as error:  # provider failures must reach the person, not kill the thread
            message = getattr(error, "message", None) or str(error) or type(error).__name__
            conversation.event("error", text=message)
            self._abandon_calls(conversation, message)
        finally:
            if not handed_over:
                self._job_clock(job, stop=True)
                with conversation.lock:
                    conversation.busy = False
            self._save_conversations()  # the run's end, or the approval it now waits for

    def _abandon_calls(self, conversation, reason):
        """After a failed run: answer its unanswered tool calls with an error, so the model history stays
        valid and the next message starts afresh instead of replaying the calls (and the failure)."""
        pending = conversation.pending
        if not pending:
            return
        results = pending["results"]
        for call in pending["calls"][len(results):]:
            results.append({"id": call["id"], "text": json.dumps({"error": f"not run: {reason}"}), "error": True})
        try:
            conversation.messages.extend(conversation.provider.tool_results(results))
        except Exception:
            pass
        conversation.pending = None

    def _gate(self, call, values, conversation=None, actor_role=None):
        """run, ask, or a refusal message. `actor_role`: the console role the person who asked has now,
        when known; the lower of it and the role they wrote with applies."""
        name, args = call["name"], call["arguments"]
        spec = spec_for(name)
        if spec is None:
            return f"unknown tool {name!r}"
        if call["truncated"] or args is None:
            return "the tool input was cut off or was not valid JSON; call the tool again with complete input"
        if not isinstance(args, dict):
            return "the tool input must be a JSON object of argument name -> value"
        level = call_level(name, args)
        access = values["ACCESS"]
        if conversation is not None and ACCESS_LEVELS.index(conversation.access) < ACCESS_LEVELS.index(access):
            access = conversation.access
        if ACCESS_LEVELS.index(level) > ACCESS_LEVELS.index(access):
            return (f"{name} needs access={level}; the hosted agent is limited to access={access} "
                    "(an admin can raise it on the Hub page)")
        role = lower_role(getattr(conversation, "role", None), actor_role)
        if role is not None and not level_allowed(level, ROLE_ACCESS.get(role, "read")):
            return (f"{name} needs access={level}, more than a person with the {role} role may have the agent "
                    "do; ask an admin")
        needed = TOOL_ROLES.get(name)
        if needed and (conversation is None or conversation.kind != "chat"):
            return f"{name} runs only in a chat with a person: not every role may see what it reads"
        if not role_allows(role, needed):
            return f"{name} needs the {needed} role, as on the console's own pages; ask someone who has it"
        if (name == "remember" or name == "change_hub_settings" and
                "WATCH_PROMPT" in str(args.get("changes")).upper()) and conversation and conversation.needs_role():
            # Notes and the health check's prompt are shown to every role.
            return ("not saved: this conversation read data that not every role may see; a person can add it "
                    "on the Hub page")
        if name in MEMORY_TOOLS and (conversation is None or conversation.kind != "chat"):
            return "memory changes only in a chat with a person; unattended runs only read it"
        if name in MEMORY_TOOLS and conversation.tool_output_seen:
            # Tool output (a BMC's event text, a serial console) could be telling the model what to
            # remember; a person confirms notes made after reading any.
            return "ask"
        if name == "change_hub_settings":
            if conversation is None or role != "admin":
                return "only an admin can change the hub agent's settings; ask an admin, or use the Hub page"
            changes = args.get("changes")
            if not isinstance(changes, dict) or not changes:
                return "changes must be an object of setting name -> new value"
            # The whole tool is the model's self-modification surface: a person always confirms, whatever
            # the CONFIRM policy. Enumerating dangerous keys cannot work — the health-check interval and
            # watch prompt shape the alerting path itself, and any key added later would quietly fall
            # through. Tool output (a BMC's event text, a serial console) is exactly where an instruction
            # to make such a change would come from.
            return "ask"
        policy = values["CONFIRM"]
        destructive = call_destructive(name, args)
        if policy == "control" and level != "read" or policy == "destructive" and destructive:
            return "ask"
        return "run"

    def _current_values(self, job_values):
        """The job's settings, never looser than the saved ones are now: the lower access, the stricter
        approval policy, and PROVIDER as saved now."""
        now = self.config.load()
        return dict(job_values, ACCESS=lower_access(job_values["ACCESS"], now["ACCESS"]),
                    CONFIRM=stricter_confirm(job_values["CONFIRM"], now["CONFIRM"]), PROVIDER=now["PROVIDER"])

    @staticmethod
    def _actor_role(conversation):
        """(the asking person's console role now, or None if unknown; a refusal message or None)."""
        if conversation.actor is None:
            return None, None
        try:
            role = conversation.actor()
        except Exception:  # kvm-web did not answer: do not change anything on a guess
            return None, "could not confirm the person's console role just now; try again shortly"
        if role is None:
            return None, (f"the console session of the person who asked ({conversation.user}) has ended or "
                          "their role changed; ask again")
        return role, None

    def _decide_call(self, conversation, call, values):
        """(run or a refusal, the approver, the settings it runs with), or None to wait for a person.

        A recorded decline is final, whatever the settings are now. An approval covers only the proposal
        it was given for, once, and the call must still pass the current settings and role."""
        pending = conversation.pending
        if call["id"] in pending["duplicates"]:
            return "the model sent two tool calls with the same id; neither was run", None, values
        record = None
        if call.get("proposal"):
            record = pending["decisions"].pop(call["proposal"]["id"], None)
            if record is None:
                return "not run: nobody approved it", None, values
            approved, approver, digest = record
            if not approved:
                return f"a person ({approver}) declined this action", None, values
            if digest != call["proposal"]["digest"] or digest != call_digest(call["name"], call["arguments"]):
                return "not run: the approved action does not match this call", None, values
        values = self._current_values(values)
        actor_role = None
        changes = changes_state(call["name"], call["arguments"])
        if changes and values["PROVIDER"] == "off":
            return "not run: the hub agent was turned off", None, values
        if changes or call["name"] in TOOL_ROLES:
            actor_role, problem = self._actor_role(conversation)
            if problem:
                return problem, None, values
        decision = self._gate(call, values, conversation, actor_role=actor_role)
        if record is not None:
            return ("run" if decision in ("run", "ask") else decision), record[1], values
        if decision != "ask":
            return decision, None, values
        call["proposal"] = self._proposal(call["name"], call["arguments"], spec_for(call["name"])["title"])
        # Hand over in one step: once decide() can see `awaiting` it may start the next run, so this
        # run must already have banked its time and let go of `busy` (see _run's finally).
        if conversation.job is not None:
            self._job_clock(conversation.job, stop=True)
        with conversation.lock:
            conversation.awaiting = call["proposal"]
            conversation.event("approval", **conversation.awaiting)
            conversation.busy = False
        return None

    def _process_calls(self, conversation, values):
        pending = conversation.pending
        pending.setdefault("duplicates", set())
        job = conversation.job
        while len(pending["results"]) < len(pending["calls"]):
            call = pending["calls"][len(pending["results"])]
            decided = self._decide_call(conversation, call, values)
            if decided is None:
                return False
            decision, approver, run_values = decided
            if decision == "run" and job is not None:
                if job["tool_calls"] <= 0:
                    decision = "not run: this request has used all its tool calls"
                else:
                    job["tool_calls"] -= 1
            pending["results"].append(self._execute(conversation, call, run_values, decision, approver))
        conversation.messages.extend(conversation.provider.tool_results(pending["results"]))
        conversation.pending = None
        if any(call["name"] not in MEMORY_TOOLS for call in pending["calls"]):
            conversation.tool_output_seen = True
        return True

    def _execute(self, conversation, call, values, decision, approver):
        if decision != "run":
            conversation.event("tool", name=call["name"], arguments=call["arguments"], ok=False, summary=decision)
            return {"id": call["id"], "text": json.dumps({"error": decision}), "error": True}
        actor = "hosted-agent" + (f" (approved by {approver})" if approver else "")
        shown = f"{call['name']}({json.dumps(call['arguments'], default=str)})"
        try:
            if call["name"] in HUB_TOOLS_BY_NAME:
                structured, extra = self._hub_tool(call["name"], call["arguments"], actor, conversation), []
            else:
                structured, extra = self.hub.call(call["name"], call["arguments"],
                                                  caller={"name": actor, "access": values["ACCESS"]})
        except (IpmiError, mcp.ToolError) as error:
            payload = {"error": str(error), "kind": getattr(error, "kind", "failed")}
            conversation.event("tool", name=call["name"], arguments=call["arguments"], ok=False,
                               summary=str(error))
            conversation.log.append(f"Tool {shown} failed: {error}")
            return {"id": call["id"], "text": json.dumps(payload), "error": True}
        except Exception as error:
            conversation.event("tool", name=call["name"], arguments=call["arguments"], ok=False, summary=str(error))
            conversation.log.append(f"Tool {shown} failed: {error}")
            return {"id": call["id"], "text": json.dumps({"error": str(error)}), "error": True}
        images = [item for item in extra if item.get("type") == "image"]
        text = json.dumps(structured, default=str)
        conversation.log.append(f"Tool {shown} returned: " + (text if len(text) <= 6000 else text[:6000] + " …"))
        if len(text) > 60000:
            text = text[:60000] + " …(truncated)"
        conversation.event("tool", name=call["name"], arguments=call["arguments"], ok=True,
                           summary=summarize(structured), images=[
                               f"data:{image['mimeType']};base64,{image['data']}" for image in images
                               if image.get("mimeType") in EVENT_IMAGE_MIMES][:1])
        return {"id": call["id"], "text": text, "error": False, "images": images}

    def _hub_tool(self, name, args, actor, conversation=None):
        """The agent's own settings (never the API key) and its memory."""
        if name == "remember":
            by = getattr(conversation, "user", None) or "a person"
            return {"remembered": self.memory.add(args.get("note"), args.get("server", ""), by=by)}
        if name == "forget":
            self.memory.forget(str(args.get("id", "")))
            return {"forgot": args.get("id")}
        if name == "hub_settings":
            shown = self.config.public()
            shown.pop("API_KEY_HINT", None)
            shown.pop("REVISION", None)  # for the Hub page's saves, not a setting
            return {"settings": shown, "allowed": {"PROVIDER": PROVIDERS, "ACCESS": ACCESS_LEVELS,
                                                   "CONFIRM": CONFIRM_POLICIES, "EFFORT": EFFORTS,
                                                   "MAX_STEPS": "1-64", "WATCH_INTERVAL_MIN": "0-1440",
                                                   "SUMMARY_AUTO": ("0", "1"),
                                                   "SCREEN_PROVIDER": ("",) + PROVIDERS,
                                                   "SCREEN_MAX_PER_HOUR": "0-600", "SCREEN_MIN_INTERVAL_S": "0-3600",
                                                   "HW_LOOKUP_AUTO": ("0", "1"), "HW_MAX_PER_HOUR": "0-120"},
                    "last_health_check": self.watch_state.get("last_result")}
        changes = {str(key).upper(): ("1" if value is True else "0" if value is False else str(value))
                   for key, value in (args.get("changes") or {}).items()}
        if {"API_KEY", "CLEAR_API_KEY"} & set(changes):
            raise AgentError("the API key can only be entered on the Hub page")
        before = self.config.load()
        values = self.config.update(changes)
        self.hub.audit({"tool": "hub_agent_settings", "actor": actor, "ok": True, "arguments": changes})
        changed = {key: {"from": before.get(key, ""), "to": values[key]} for key in changes
                   if before.get(key, "") != values[key]}
        return {"changed": changed, "note": "applies to new conversations and the next health check; lower access, "
                                            "a stricter approval policy or turning the agent off stops new turns and "
                                            "changes at once — reads already underway in a batch may finish"}

    # Watch loop ---------------------------------------------------------------------

    def run_once(self, kind, prompt, label=None, max_steps=None):
        """One unattended, read-only run (health checks, the fleet summary). None when the agent is off.

        The model sees `prompt`; the conversation shows `label` in its place, so a long data dump does
        not fill the Hub page's chat."""
        prepared = self._prepare_run(kind, prompt, label, max_steps)
        if prepared is None:
            return None
        conversation, run_values = prepared
        self._run(conversation, run_values)
        return conversation

    def interpret_image(self, image, mime, prompt):
        """Operator-requested, read-only model interpretation of one fresh console frame."""
        if mime not in ("image/jpeg", "image/png") or not 0 < len(image) <= 2 * 1024 * 1024:
            raise AgentError("expected a JPEG or PNG frame of at most 2 MiB")
        prepared = self._prepare_run("image", prompt, label="Inspect current console frame", max_steps=3)
        if prepared is None:
            raise AgentError("the hub agent is off; pick a model provider on the Hub page")
        conversation, run_values = prepared
        conversation.messages[-1] = conversation.provider.image_user(prompt, image, mime)
        self._run(conversation, run_values)
        errors = [event["text"] for event in conversation.events if event["type"] == "error"]
        if errors or not conversation.result_text.strip():
            raise AgentError((errors[-1] if errors else "the model returned no interpretation")[:300])
        return {"text": conversation.result_text.strip()[:1500], "conversation": conversation.id,
                "model": conversation.model, "provider": conversation.provider_name}

    def _prepare_run(self, kind, prompt, label=None, max_steps=None):
        values = self.config.load()
        if values["PROVIDER"] == "off":
            return None
        run_values = dict(values, ACCESS="read", CONFIRM="never")
        if max_steps:
            run_values["MAX_STEPS"] = str(min(int(values["MAX_STEPS"]), max_steps))
        provider = self.provider_factory(role_values(values, "watch" if kind == "watch" else "chat", self.config.keys))
        conversation = Conversation(kind, provider.name, getattr(provider, "model", ""), "read")
        conversation.provider = provider
        conversation.job = self._new_job(run_values)
        self._remember(conversation)
        conversation.busy = True
        conversation.event("user", text=label or prompt, user=kind)
        conversation.log.append(f"Hub ({kind}): {prompt}")
        conversation.messages.append(provider.user(prompt))
        self._save_conversations()
        return conversation, run_values

    def watch_once(self, background=False):
        """Run a health check. With background=True, return its conversation at once (the Hub page shows
        it in the chat while it runs) and record the result when it finishes. Refused while another
        health check is running."""
        if not self._watch_running.acquire(blocking=False):
            raise AgentError("a health check is already running")
        try:
            values = self.config.load()
            prepared = self._prepare_run("watch", values["WATCH_PROMPT"] or WATCH_PROMPT,
                                         label="Health check: is anything wrong with any server?")
        except BaseException:
            self._watch_running.release()
            raise
        if prepared is None:
            self._watch_running.release()
            return None
        conversation, run_values = prepared

        def finish():
            try:
                self._run(conversation, run_values)
                return self._record_watch(conversation)
            finally:
                self._watch_running.release()

        if background:
            threading.Thread(target=finish, daemon=True).start()
            return conversation.public()
        return finish()

    def _record_watch(self, conversation):
        text = conversation.result_text.strip()
        errors = [e["text"] for e in conversation.events if e["type"] == "error"]
        status = watch_status(text, errors)
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "status": status,
                  "text": text or (errors[-1] if errors else ""), "conversation": conversation.id}
        self.watch_state.update(last_run=record["time"], last_result=record)
        if status in ("alert", "error"):
            try:
                self.state_dir.mkdir(parents=True, exist_ok=True)
                with (self.state_dir / "alerts.jsonl").open("a") as handle:
                    handle.write(json.dumps(record) + "\n")
            except OSError:
                pass
        return record

    def watch_forever(self):
        waited = 0  # seconds of the current interval already slept
        scheduled = 0  # the interval next_run was worked out for
        while not self._stop.is_set():
            # Sleep at most a minute at a time, so a changed interval (or off) is noticed.
            minutes = int(self.config.load().get("WATCH_INTERVAL_MIN") or 0)
            if minutes <= 0:
                self.watch_state["next_run"] = None
                waited = scheduled = 0
                self._stop.wait(60)
                continue
            if minutes != scheduled:
                scheduled = minutes
                self.watch_state["next_run"] = time.time() + max(0, minutes * 60 - waited)
            if waited < minutes * 60:
                step = min(60, minutes * 60 - waited)
                if self._stop.wait(step):
                    return
                waited += step
                continue  # read the settings again before running
            waited = scheduled = 0
            if self._watch_running.locked():
                continue  # one someone started from the Hub page is still running
            try:
                self.watch_once()
            except Exception as error:
                self.watch_state["last_result"] = {"status": "error", "text": str(error),
                                                   "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    def stop(self):
        self._stop.set()
