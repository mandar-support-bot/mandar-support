#!/usr/bin/env python3
"""MANDAR SUPPORT - Discord community bot.

Anti-spam (links / file uploads / scam) + FAQ auto-replies in Egyptian Arabic.
All reply texts, keywords, exempt roles and channel names live in config.json
so they can be edited without touching this file.
"""

import asyncio
import json
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import discord
from aiohttp import web

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("mandar-support")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_config():
    with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as f:
        return json.load(f)


CFG = load_config()

# ---------------------------------------------------------------------------
# Text normalization (Egyptian Arabic chat text)
# ---------------------------------------------------------------------------
_AR_DIACRITICS = re.compile(r"[ً-ٟـ]")
_WS = re.compile(r"\s+")

LINK_RE = re.compile(
    r"(https?://|www\.|discord\.gg/|discord\.com/invite/)", re.IGNORECASE
)

# Discord's own sticker/emoji image links and Tenor/Giphy GIF links are not
# spam (the app sends a sticker the member may not use as a markdown link).
# Host must match exactly and be followed by "/", so lookalike domains,
# user@host tricks and other sites with "stickers" in the path stay links.
_SAFE_MEDIA_RE = re.compile(
    r"(?<![^\s(\[<])https://"
    r"(?:(?:media|cdn)\.discordapp\.(?:net|com)/(?:stickers|emojis)/"
    r"|(?:media\d*\.)?tenor\.com/"
    r"|(?:media\d*\.)?giphy\.com/)"
    r"[^\s)>]*",
    re.IGNORECASE,
)


def has_link(text):
    """True if text has a link other than the safe Discord/Tenor/Giphy media."""
    return bool(LINK_RE.search(_SAFE_MEDIA_RE.sub(" ", text or "")))


def norm(text):
    """Normalize Arabic/Latin chat text so keyword matching ignores spelling noise."""
    t = (text or "").lower()
    t = _AR_DIACRITICS.sub("", t)
    for src, dst in (
        ("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"),
        ("ى", "ي"), ("ئ", "ي"), ("ؤ", "و"), ("ة", "ه"),
    ):
        t = t.replace(src, dst)
    t = t.replace("ک", "ك").replace("ی", "ي")
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return _WS.sub(" ", t).strip()


def fold(name):
    """Fold a channel/role name for matching (handles stylized unicode letters)."""
    return unicodedata.normalize("NFKC", name or "").casefold()


_ART_PREFIXES = ("بال", "كال", "فال", "وال", "لل", "ال")


def _strip_art(tok):
    """Drop an Arabic definite-article prefix so الجوده matches جوده."""
    for pre in _ART_PREFIXES:
        if tok.startswith(pre) and len(tok) - len(pre) >= 3:
            return tok[len(pre):]
    return tok


_REPEAT_RE = re.compile(r"(\w)\1+")


def _squash(tok):
    """Collapse stretched letters (فييييين، الاداااه) to one letter."""
    return _REPEAT_RE.sub(r"\1", tok)


def _tok_eq(kw_tok, txt_tok):
    a = _strip_art(kw_tok)
    b = _strip_art(txt_tok)
    if a == b:
        return True
    sa, sb = _squash(a), _squash(b)
    if sa == sb:
        return True
    if len(sa) >= 3 and sb.startswith(sa):
        return True
    # Allow morphological suffixes (فريم/فريمات, tool/tools) but never infixes,
    # so هل cannot match اهلين.
    return len(a) >= 3 and b.startswith(a)


def contains_word(text_n, phrase_n):
    """Word-boundary match of a normalized keyword phrase in normalized text."""
    kw = phrase_n.split()
    txt = text_n.split()
    if not kw or not txt:
        return False
    n = len(kw)
    if n == 1:
        return any(_tok_eq(kw[0], t) for t in txt)
    return any(
        all(_tok_eq(kw[i], txt[j + i]) for i in range(n))
        for j in range(len(txt) - n + 1)
    )


def match_groups(text_n, groups):
    """True when every non-empty keyword group has at least one word-level hit."""
    groups = [g for g in groups if g]
    if not groups:
        return False
    return all(any(contains_word(text_n, k) for k in g) for g in groups)


# Normalized keyword tables, built once at startup
INTENTS = {
    key: [ [norm(k) for k in group] for group in spec.get("keywords", []) ]
    for key, spec in CFG["faq"].items()
}
_WHERE_TOOL_ALT = [[norm("اداء"), norm("الاداء")], [norm("فين"), norm("وين"), norm("where")]]
SCAM_WORDS = [norm(k) for k in CFG["spam"]["scam_keywords"]]
YES_WORDS = [norm(k) for k in CFG["dialog"]["yes_words"]]
NO_WORDS = [norm(k) for k in CFG["dialog"]["no_words"]]
OLD_WORDS = [norm(k) for k in CFG["dialog"]["old_words"]]
NEW_WORDS = [norm(k) for k in CFG["dialog"]["new_words"]]
QUESTION_HINTS = [norm(k) for k in CFG["dialog"]["question_hints"]]


# ---------------------------------------------------------------------------
# Multi-turn dialog state, keyed by (guild, channel, user)
# ---------------------------------------------------------------------------
class Dialogs:
    def __init__(self, ttl_seconds=300):
        self.ttl = ttl_seconds
        self._d = {}

    def _key(self, msg):
        return (msg.guild.id, msg.channel.id, msg.author.id)

    def get(self, msg):
        st = self._d.get(self._key(msg))
        if st and st["expires"] < time.time():
            del self._d[self._key(msg)]
            return None
        return st

    def set(self, msg, flow, **data):
        self._d[self._key(msg)] = {
            "flow": flow,
            "expires": time.time() + self.ttl,
            **data,
        }

    def clear(self, msg):
        self._d.pop(self._key(msg), None)


DIALOGS = Dialogs(ttl_seconds=CFG["dialog"]["state_ttl_seconds"])
OWNER_CACHE = {}          # guild_id -> discord.Member or None
ROUTE_COOLDOWN = {}       # user_id -> last routed timestamp
CMD_PUBLIC_COOLDOWN = {}  # user_id -> last public CMD pointer
REPEAT_TRACK = {}         # (guild, user) -> {intent, tokens, count, expires}


def _cairo_tz():
    try:
        return ZoneInfo("Africa/Cairo")
    except Exception:
        log.warning("tzdata missing; weekly stats fixed at UTC+2")
        return timezone(timedelta(hours=2))


CAIRO_TZ = _cairo_tz()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def find_channel(guild, configured_name, fallback_word):
    for ch in guild.text_channels:
        if ch.name == configured_name:
            return ch
    for ch in guild.text_channels:
        if fallback_word in fold(ch.name):
            return ch
    return None


def ticket_mention(guild):
    """A clickable #channel mention for the ticket channel. Falls back to a
    folded-name scan over every channel type (text, forum, ...) so the
    mention stays clickable even if the configured name drifts."""
    ch = find_channel(guild, CFG["ticket_channel_name"], "ticket")
    if ch:
        return ch.mention
    for ch in getattr(guild, "channels", []):
        name = fold(getattr(ch, "name", "") or "")
        if any(tok in name for tok in ("ticket", "تيكت")):
            return ch.mention
    return CFG["ticket_channel_name"]


def fmt(template, guild=None, owner=None, user=None):
    out = template
    if guild is not None:
        out = out.replace("{ticket}", ticket_mention(guild))
    if owner is not None:
        out = out.replace("{owner}", owner.mention)
    if user is not None:
        out = out.replace("{user}", user.mention)
    return out


async def send_log(guild, text):
    ch = find_channel(guild, CFG["log_channel_name"], "log")
    if ch:
        try:
            await ch.send(text)
        except Exception as exc:
            log.warning("could not post to log channel: %s", exc)
    else:
        log.warning("log channel %r not found; entry dropped", CFG["log_channel_name"])


async def send_startup_notice(guild):
    text = CFG["messages"].get("startup_notice", "").strip()
    if not text:
        return
    ch = find_channel(guild, CFG.get("startup_channel_name", "general"), "general")
    if ch is None:
        ch = discord.utils.find(
            lambda c: "عام" in c.name or "chat" in fold(c.name), guild.text_channels
        )
    if ch is None:
        ch = guild.system_channel
    if ch is None:
        me = guild.me
        ch = discord.utils.find(
            lambda c: c.permissions_for(me).send_messages, guild.text_channels
        )
    if ch is None:
        log.warning("startup notice: no writable text channel found")
        return
    try:
        await ch.send(text)
        log.info("startup notice posted to #%s", ch.name)
    except Exception as exc:
        log.warning("startup notice failed in #%s: %s", ch.name, exc)


async def resolve_owner(guild):
    if guild.id in OWNER_CACHE:
        return OWNER_CACHE[guild.id]
    uname = CFG["owner_username"].casefold()
    owner = discord.utils.find(
        lambda m: m.name.casefold() == uname, guild.members
    )
    if owner is None and hasattr(guild, "query_members"):
        try:
            results = await guild.query_members(CFG["owner_username"], limit=10)
            owner = discord.utils.find(
                lambda m: m.name.casefold() == uname, results
            )
        except Exception as exc:
            log.warning("owner query failed: %s", exc)
    OWNER_CACHE[guild.id] = owner
    if owner is None:
        log.warning("owner %r not found in %s yet", CFG["owner_username"], guild.name)
    return owner


def is_exempt(member):
    """Members the anti-spam system must never touch."""
    if member.bot:
        return True
    if member == member.guild.owner:
        return True
    exempt = {fold(r) for r in CFG["exempt_role_names"]}
    if any(fold(r.name) in exempt for r in member.roles):
        return True
    if CFG["spam"]["exempt_manage_messages_permission"]:
        perms = member.guild_permissions
        if perms.administrator or perms.manage_messages:
            return True
    return False


def violation_of(msg):
    """Return 'link' | 'file' | 'scam' | None."""
    if SCAM_WORDS and any(contains_word(norm(msg.content), w) for w in SCAM_WORDS):
        return "scam"
    if has_link(msg.content):
        return "link"
    if msg.attachments:
        # Plain screenshots (GameLoop problem photos etc.) are never spam.
        if all(_is_image(a) for a in msg.attachments):
            # ...but a no-text flood of many images at once is the classic
            # image-scam pattern (crypto/withdrawal screenshot spam).
            flood = CFG["spam"].get("image_flood_count", 0)
            if flood and len(msg.attachments) >= flood and not (msg.content or "").strip():
                return "image_spam"
            return None
        # A member mid-FAQ-dialog who was asked for a screenshot may send it.
        st = DIALOGS.get(msg)
        if st and st["flow"] in ("tool_confirm", "tool_which"):
            return None
        return "file"
    return None


_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def _is_image(attachment):
    ctype = (getattr(attachment, "content_type", "") or "").lower()
    if ctype.startswith("image/"):
        return True
    return (attachment.filename or "").lower().endswith(_IMAGE_EXTS)


_MENTION_STRIP_RE = re.compile(r"<@[!&]?\d+>|<#\d+>|<a?:[A-Za-z0-9_]+:\d+>")


def has_words(content):
    """True when a message carries real text, not just mentions or emoji."""
    text = _MENTION_STRIP_RE.sub(" ", content or "")
    return bool(re.sub(r"[\W_]+", "", text, flags=re.UNICODE))


# ---------------------------------------------------------------------------
# Anti-spam
# ---------------------------------------------------------------------------
async def punish(msg, kind):
    member = msg.author
    labels = CFG["spam"]["violation_labels"]
    label = labels.get(kind, kind)

    try:
        await msg.delete()
    except Exception as exc:
        log.warning("delete failed: %s", exc)

    days = CFG["spam"]["timeout_days"]
    log.info("punish %s (%s) kind=%s timeout=%sd", member, member.id, kind, days)
    timeout_ok = True
    try:
        await member.timeout(timedelta(days=days), reason=f"MANDAR SUPPORT: {kind}")
    except Exception as exc:
        timeout_ok = False
        log.warning("timeout failed for %s: %s", member, exc)

    warn = fmt(CFG["messages"]["dm_warning"], user=member).format(
        what=label, days=days, guild=msg.guild.name
    )
    dm_ok = True
    try:
        await member.send(warn)
    except Exception:
        dm_ok = False

    log_line = CFG["messages"]["log_action"].format(
        user=str(member),
        user_id=member.id,
        what=label,
        channel=getattr(msg.channel, "mention", "#?"),
        days=days,
        timeout="OK" if timeout_ok else "FAILED (role hierarchy?)",
        content=(msg.content or "")[:200] or "(no text)",
    )
    await send_log(msg.guild, log_line)
    if not dm_ok:
        await send_log(msg.guild, fmt(CFG["messages"]["dm_failed"], user=member))


# ---------------------------------------------------------------------------
# FAQ flows
# ---------------------------------------------------------------------------
def _repeat_verdict(msg, intent, tokens):
    """Compare a question with this member's last handled question.

    Returns (verdict, track): verdict is "same" (clearly the same question
    again), "different" (clearly a new topic), "uncertain" (cannot tell -
    the repeat mechanism does nothing), or None (no active window).
    """
    st = REPEAT_TRACK.get((msg.guild.id, msg.author.id))
    if not st or st["expires"] < time.time():
        return None, None
    if intent and st["intent"] == intent:
        # Same canned answer matches both asks: clearly the same question.
        return "same", st
    if intent and st["intent"] and intent != st["intent"]:
        return "different", st
    if not intent and not st["intent"]:
        # Neither ask matched a known topic: only near-identical wording
        # counts as a repeat.
        shared = st["tokens"] & tokens
        shorter = min(len(st["tokens"]), len(tokens))
        if shorter and len(shared) >= 2 and len(shared) / shorter >= 0.75:
            return "same", st
    return "uncertain", st


async def _warn_repeat(msg):
    """Second ask of the same question: warn in the channel, no owner ping."""
    log.info("repeat-warn %s (%s) in #%s", msg.author, msg.author.id,
             getattr(msg.channel, "name", "?"))
    try:
        await msg.reply(CFG["messages"]["repeat_warning"])
    except Exception as exc:
        log.warning("repeat warn failed for %s: %s", msg.author, exc)


async def _timeout_repeat(msg):
    """Third repeat: 1-day timeout, then the DM, then the log."""
    member = msg.author
    days = CFG["dialog"].get("repeat_timeout_days", 1)
    log.info("punish %s (%s) kind=repeat_spam timeout=%sd", member, member.id, days)
    timeout_ok = True
    try:
        await member.timeout(timedelta(days=days), reason="MANDAR SUPPORT: repeat_spam")
    except Exception as exc:
        timeout_ok = False
        log.warning("timeout failed for %s: %s", member, exc)

    label = CFG["spam"]["violation_labels"].get("repeat_spam", "repeat spam")
    dm_ok = True
    try:
        await member.send(CFG["messages"]["repeat_warning"])
    except Exception:
        dm_ok = False

    log_line = CFG["messages"]["log_action"].format(
        user=str(member),
        user_id=member.id,
        what=label,
        channel=getattr(msg.channel, "mention", "#?"),
        days=days,
        timeout="OK" if timeout_ok else "FAILED (role hierarchy?)",
        content=(msg.content or "")[:200] or "(no text)",
    )
    await send_log(msg.guild, log_line)
    if not dm_ok:
        await send_log(msg.guild, fmt(CFG["messages"]["dm_failed"], user=member))
    REPEAT_TRACK.pop((msg.guild.id, msg.author.id), None)


def looks_like_question(raw, text_n):
    # Question marks live only in the raw text: norm() strips punctuation.
    if "؟" in (raw or "") or "?" in (raw or ""):
        return True
    return any(contains_word(text_n, q) for q in QUESTION_HINTS)


async def route_unknown(msg):
    # Never ping the owner about the owner's own messages.
    if msg.author == msg.guild.owner:
        return
    now = time.time()
    cooldown = CFG["dialog"]["unknown_route_cooldown_seconds"]
    if now - ROUTE_COOLDOWN.get(msg.author.id, 0) < cooldown:
        return
    ROUTE_COOLDOWN[msg.author.id] = now
    owner = await resolve_owner(msg.guild)
    owner_txt = owner.mention if owner else CFG["owner_username"]
    await send_log(
        msg.guild,
        CFG["messages"]["log_unknown"].format(
            owner=owner_txt,
            user=str(msg.author),
            channel=getattr(msg.channel, "mention", "#?"),
            content=(msg.content or "")[:300],
        ),
    )
    # The owner answers unknown questions himself in the chat: the bot logs
    # them for him but never replies to the member.


async def escalate_to_owner(msg, reason_key, extra=""):
    owner = await resolve_owner(msg.guild)
    if owner is None:
        await send_log(
            msg.guild,
            f"ESCALATION (owner unresolved) from {msg.author}: {reason_key} {extra}",
        )
        await msg.reply(fmt(CFG["messages"]["escalated_no_owner"], guild=msg.guild))
        return
    text = fmt(CFG["messages"]["escalation_ping"], guild=msg.guild, owner=owner)
    text = text.format(user=msg.author.mention, reason=reason_key)
    if extra:
        text += "\n" + extra
    await msg.channel.send(text)
    await send_log(
        msg.guild,
        CFG["messages"]["log_escalation"].format(
            user=str(msg.author), reason=reason_key,
            channel=getattr(msg.channel, "mention", "#?"),
        ),
    )


_TICKET_TOKENS = ("ticket", "تيكت")


def is_ticket_channel(channel):
    """Per-ticket channels (ticket-xxxx etc.), the configured ticket channel,
    or anything inside a ticket category."""
    names = [fold(getattr(channel, "name", "") or "")]
    for attr in ("category", "parent"):
        obj = getattr(channel, attr, None)
        if obj is not None:
            names.append(fold(getattr(obj, "name", "") or ""))
    return any(any(tok in n for tok in _TICKET_TOKENS) for n in names)


def is_ticket_instance(channel):
    """A per-ticket channel: named like a ticket-tool instance (ticket-0123)
    or inside a ticket-named category. Never the configured ticket channel
    itself (the one members open tickets from), so the sweep can only ever
    touch real ticket instances."""
    own = fold(getattr(channel, "name", "") or "")
    if not any(tok in own for tok in _TICKET_TOKENS):
        return False
    configured = find_channel(channel.guild, CFG["ticket_channel_name"], "ticket")
    if configured and channel.id == configured.id:
        return False
    # Ticket-tool instances carry a number (ticket-0123). This is the primary
    # signal: his ticket tool creates instances with NO category at all, so a
    # category-only check never fires.
    if re.search(r"(?:ticket|\u062a\u064a\u0643\u062a)\D*\d", own):
        return True
    # Fallback for ticket tools that rename instances without digits but file
    # them under a ticket-named category.
    for attr in ("category", "parent"):
        obj = getattr(channel, attr, None)
        name = fold(getattr(obj, "name", "") or "") if obj is not None else ""
        if any(tok in name for tok in _TICKET_TOKENS):
            return True
    return False


def _has_real_content(msg):
    """True when a member's message carries real words (or an attachment).
    Dots, punctuation, emoji-only and single letters are filler, not content.
    Conservative: anything unclear counts as content so the ticket survives."""
    if msg.attachments:
        return True
    return any(
        len(t) >= 2 and any(ch.isalpha() for ch in t)
        for t in norm(msg.content).split()
    )


TICKET_WATCH = set()        # channel ids with a scheduled empty-ticket sweep


async def _ticket_empty_sweep(channel_id, guild_id, delay):
    try:
        await asyncio.sleep(delay)
        guild = client.get_guild(guild_id)
        ch = guild.get_channel(channel_id) if guild else None
        if ch is None or not is_ticket_instance(ch):
            return

        async def has_content():
            async for m in ch.history(limit=50):
                if m.author.bot:
                    continue
                if _has_real_content(m):
                    return True
            return False

        if await has_content():
            return
        try:
            await ch.send(fmt(CFG["messages"]["ticket_empty_close"], guild=guild))
        except Exception as exc:
            log.warning("ticket-sweep notice failed for #%s: %s", ch.name, exc)
        await asyncio.sleep(CFG["tickets"].get("empty_close_grace_seconds", 15))
        if await has_content():
            # Someone wrote real content during the grace period: keep it.
            return
        name = ch.name
        await ch.delete(reason="MANDAR SUPPORT: empty ticket")
        log.info("ticket-sweep deleted empty ticket #%s (%s)", name, channel_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.warning("ticket-sweep failed for %s: %s", channel_id, exc)
    finally:
        TICKET_WATCH.discard(channel_id)


STALE_TICKET_HOURS = 48          # delete a ticket idle this long
STALE_SWEEP_INTERVAL = 6 * 3600  # check every 6 hours


async def _stale_ticket_sweep():
    """Delete ticket channels whose last message is older than 48 hours.

    Runs every 6 hours and once shortly after startup. Empty tickets are left
    to the empty-ticket sweep, which owns that case."""
    await asyncio.sleep(60)
    while True:
        try:
            for guild in list(client.guilds):
                for ch in list(guild.text_channels):
                    if not is_ticket_instance(ch):
                        continue
                    try:
                        last = None
                        async for m in ch.history(limit=1):
                            last = m
                        if last is None:
                            continue
                        age = datetime.now(timezone.utc) - last.created_at
                        if age < timedelta(hours=STALE_TICKET_HOURS):
                            continue
                        name = ch.name
                        await ch.delete(reason="MANDAR SUPPORT: stale ticket")
                        log.info(
                            "stale-ticket deleted #%s (%s), last message %s",
                            name, ch.id, last.created_at.isoformat(),
                        )
                        await send_log(
                            guild,
                            "\U0001F9F9 \u062a\u064a\u0643\u062a \u0642\u062f\u064a\u0645\u0629 \u0627\u062a\u0645\u0633\u062d\u062a: "
                            + name
                            + " \u2014 \u0622\u062e\u0631 \u0631\u0633\u0627\u0644\u0629 "
                            + last.created_at.strftime("%Y-%m-%d %H:%M UTC"),
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        log.warning("stale-ticket check failed for %s: %s",
                                    getattr(ch, "name", "?"), exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("stale-ticket loop error: %s", exc)
        await asyncio.sleep(STALE_SWEEP_INTERVAL)


def _schedule_ticket_sweep(channel):
    if channel.id in TICKET_WATCH:
        return
    TICKET_WATCH.add(channel.id)
    delay = CFG["tickets"].get("empty_close_minutes", 30) * 60
    created = getattr(channel, "created_at", None)
    if created is not None:
        age = (datetime.now(timezone.utc) - created).total_seconds()
        delay = max(0, delay - age)
    log.info("ticket-sweep watching #%s (%s), fires in %ss",
             getattr(channel, "name", "?"), channel.id, int(delay))
    asyncio.create_task(_ticket_empty_sweep(channel.id, channel.guild.id, delay))


# ---------------------------------------------------------------------------
# Weekly question stats (topic + counts only, never full message content)
# ---------------------------------------------------------------------------
class Stats:
    def __init__(self, path):
        self.path = path
        self.data = {"topics": {}, "last_sent": None}
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded.get("topics"), dict):
                self.data.update(loaded)
        except Exception:
            pass

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)
        except Exception as exc:
            log.warning("stats save failed: %s", exc)

    def count(self, intent, tokens, text_n):
        """Count one asked question. Unknown questions merge only into a
        near-identical existing topic (same conservative rule as repeats)."""
        topics = self.data["topics"]
        if intent:
            key = "intent:" + intent
            entry = topics.setdefault(key, {
                "label": CFG["stats"]["topic_labels"].get(intent, intent),
                "count": 0,
            })
        else:
            key = None
            entry = None
            for k, t in topics.items():
                if not k.startswith("q:"):
                    continue
                shared = set(t.get("tokens", [])) & tokens
                shorter = min(len(t.get("tokens", [])), len(tokens))
                if shorter and len(shared) >= 2 and len(shared) / shorter >= 0.75:
                    key, entry = k, t
                    break
            if key is None:
                key = "q:%x" % abs(hash(frozenset(tokens)))
                entry = topics.setdefault(key, {
                    "label": " ".join(text_n.split()[:4]),
                    "tokens": sorted(tokens),
                    "count": 0,
                })
        entry["count"] += 1
        self.save()


STATS = Stats(os.path.join(BASE_DIR, CFG["stats"].get("file", "stats.json")))


async def _send_weekly_stats():
    topics = STATS.data["topics"]
    ranked = sorted(topics.values(), key=lambda t: t["count"], reverse=True)
    ranked = ranked[:CFG["stats"].get("top_n", 5)]
    if ranked:
        lines = "\n".join(f'{i}. {t["label"]} ({t["count"]})' for i, t in enumerate(ranked, 1))
        text = CFG["messages"]["stats_report"].format(lines=lines)
    else:
        text = CFG["messages"]["stats_empty"]
    for guild in client.guilds:
        owner = await resolve_owner(guild)
        if owner is not None:
            try:
                await owner.send(text)
                log.info("weekly stats sent to owner")
                return
            except Exception as exc:
                log.warning("weekly stats DM failed: %s", exc)
        await send_log(guild, text)


async def _weekly_stats_loop():
    await client.wait_until_ready()
    while True:
        try:
            now = datetime.now(CAIRO_TZ)
            if (now.weekday() == 4  # Friday
                    and now.hour >= CFG["stats"].get("friday_hour_cairo", 18)
                    and STATS.data.get("last_sent") != now.date().isoformat()):
                await _send_weekly_stats()
                STATS.data["last_sent"] = now.date().isoformat()
                STATS.data["topics"] = {}
                STATS.save()
        except Exception as exc:
            log.warning("weekly stats failed: %s", exc)
        await asyncio.sleep(60)


async def continue_dialog(msg, st, text_n):
    flow = st["flow"]

    if flow == "keymap_version":
        if any(contains_word(text_n, w) for w in OLD_WORDS):
            await msg.reply(fmt(CFG["faq"]["keymapping"]["reply_old"], guild=msg.guild))
            DIALOGS.clear(msg)
        elif any(contains_word(text_n, w) for w in NEW_WORDS):
            await msg.reply(CFG["faq"]["keymapping"]["reply_new"])
            DIALOGS.clear(msg)
        else:
            await msg.reply(CFG["messages"]["ask_old_or_new"])
        return True

    if flow == "fps_version":
        # Only ask old/new emulator here; specs and screenshots belong in the
        # ticket, not the public channel.
        if any(contains_word(text_n, w) for w in OLD_WORDS + NEW_WORDS):
            await msg.reply(fmt(CFG["messages"]["fps_open_ticket"], guild=msg.guild))
            DIALOGS.clear(msg)
        else:
            await msg.reply(CFG["messages"]["ask_old_or_new"])
        return True

    if flow == "tool_which":
        tool = CFG["tools"]["quality"]
        if any(contains_word(text_n, norm(a)) for a in tool["aliases"]):
            DIALOGS.set(msg, "tool_confirm", tool="quality", shots=[])
            await msg.reply(CFG["messages"]["tool_ask_screenshot"])
        else:
            await msg.reply(CFG["messages"]["tool_ask_which"])
        return True

    if flow == "tool_confirm":
        if msg.attachments:
            st.setdefault("shots", [])
            st["shots"].extend(a.url for a in msg.attachments[:4])
            await msg.reply(CFG["messages"]["tool_confirm_steps"])
            return True
        if any(contains_word(text_n, w) for w in YES_WORDS):
            extra = "\n".join(st.get("shots") or [])
            await escalate_to_owner(msg, "الأداة لا تعمل", extra=extra)
            await msg.reply(fmt(CFG["messages"]["tool_escalated"], guild=msg.guild))
            DIALOGS.clear(msg)
        elif any(contains_word(text_n, w) for w in NO_WORDS):
            tool = CFG["tools"]["quality"]
            steps = "\n".join(tool["steps"])
            await msg.reply(CFG["messages"]["tool_do_steps"].format(steps=steps))
            DIALOGS.clear(msg)
        else:
            await msg.reply(CFG["messages"]["tool_ask_screenshot"])
        return True

    return False


async def handle_faq(msg, text_n):
    st = DIALOGS.get(msg)
    if st:
        return await continue_dialog(msg, st, text_n)

    faq = CFG["faq"]

    # The CMD quality tool is never sent in public: point to a ticket instead.
    # One pointer per member per window (default 6h), so the same line can
    # never land twice in a row.
    if quality_requested(text_n, public=True):
        now = time.time()
        window = CFG["cmd_quality"].get("public_cooldown_seconds", 21600)
        if now - CMD_PUBLIC_COOLDOWN.get(msg.author.id, 0) >= window:
            CMD_PUBLIC_COOLDOWN[msg.author.id] = now
            await msg.reply(fmt(CFG["cmd_quality"]["public_reply"], guild=msg.guild))
        return True

    intent = None
    for key in ("tool_not_working", "bad_quality", "file_request",
                "mouse_stutter", "keymapping", "fps"):
        if key == "file_request" and mentions_models(text_n):
            # The models-file question is not the CMD tool: leave it to the
            # owner until he decides what that file should be.
            continue
        if match_groups(text_n, INTENTS.get(key, [])):
            intent = key
            break
        # "فين الأداء" (hamza spelling of الأداة) only counts with a where-word.
        if key == "file_request" and match_groups(text_n, _WHERE_TOOL_ALT):
            intent = key
            break

    is_question = (
        CFG["dialog"]["route_unknown_questions"]
        and looks_like_question(msg.content, text_n)
    )
    if intent is None and not is_question:
        return False

    # Repeat gate: only act when it is clearly the same question again from
    # the same member inside the window. Anything unclear is left alone.
    tokens = {t for t in text_n.split() if len(t) >= 3}
    verdict, track = _repeat_verdict(msg, intent, tokens)
    if verdict == "same":
        track["count"] += 1
        if track["count"] == 2:
            await _warn_repeat(msg)
        else:
            await _timeout_repeat(msg)
        return True
    # Not clearly the same question: the repeat mechanism stays out of it
    # (no warning, no timeout) and the message follows the normal path.
    REPEAT_TRACK[(msg.guild.id, msg.author.id)] = {
        "intent": intent,
        "tokens": tokens,
        "count": 1,
        "expires": time.time() + CFG["dialog"].get("repeat_window_seconds", 600),
    }
    STATS.count(intent, tokens, text_n)

    if intent == "tool_not_working":
        aliases = [norm(a) for a in CFG["tools"]["quality"]["aliases"]]
        if any(contains_word(text_n, a) for a in aliases):
            DIALOGS.set(msg, "tool_confirm", tool="quality", shots=[])
            await msg.reply(CFG["messages"]["tool_ask_screenshot"])
        else:
            DIALOGS.set(msg, "tool_which")
            await msg.reply(CFG["messages"]["tool_ask_which"])
        return True

    if intent == "bad_quality":
        await msg.reply(fmt(faq["bad_quality"]["reply"], guild=msg.guild))
        return True

    if intent == "file_request":
        await msg.reply(fmt(faq["file_request"]["reply"], guild=msg.guild))
        return True

    if intent == "mouse_stutter":
        await msg.reply(faq["mouse_stutter"]["reply"])
        return True

    if intent == "keymapping":
        DIALOGS.set(msg, "keymap_version")
        await msg.reply(CFG["messages"]["ask_old_or_new"])
        return True

    if intent == "fps":
        DIALOGS.set(msg, "fps_version")
        await msg.reply(CFG["messages"]["ask_old_or_new"])
        return True

    await route_unknown(msg)
    return True


# ---------------------------------------------------------------------------
# Entry point for every guild message
# ---------------------------------------------------------------------------
CMD_TOOL_COOLDOWN = {}      # channel id -> last time the tool was sent

CMD_ONLY_COOLDOWN = {}      # (guild id, member id) -> last time the line was sent


def cmd_only_channel(guild):
    """The Discord-commands-only channel: a question there gets one line."""
    cid = str(CFG.get("cmd_only_channel_id") or "")
    if not cid:
        return None
    for ch in guild.text_channels:
        if str(ch.id) == cid:
            return ch
    return None


CMD_QUESTION_WORDS = [norm(w) for w in (
    "ازاي", "ازاى", "كيف", "ليه", "ليش", "لماذا", "ايه", "ايش", "فين", "وين",
    "امتي", "امتى", "متى", "هل", "ممكن", "ينفع", "كام", "كم", "مين",
    "how", "what", "where", "when", "why", "which", "who", "can",
)]

CMD_REQUEST_WORDS = [norm(w) for w in (
    "عايز", "عاوز", "عايزه", "عاوزه", "عاوزة", "محتاج", "محتاجه", "محتاجة",
    "اريد", "عاوزين", "ابغى", "ابي", "عطيني", "اديني", "هات", "ابعت",
    "بعتلي", "بليز", "لو سمحت", "ممكن تديني",
    "aaziz", "ayez", "3ayez", "3awez", "awez", "a3yez", "3ayz", "m7tag",
    "mhtag", "please",
)]

_CMD_PREFIXES = "!./$>#&~+-"
_CMD_MIN_CHARS = 6


def cmd_channel_question(raw, text_n):
    """True only for a real question posted in the commands-only channel.

    The channel is for Discord commands, so the bot only speaks when someone
    is actually asking something. Short messages, single letters, bare words,
    the CMD tool command and any bot command are not questions: they get no
    reply at all."""
    raw_s = (raw or "").strip()
    if not raw_s or not has_words(raw_s):
        return False
    if raw_s[0] in _CMD_PREFIXES:
        return False
    if len(re.sub(r"\s+", "", raw_s)) < _CMD_MIN_CHARS:
        return False
    if "?" in raw_s or "؟" in raw_s:
        return True
    return any(contains_word(text_n, w) for w in CMD_QUESTION_WORDS)


def cmd_channel_request(raw, text_n):
    """True when the message asks for something (the tool, the cmd, a file).

    Requests are not questions: they get their own short line instead of the
    question pointer."""
    raw_s = (raw or "").strip()
    if not raw_s or not has_words(raw_s):
        return False
    if raw_s[0] in _CMD_PREFIXES:
        return False
    return any(contains_word(text_n, w) for w in CMD_REQUEST_WORDS)


async def reply_cmd_request(msg):
    """Answer a request in the commands-only channel: not allowed here, ask in
    the chat. Same per-member throttle as the question pointer."""
    now = time.time()
    key = (msg.guild.id, msg.author.id)
    if now - CMD_ONLY_COOLDOWN.get(key, 0) < CFG.get("cmd_only_cooldown_seconds", 240):
        return True
    CMD_ONLY_COOLDOWN[key] = now
    await msg.reply(CFG["cmd_request_reply"])
    return True


async def reply_cmd_only(msg):
    """Answer a real question in the commands-only channel with his exact line,
    throttled per member so the channel does not get spammed."""
    now = time.time()
    key = (msg.guild.id, msg.author.id)
    if now - CMD_ONLY_COOLDOWN.get(key, 0) < CFG.get("cmd_only_cooldown_seconds", 240):
        return True
    CMD_ONLY_COOLDOWN[key] = now
    await msg.reply(CFG["cmd_only_reply"])
    return True


MODELS_RE = re.compile(r"(موديل|مودل|models?|sm-x930|smx930)", re.IGNORECASE)


def mentions_models(text_n):
    """True for the models-file question (device models), which is not the
    CMD quality tool and must not get its answer."""
    return bool(MODELS_RE.search(text_n or ""))


def quality_requested(text_n, public=False):
    """True when a message is about the quality tool / quality setup.

    Public chat uses the narrower list, so an ordinary tool-not-working or FPS
    question keeps its normal answer."""
    spec = CFG.get("cmd_quality") or {}
    keys = spec.get("public_keywords" if public else "keywords", [])
    return match_groups(text_n, [[norm(k) for k in keys]])


async def maybe_send_cmd_tool(msg, text_n):
    """Send the CMD quality tool inside a ticket when the ticket is about it.

    This is the only thing the bot ever says in a ticket channel, and the file
    is only ever sent here - never in a public channel."""
    spec = CFG.get("cmd_quality") or {}
    if not quality_requested(text_n):
        return False
    now = time.time()
    if now - CMD_TOOL_COOLDOWN.get(msg.channel.id, 0) < spec.get("cooldown_seconds", 300):
        return False
    path = os.path.join(BASE_DIR, spec.get("file", ""))
    if not os.path.exists(path):
        log.warning("cmd tool file missing: %s", path)
        return False
    CMD_TOOL_COOLDOWN[msg.channel.id] = now
    try:
        await msg.reply(spec["ticket_reply"], file=discord.File(path))
    except Exception:
        log.exception("cmd tool send failed in %s", msg.channel.id)
        return False
    await send_log(
        msg.guild,
        "\U0001F4CE \u0627\u062a\u0628\u0639\u062a\u062a \u0623\u062f\u0627\u0629 \u0627\u0644\u062c\u0648\u062f\u0629 \u0641\u064a "
        + str(getattr(msg.channel, "mention", "#?"))
        + " \u2014 "
        + str(msg.author),
    )
    return True


async def handle_message(msg):
    if msg.author.bot or not msg.guild:
        return

    # The log channel is the bot's own notebook: never answer or route there.
    log_ch = find_channel(msg.guild, CFG["log_channel_name"], "log")
    if log_ch and msg.channel.id == log_ch.id:
        return

    # Channels the owner wants the bot completely silent in: no reply, no
    # ticket pointer, no CMD line, no anti-spam action.
    if str(msg.channel.id) in [str(x) for x in (CFG.get("silent_channel_ids") or [])]:
        return

    # Anti-spam never touches exempt members, but FAQ answers are for everyone.
    if not is_exempt(msg.author):
        kind = violation_of(msg)
        if kind:
            # Image floods are scam hunting in public channels. Inside a
            # ticket, batches of screenshots are normal problem reports.
            if kind == "image_spam" and is_ticket_channel(msg.channel):
                return
            await punish(msg, kind)
            return

    # A picture with no words is not a question: stay silent instead of firing
    # a canned answer at it. Mid-dialog screenshots still continue the dialog.
    if msg.attachments and not has_words(msg.content) and DIALOGS.get(msg) is None:
        return

    # The commands-only channel is for Discord commands: only a real question
    # gets his one line, everything else there stays unanswered.
    cmd_ch = cmd_only_channel(msg.guild)
    if cmd_ch is not None and msg.channel.id == cmd_ch.id:
        if cmd_channel_question(msg.content, norm(msg.content)):
            return await reply_cmd_only(msg)
        if cmd_channel_request(msg.content, norm(msg.content)):
            return await reply_cmd_request(msg)
        return

    # Ticket channels belong to the owner: the bot stays fully silent there
    # (no FAQ replies, no acknowledgements, no owner pings, no routing).
    # Anti-spam above still applies.
    if is_ticket_channel(msg.channel):
        # Tickets are the owner's space: the bot stays silent there, with one
        # exception - a member asking for the CMD quality tool gets the file.
        await maybe_send_cmd_tool(msg, norm(msg.content))
        return

    await handle_faq(msg, norm(msg.content))


# ---------------------------------------------------------------------------
# Discord client wiring
# ---------------------------------------------------------------------------
intents = discord.Intents.default()
intents.message_content = True   # enable in Developer Portal too
intents.members = True           # enable in Developer Portal too

client = discord.Client(intents=intents)


@client.event
async def on_ready():
    log.info("MANDAR SUPPORT online as %s", client.user)
    avatar_path = os.path.join(BASE_DIR, CFG.get("avatar_file", "avatar.png"))
    if CFG.get("set_avatar_on_startup") and os.path.exists(avatar_path):
        try:
            with open(avatar_path, "rb") as f:
                await client.user.edit(avatar=f.read())
            log.info("avatar applied")
        except Exception as exc:
            log.warning("avatar set failed (rate limit is fine to ignore): %s", exc)
    for guild in client.guilds:
        owner = await resolve_owner(guild)
        log.info("guild %s | owner resolved: %s", guild.name, owner)
        await send_startup_notice(guild)
        for ch in guild.text_channels:
            if is_ticket_instance(ch):
                _schedule_ticket_sweep(ch)


@client.event
async def on_guild_channel_create(channel):
    # New ticket opened: if it is still empty after the configured window,
    # the sweep explains why and deletes it.
    if getattr(channel, "guild", None) and is_ticket_instance(channel):
        _schedule_ticket_sweep(channel)


@client.event
async def on_message(msg):
    try:
        await handle_message(msg)
    except Exception:
        log.exception("error handling message %s", getattr(msg, "id", "?"))


# ---------------------------------------------------------------------------
# Tiny HTTP server so the host (Render) sees an open port + keep-alive pings
# ---------------------------------------------------------------------------
async def health(_request):
    return web.Response(text="MANDAR SUPPORT OK")


async def main():
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        try:
            with open(os.path.join(BASE_DIR, "token.txt"), encoding="utf-8") as f:
                token = f.read().strip()
        except OSError:
            pass
    if not token:
        raise SystemExit("DISCORD_TOKEN environment variable is not set")

    # Optional health endpoint (keeps web hosts like Render happy). Never let
    # a blocked or taken port kill the bot on hosts without web ports.
    try:
        app = web.Application()
        app.router.add_get("/", health)
        runner = web.AppRunner(app)
        await runner.setup()
        port = int(os.environ.get("PORT", "10000"))
        await web.TCPSite(runner, "0.0.0.0", port).start()
        log.info("health endpoint on :%s", port)
    except Exception as exc:
        log.warning("health endpoint disabled: %s", exc)

    if CFG["stats"].get("enabled", True):
        asyncio.create_task(_weekly_stats_loop())

    asyncio.create_task(_stale_ticket_sweep())

    await client.start(token)


if __name__ == "__main__":
    asyncio.run(main())
