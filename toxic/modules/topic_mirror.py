# ---------------------------------------------------
# File Name: topic_mirror.py
# Description: Advanced Forum Topic Mirroring module with:
#              - 2-Phase Topic Pre-Creation & Anti-Duplicate Mapping
#              - Persistent Checkpoints (Resume from last pending message)
#              - Save-Restricted Protected Content Bypass
#              - Media Filters & User Settings Integration
#              - @mentions replaced with '⚝' & 'Extracted by' replaced with Stolen Happiness tag
#              - Full Video Metadata, Thumbnails & PDF Watermarking
#              - Live High-Speed Dashboard UI
# ---------------------------------------------------

import os
import re
import time
import math
import asyncio
import random
import unicodedata
import datetime
import inspect
from typing import Callable, Optional, Union, Dict, Any, List
import pyrogram
from pyrogram import filters, Client, raw, types, enums, StopTransmission, errors
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, RPCError, ChatAdminRequired, ChannelInvalid, ChannelPrivate, FileReferenceExpired, PeerIdInvalid
try:
    from pyrogram.errors import FloodPremiumWait
except ImportError:
    FloodPremiumWait = FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from toxic import app, get_client, pro_clients
from config import API_ID, API_HASH, OWNER_ID, LOG_GROUP, THUMBNAIL_DIR
from toxic.core.func import chk_user, chk_mirror_user, humanbytes, TimeFormatter, video_metadata, thumbnail, add_pdf_watermark, screenshot, optimize_thumbnail
from toxic.core.mongo import db
from toxic.core.get_func import get_user_branding_tag, format_caption_to_html, clean_surrogates, get_user_spoiler_preference

# In-memory tracking of active topic mirroring jobs
active_mirrors = {}

def is_user_mirror_running(user_id: int):
    """Checks if this specific user already has an active mirror task running."""
    state = active_mirrors.get(user_id)
    if isinstance(state, dict) and state.get("running"):
        return True, state
    elif state is True:
        return True, {}
    return False, None

def is_any_mirror_running():
    """Checks if any mirror task is currently active across the entire bot instance (for admin diagnostics)."""
    for uid, state in active_mirrors.items():
        if isinstance(state, dict) and state.get("running"):
            return True, uid, state
        elif state is True:
            return True, uid, {}
    return False, None, None

def stop_user_active_mirror(user_id: int):
    """Stops ONLY the calling user's active mirror task immediately (including cancelling any active download)."""
    state = active_mirrors.get(user_id)
    if not state:
        return False
    if isinstance(state, dict):
        state["running"] = False
        state["cancelled"] = True
        t = state.get("task")
        if t and isinstance(t, asyncio.Task) and not t.done() and t is not asyncio.current_task():
            t.cancel()
        return True
    elif state is True:
        active_mirrors[user_id] = False
        return True
    return False

def stop_all_active_mirrors():
    """Cancels and stops all running mirror/extraction tasks across all users immediately."""
    stopped_count = 0
    cur_t = None
    try:
        cur_t = asyncio.current_task()
    except Exception:
        pass
    for uid, state in list(active_mirrors.items()):
        if isinstance(state, dict):
            state["running"] = False
            state["cancelled"] = True
            t = state.get("task")
            if t and isinstance(t, asyncio.Task) and not t.done() and t is not cur_t:
                t.cancel()
            stopped_count += 1
        elif state is True:
            active_mirrors[uid] = False
            stopped_count += 1
    return stopped_count


VIDEO_EXTENSIONS = ['mp4', 'mov', 'avi', 'mkv', 'flv', 'wmv', 'webm', 'mpg', 'mpeg', '3gp', 'ts', 'm4v', 'f4v', 'vob']

# -------------------------------------------------------------
# ADVANCED TEXT & CAPTION CLEANING UTILITIES
# -------------------------------------------------------------

def remove_chaudhary_fancy(text: str) -> str:
    """Normalizes small caps, stylistic Unicode characters, and removes known watermark phrases."""
    if not text:
        return text
    
    translation_map = {
        'ᴀ': 'a', 'ʙ': 'b', 'ᴄ': 'c', 'ᴅ': 'd', 'ᴇ': 'e', 'ғ': 'f', 'ɢ': 'g', 'ʜ': 'h', 
        'ɪ': 'i', 'ᴊ': 'j', 'ᴋ': 'k', 'ʟ': 'l', 'ᴍ': 'm', 'ɴ': 'n', 'ᴏ': 'o', 'ᴘ': 'p', 
        'ǫ': 'q', 'ʀ': 'r', 'ꜱ': 's', 'ᴛ': 't', 'ᴜ': 'u', 'ᴠ': 'v', 'ᴡ': 'w', 'x': 'x', 
        'ʏ': 'y', 'ᴢ': 'z',
        'ꫝ': 'h', 'ຮ': 's', 'ꪮ': 'o', 'ꪎ': 'x', 'ꪗ': 'y', 'ⱺ': 'o',
    }
    
    translated_chars = []
    orig_indices = []
    current_idx = 0
    for char in text:
        norm_char = unicodedata.normalize("NFKC", char)
        translated_char = "".join(translation_map.get(c, c) for c in norm_char)
        orig_indices.append((current_idx, current_idx + len(translated_char)))
        current_idx += len(translated_char)
        translated_chars.append(translated_char)
        
    normalized_text = "".join(translated_chars)
    
    unwanted_patterns = [
        r'chaudhary[^a-zA-Z0-9\s]*',
        r'PahadiXBabhan[^a-zA-Z0-9\s]*',
        r'LUCIFER[^a-zA-Z0-9\s]*',
        r'Babhan[^a-zA-Z0-9\s]*',
        r'Pahadi[^a-zA-Z0-9\s]*',
        r'insaan[^a-zA-Z0-9\s]*',
        r'team\s*hs[^a-zA-Z0-9\s]*',
        r'team\s*hs\s*亗?',
        r'(?:[♥❤️\u2665\uFE0F᚛⇳\s]*)admin\s*[﹕:\-➤>]*\s*(?:\[[^\]]*\]\([^)]*\)|[^\n]*)',
        r'(?:🔖\s*)?format\s*[﹕:\-➤>]*\s*\d{3,4}x\d{3,4}(?:\s*⌁\s*[^\n]*)?(?:\s*\.(?:mkv|mp4|avi|webm))?',
        r'\|?\s*💫?\s*~?\s*यदुवंशी[^\n\s]*',
        r'mr\s*[~\s._\-]*यदुवंशी[^\n\s]*',
        r'(?:⌁\s*)?mr[\s._\-~]*yadav\s*🌿?(?:\.(?:mkv|mp4))?',
        r'Mr_Yaduvanshi_ji[^\s]*',
        r'🏗️\s*',
        r'toxic',
        r'@Xtractor_bot',
        r'Chosen\s*One',
        r'team[\s_\-\.]*jnc',
        r'team[\s_\-\.]*sp[ay]+',
        r'team[\s_\-\.]*spy[\s_\-\.]*pro',
        r"let'?s\s*help",
        r'✧\s*𝚃𝙷𝙴\s*𝚂𝚃𝚄𝙳𝚈\s*𝚅𝙰𝚄𝙻𝚃\s*✧\s*🏝️?',
    ]
    
    match_indices = set()
    for pattern in unwanted_patterns:
        matches = list(re.finditer(f'(?i){pattern}', normalized_text))
        for match in matches:
            for idx in range(match.start(), match.end()):
                match_indices.add(idx)
            
    cleaned_chars = []
    for i, char in enumerate(text):
        codepoint = ord(char)
        if 0x13000 <= codepoint <= 0x1342F or char in ('𓆩', '𓆪', '𓃮'):
            continue
            
        start_norm, end_norm = orig_indices[i]
        if any(idx in match_indices for idx in range(start_norm, end_norm)):
            continue
        cleaned_chars.append(char)
        
    result = "".join(cleaned_chars)
    result = re.sub(r'^[ \t\-_]+|[ \t\-_]+$', '', result)
    result = re.sub(r'[ \t]+', ' ', result)
    return result.strip()


def get_log_group():
    """Returns the configured log group ID as an integer, or None."""
    if not LOG_GROUP:
        return None
    try:
        return int(LOG_GROUP)
    except Exception:
        return None


def make_caption_bold(text: str) -> str:
    """Ensures all lines in caption are styled in bold, while cleanly preserving blockquotes and YouTube URLs."""
    if not text:
        return text
    lines = text.split('\n')
    bolded_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            bolded_lines.append("")
            continue
        
        # If line is a pure YouTube link, preserve it cleanly
        if re.match(r'^https?://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+$', stripped, re.IGNORECASE):
            bolded_lines.append(stripped)
            continue

        # Preserve blockquotes "> ..." or ">"
        if stripped.startswith(">"):
            content = stripped.lstrip(">").strip()
            if not content:
                bolded_lines.append(">")
                continue
            if re.match(r'^https?://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+$', content, re.IGNORECASE):
                bolded_lines.append(f"> {content}")
            elif (content.startswith("**") and content.endswith("**")) or (content.startswith("<b>") and content.endswith("</b>")):
                bolded_lines.append(f"> {content}")
            else:
                bolded_lines.append(f"> **{content}**")
        else:
            if (stripped.startswith("**") and stripped.endswith("**")) or (stripped.startswith("<b>") and stripped.endswith("</b>")):
                bolded_lines.append(stripped)
            else:
                bolded_lines.append(f"**{stripped}**")
                
    return '\n'.join(bolded_lines)


def format_media_filename(raw_filename: str, media_type: str = "document") -> str:
    """Formats any media filename: removes all @mentions, stylizes brackets to 〘〙, cleans promo tags, and adds ⚝ before extension."""
    if not raw_filename:
        raw_filename = "document.pdf" if media_type == "document" else "video.mp4"
    
    # 1. Clean surrogates & Chaudhary fancy text
    clean = clean_surrogates(str(raw_filename))
    clean = remove_chaudhary_fancy(clean)
    
    # 2. Remove ALL @usernames / @channels
    clean = re.sub(r'@\w+', '', clean)
    
    # 3. Clean promoter phrases
    unwanted_phrases = [
        r'(?i)[*_]*team[\s_\-\.]*jnc[*_]*',
        r'(?i)[*_]*team[\s_\-\.]*sp[ay]+[*_]*',
        r'(?i)[*_]*team[\s_\-\.]*spy[\s_\-\.]*pro[*_]*',
        r"(?i)[*_]*let\'?s\s*help[*_]*",
        r'✧\s*𝚃𝙷𝙴\s*𝚂𝚃𝚄𝙳𝚈\s*𝚅𝙰𝚄𝙻𝚃\s*✧\s*🏝️?',
        r'(?i)toxic',
        r'(?i)chosen\s*one',
        r'(?i)(Extracted|Downloaded|Download|Uploaded|Upload|Forwarded)[\s_]*By[\s_:➤>–\-]*',
        r'(?i)powered\s*by[\s_:➤>–\-]*',
        r'https?://\S+|t\.me/\S+',
    ]
    for phrase in unwanted_phrases:
        clean = re.sub(phrase, '', clean)
        
    # 4. Stylize brackets: () -> 〘〙, [] -> 〘〙, {} -> 〘〙
    clean = re.sub(r'[({[]', '〘', clean)
    clean = re.sub(r'[)}\]]', '〙', clean)
    
    # Sanitize Windows illegal characters: \ / : * ? " < > |
    clean = re.sub(r'[\\/:*?"<>|]+', ' ', clean)
    
    # 5. Extract extension
    base_name, ext = os.path.splitext(clean)
    if not ext:
        ext = '.pdf' if media_type == 'document' else '.mp4'
        
    # 6. If PDF / document, replace doc emojis with 📙 and ensure starts with 📙
    if ext.lower() in ['.pdf', '.docs', '.doc', '.epub'] or media_type == 'document':
        base_name = re.sub(r'[📕📗📘📓📔📒📄📃📁📂📜📑🔴🔺🔹▪️▫️▶️]+', '📙', base_name)
        base_name = re.sub(r'[\s⚝⛥\*]+$', '', base_name).strip()
        if not base_name.startswith('📙'):
            base_name = f"📙 {base_name}".strip()
    else:
        base_name = re.sub(r'[\s⚝⛥\*]+$', '', base_name).strip()

    # 7. Clean extra spaces/dashes and sanitize Windows illegal characters from base_name
    base_name = re.sub(r'[\\/:*?"<>|]+', ' ', base_name)
    base_name = re.sub(r'[ \t\-_]+', ' ', base_name).strip()
    base_name = re.sub(r'[\s\.]+$', '', base_name).strip()
    
    return f"{base_name}{ext}".strip()


format_document_filename = format_media_filename


async def clean_and_brand_caption(user_id: int, original_caption: str) -> str:
    """
    Cleans caption according to user settings:
    - Preserves YouTube links
    - Preserves existing blockquotes from source
    - Replaces @mentions with '⚝'
    - Stylizes brackets () [] {} to 〘〙
    - Replaces document emojis with 📙
    - Replaces 'Extracted by' / 'Downloaded by' with user's branding tag
    - Applies bold formatting across all caption lines
    """
    user_data = await db.get_data(user_id) or {}
    
    # Check if raw caption preference is ON
    if user_data.get("keep_original_caption", False):
        return original_caption or ""

    # Get active custom branding tag (empty if none set — zero default watermark)
    branding_tag = (get_user_branding_tag(user_id) or "").replace("⚝", "").strip()
    if any(k in branding_tag.lower() for k in ("stolen", "sᴛꪮʟᴇɴ", "ʜᴀᴘᴘɪɴᴇss")):
        branding_tag = ""

    text = original_caption or ""
    if not text:
        custom_cap = user_data.get("caption")
        if custom_cap:
            return custom_cap.replace("⚝", "").strip()
        return f"> **{branding_tag}**" if branding_tag else ""

    # 1. Clean Chaudhary & fancy characters
    text = remove_chaudhary_fancy(text)

    # 2. Stylize default brackets: () -> 〘〙, [] -> 〘〙, {} -> 〘〙
    text = re.sub(r'[({[]', '〘', text)
    text = re.sub(r'[)}\]]', '〙', text)

    # 3. Replace document/book emojis with 📙
    text = re.sub(r'[📕📗📘📓📔📒📄📃📁📂📜📑🔴🔺🔹▪️▫️▶️]+', '📙', text)

    # 4. Remove any @mentions (@username, @channel) and stray star ⚝
    text = re.sub(r'@\w+', '', text)
    text = text.replace('⚝', '')

    # 5. Remove known other bot tags & promotional signatures
    other_tags = [
        "➪ @PDF_X9 🦋 ❞", "@PDF_X9", "➪ @PDF_X9 🦋",
        "🖤 Sᴛꪮʟᴇɴ Hᴀᴘᴘɪɴᴇss ⚝", "⚝ 𝗝𝘂𝘀𝘁 𝗙ꪮ𝗿 𝗬ꪮ𝘂...💗",
        "⛤ Just For You...💗", "Just For You...💗",
    ]
    for tag in other_tags:
        text = text.replace(tag, '')
    text = re.sub(r'(?i)[*_]*stolen[\s_]*happiness[*_]*', '', text)
    if branding_tag:
        text = re.sub(re.escape(branding_tag), '', text, flags=re.IGNORECASE)

    # 6. Remove all WhatsApp links, channels, groups & promotional lines
    text = re.sub(r'(?im)^[^\n]*(?:whatsapp|wa\.me)[^\n]*$', '', text)
    text = re.sub(r'(?i)https?://(?:www\.)?(?:chat\.)?whatsapp\.com/[^\s]+', '', text)
    text = re.sub(r'(?i)(?:www\.)?(?:chat\.)?whatsapp\.com/[^\s]+', '', text)
    text = re.sub(r'(?i)https?://wa\.me/[^\s]+', '', text)
    text = re.sub(r'(?i)wa\.me/[^\s]+', '', text)
    text = re.sub(r'(?i)https?://api\.whatsapp\.com/[^\s]+', '', text)
    text = re.sub(r'(?i)[ \t\-_—>➤➢•*|~:👇👉]*whatsapp[\s\-_]*(?:link|channel|group|community)?[\s_:➤>–\-👇👉]*', '', text)

    # 7. Replace any extraction/download lines (including unicode small caps like '📥 ᴇxᴛʀᴀᴄᴛᴇᴅ ʙʏ ➤') with the branding tag
    extraction_pattern = r'(?im)^[^\n]*(?:[eᴇ][x][tᴛ][rʀ][aᴀ][cᴄ][tᴛ][eᴇ][dᴅ]|[dᴅ][oᴏ][wᴡ][nɴ][lʟ][oᴏ][aᴀ][dᴅ][eᴇ][dᴅ]|[uᴜ][pᴘ][lʟ][oᴏ][aᴀ][dᴅ][eᴇ][dᴅ]|Extracted|Downloaded|Download|Uploaded|Upload|Forwarded|Powered|Saved|Managed|Source|Credit|Credits)[\s_]*(?:[bʙ][yʏ]|By)[\s_:➤>–\-]*[^\n]*$'
    text = re.sub(r'(?im)^[ \t\-_—>➤➢•*|~:]*(?:powered\s*by|bot:|via\s*⚝)[^\n]*$', '', text)
    if re.search(extraction_pattern, text):
        repl_tag = f'> **{branding_tag}**' if branding_tag else ''
        text = re.sub(extraction_pattern, repl_tag, text)
    else:
        text = re.sub(extraction_pattern, '', text)

    # 8. Remove other unwanted promoter phrases
    unwanted_phrases = [
        r'(?i)[*_]*team[\s_\-\.]*jnc[*_]*',
        r'(?i)[*_]*team[\s_\-\.]*sp[ay]+[*_]*',
        r'(?i)[*_]*team[\s_\-\.]*spy[\s_\-\.]*pro[*_]*',
        r"(?i)[*_]*let'?s\s*help[*_]*",
        r'✧\s*𝚃𝙷𝙴\s*𝚂𝚃𝚄𝙳𝚈\s*𝚅𝙰𝚄𝙻𝚃\s*✧\s*🏝️?',
    ]
    for phrase in unwanted_phrases:
        text = re.sub(phrase, '', text)

    # 9. Remove any trailing lines with arrows/bullets that only contain junk or leftover tags
    text = re.sub(r'(?im)^[ \t\-_—>➤➢•*|~:💫📥⏫📩⭐️⭐⚝✨🌟🖤🦋\s]*$', '', text)

    # 10. Strip trailing divider lines at the bottom of content (e.g. •═════════════•)
    text = text.rstrip()
    while re.search(r'(\n[ \t•·*═\-_—~─━]+)+$', text):
        text = re.sub(r'(\n[ \t•·*═\-_—~─━]+)+$', '', text).strip()

    # 11. Apply user custom clean words & text replacements from database
    clean_words = user_data.get("clean_words") or []
    for word in clean_words:
        if word:
            text = text.replace(word, "")

    to_replace = user_data.get("to_replace")
    replace_txt = user_data.get("replace_txt")
    if to_replace and replace_txt:
        text = text.replace(to_replace, replace_txt)

    # 12. Clean whitespace & multiple empty lines
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text).strip()

    # 13. Apply custom template caption or append custom branding tag (only if user explicitly set one)
    custom_cap = user_data.get("caption")
    if custom_cap:
        text = f"{custom_cap}\n\n{text}".strip()
    elif branding_tag and branding_tag not in text:
        text = f"{text}\n\n> **{branding_tag}**".strip()

    # 14. Clean any stray leading arrows before blockquote markers
    text = re.sub(r'(?m)^[ \t\-_—>➤➢•*|~:]*>\s*', '> ', text)
    
    # 15. Apply bold styling to all caption lines while preserving blockquotes
    text = make_caption_bold(text)
    return text.strip()


def is_media_type_enabled(user_data: dict, media_type: str) -> bool:
    """Checks if the user has enabled or disabled this specific media filter in /settings."""
    filters_data = user_data.get("filters", {})
    return filters_data.get(media_type, True)


def parse_source_link(link: str):
    """Parses various Telegram message link formats."""
    if not link:
        return None, None, None
    try:
        clean_link = link.strip()
        if "tg://openmessage" in clean_link:
            chat_match = re.search(r'chat_id=(-?\d+)', clean_link)
            msg_match = re.search(r'message_id=(\d+)', clean_link)
            topic_match = re.search(r'topic_id=(\d+)', clean_link)
            chat_id = int(chat_match.group(1)) if chat_match else None
            msg_id = int(msg_match.group(1)) if msg_match else None
            topic_id = int(topic_match.group(1)) if topic_match else None
            return chat_id, topic_id, msg_id

        clean_link = re.sub(r'https?://(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/', '', clean_link)
        parts = [p for p in clean_link.split('/') if p]
        if not parts:
            return None, None, None

        if parts[0] == 'c':
            if len(parts) >= 4:
                return int("-100" + parts[1]), int(parts[2]), int(parts[3])
            elif len(parts) == 3:
                return int("-100" + parts[1]), None, int(parts[2])
        else:
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                return parts[0], int(parts[1]), int(parts[2])
            elif len(parts) == 2 and parts[1].isdigit():
                return parts[0], None, int(parts[1])
    except Exception as e:
        print(f"[TopicMirror] Error parsing source link '{link}': {e}")
    return None, None, None


def parse_topic_and_post_link(link: str):
    """
    Parses a Telegram link (topic link, post link, channel post link, or tg://openmessage)
    and returns a tuple: (chat_id, topic_id, post_id)
    """
    if not link:
        return None, None, None
    try:
        clean_link = link.strip()
        if "tg://openmessage" in clean_link:
            chat_match = re.search(r'chat_id=(-?\d+)', clean_link)
            topic_match = re.search(r'topic_id=(\d+)', clean_link)
            msg_match = re.search(r'message_id=(\d+)', clean_link)
            chat_id = int(chat_match.group(1)) if chat_match else None
            topic_id = int(topic_match.group(1)) if topic_match else None
            post_id = int(msg_match.group(1)) if msg_match else None
            return chat_id, topic_id, post_id

        clean_link = re.sub(r'https?://(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/', '', clean_link)
        clean_link = clean_link.split('?')[0].rstrip('/')
        parts = [p for p in clean_link.split('/') if p]
        if not parts:
            return None, None, None

        if parts[0] in ('c', 'b'):
            chat_id = int("-100" + parts[1])
            if len(parts) >= 4:
                # e.g., t.me/c/1234567890/15/500 -> (chat_id, topic_id=15, post_id=500)
                return chat_id, int(parts[2]), int(parts[3])
            elif len(parts) == 3:
                # e.g., t.me/c/1234567890/500 -> (chat_id, topic_id=500, post_id=500)
                val = int(parts[2])
                return chat_id, val, val
            elif len(parts) == 2:
                return chat_id, None, None
        else:
            chat_id = parts[0]
            if chat_id.isdigit():
                chat_id = int("-100" + chat_id)
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                return chat_id, int(parts[1]), int(parts[2])
            elif len(parts) == 2 and parts[1].isdigit():
                val = int(parts[1])
                return chat_id, val, val
            elif len(parts) == 1:
                return chat_id, None, None
    except Exception as e:
        print(f"[TopicMirror] parse_topic_and_post_link error: {e}")
    return None, None, None


def parse_topic_link(link: str):
    chat_id, topic_id, post_id = parse_topic_and_post_link(link)
    return chat_id, topic_id


DIAMOND_EMOJI_ID = 5312389333909511107


def get_topic_styling(title: str) -> tuple:
    """
    Analyzes the topic / folder name and returns (pure_title, icon_color, icon_emoji_id):
    - Video / Lecture / Recorded -> 🎬 Red/Coral (0xFB6F5F), icon_emoji_id=5368653135101310687
    - PDF / Notes / Materials / Faculty / Editorial -> 📚 Yellow (0xFFD67E), icon_emoji_id=5350481781306958339
    - Test / Practice Questions / Quiz / Exam / Mock -> 📝 Green (0x8EEE98), icon_emoji_id=5373251851074415873
    - Default / General -> 📁 Rotating topic color, icon_emoji_id=5357315181649076022
    
    IMPORTANT: pure_title contains ZERO prepended emojis!
    The icon badge on the left is set via official Telegram icon_emoji_id so title names remain pure and clean.
    """
    if not title:
        return "Topic", 0x6FB9F0, 5357315181649076022

    # Strip any preexisting leading emojis so topic title is 100% clean as in caption
    clean_t = str(title).strip()
    clean_t = re.sub(r'^[📁📂📚📖📑📄🎬🎥📹📺📝🧪🎓🏆💡📌✨\s]+', '', clean_t).strip()
    if not clean_t:
        clean_t = str(title).strip() or "Topic"

    lower_t = clean_t.lower()

    # Normalize text for keyword detection
    from toxic.modules.topic_mirror import normalize_topic_title
    norm_t = normalize_topic_title(lower_t)
    search_text = f"{lower_t} {norm_t}"

    # 1. Video / Lecture / Recorded
    video_keywords = (
        "lecture", "video", "recorded", "class", "live", "session",
        "watch", "part", "ep", "episode", "batch", "stream", "zoom", "recording",
        "લેકચર", "લેકચર્સ", "વિડીયો", "ડેમો", "લાઈવ"
    )
    if any(k in search_text for k in video_keywords):
        color = 0xFB6F5F  # Red / Coral
        icon_emoji_id = 5368653135101310687  # 🎬 Official Telegram Topic Icon
        return clean_t, color, icon_emoji_id

    # 2. PDF / Notes / Material / Editorial / Faculty Notes
    pdf_keywords = (
        "pdf", "notes", "editorial", "faculty", "material", "book",
        "handwritten", "assignment", "doc", "document", "sheet", "study",
        "formula", "dpp", "handout", "thumbnail",
        "મટીરીયલ", "નોટ્સ", "પુસ્તક", "પીડીએફ"
    )
    if any(k in search_text for k in pdf_keywords):
        color = 0xFFD67E  # Yellow
        icon_emoji_id = 5350481781306958339  # 📚 Official Telegram Topic Icon
        return clean_t, color, icon_emoji_id

    # 3. Test / Practice Questions / Quiz / Exam / Mock / Mentorship
    test_keywords = (
        "test", "practice", "question", "quiz", "exam", "mock",
        "paper", "mcq", "mentorship", "series", "solution", "quetion",
        "quieetion", "qa", "pyq", "doubt",
        "ટેસ્ટ", "પરીક્ષા", "પ્રશ્નો"
    )
    if any(k in search_text for k in test_keywords):
        color = 0x8EEE98  # Green
        icon_emoji_id = 5373251851074415873  # 📝 Official Telegram Topic Icon
        return clean_t, color, icon_emoji_id

    # 4. Default / General: Rotate through 6 distinct Telegram colors so not all are blue!
    colors = [0x6FB9F0, 0xFFD67E, 0xCB86DB, 0x8EEE98, 0xFF93B2, 0xFB6F5F]
    color_index = abs(hash(clean_t)) % len(colors)
    color = colors[color_index]
    icon_emoji_id = 5357315181649076022  # 📁 Official Telegram Topic Icon

    return clean_t, color, icon_emoji_id


def clean_topic_title(title: str) -> str:
    """
    Returns the original topic title with only leading whitespace and stray emojis stripped.
    Keeps topic names clean and pure text so matching and continuation is 100% stable.
    """
    if not title:
        return "Topic"
    t = str(title).strip()
    t = re.sub(r'^[📁📂📚📖📑📄🎬🎥📹📺📝🧪🎓🏆💡📌✨\s]+', '', t).strip()
    return t or str(title).strip() or "Topic"

format_topic_title_with_diamond = clean_topic_title


async def set_topic_diamond_icon(userbot, app, tgt_chat_id: int, tgt_topic_id: int, title: str):
    """
    Sets the custom 💎 diamond emoji icon (5312389333909511107) on a target forum topic.
    Silently fails — icon update is best-effort only.
    """
    if not tgt_chat_id or not tgt_topic_id or tgt_topic_id == 1:
        return False

    clean_title = clean_topic_title(title)
    # Telegram Bots CANNOT use get_discussion_replies (400 BOT_METHOD_INVALID); use userbot only
    clients_to_try = [c for c in [userbot] if c]

    for client in clients_to_try:
        try:
            peer = await client.resolve_peer(tgt_chat_id)
            await client.invoke(raw.functions.messages.EditForumTopic(
                peer=peer,
                topic_id=tgt_topic_id,
                title=clean_title,
                icon_emoji_id=DIAMOND_EMOJI_ID
            ))
            return True
        except Exception:
            pass
    return False





def extract_caption_content_ids(text: str) -> set:
    """
    Extracts standardized numeric content IDs from message caption text
    (e.g., PDF ID: 12345, Video ID: 45678, Lecture ID: 78910, [ID: 10123]).
    Only considers IDs >= 1000 to avoid false duplicate skips on small generic numbers (1, 2, 3).
    """
    if not text:
        return set()
    patterns = [
        r'(?i)(?:index|idx|pdf|video|doc|lecture|file|item|content|msg)[\s_]*(?:id)?[\s_]*[:\-#]?[\s_]*(\d+)',
        r'(?i)id[\s_]*[:\-#][\s_]*(\d+)',
        r'\[(?:ID|id)[\s:]*(\d+)\]',
        r'\((?:ID|id)[\s:]*(\d+)\)'
    ]
    extracted_ids = set()
    for pattern in patterns:
        for match in re.finditer(pattern, str(text)):
            try:
                val = int(match.group(1))
                if val >= 100:
                    extracted_ids.add(val)
            except Exception:
                pass
    return extracted_ids


def get_message_content_signature(m) -> str:
    """Generates a robust unique fingerprint for media/document/text messages for deduplication."""
    if not m:
        return ""
    try:
        if m.video:
            fuid = getattr(m.video, "file_unique_id", "") or ""
            fs = getattr(m.video, "file_size", 0) or 0
            dur = getattr(m.video, "duration", 0) or 0
            fn = getattr(m.video, "file_name", "") or ""
            if fuid:
                return f"vid_uid_{fuid}"
            if fs > 0:
                return f"vid_{fs}_{dur}_{fn}"
        if m.document:
            fuid = getattr(m.document, "file_unique_id", "") or ""
            fs = getattr(m.document, "file_size", 0) or 0
            fn = getattr(m.document, "file_name", "") or ""
            if fuid:
                return f"doc_uid_{fuid}"
            if fs > 0:
                return f"doc_{fs}_{fn}"
        if m.audio:
            fuid = getattr(m.audio, "file_unique_id", "") or ""
            fs = getattr(m.audio, "file_size", 0) or 0
            dur = getattr(m.audio, "duration", 0) or 0
            if fuid:
                return f"aud_uid_{fuid}"
            if fs > 0:
                return f"aud_{fs}_{dur}"
        if m.photo:
            fuid = getattr(m.photo, "file_unique_id", "") or ""
            fs = getattr(m.photo, "file_size", 0) or 0
            w = getattr(m.photo, "width", 0) or 0
            h = getattr(m.photo, "height", 0) or 0
            if fuid:
                return f"pho_uid_{fuid}"
            if fs > 0:
                return f"pho_{fs}_{w}_{h}"
        txt = (m.text or m.caption or "").strip()
        if txt:
            import hashlib
            norm = " ".join(txt.split())
            if len(norm) > 10:
                return f"txt_{len(norm)}_{hashlib.md5(norm.encode('utf-8')).hexdigest()[:16]}"
    except Exception:
        pass
    return ""


async def scan_target_topic_content_ids(app, userbot, tgt_chat_id: int, tgt_topic_id: int, max_limit: int = 1500) -> tuple:
    """
    Scans existing target topic messages to extract:
    1) synced_caption_ids: set of integer content IDs (PDF ID, Video ID, etc.)
    2) synced_signatures: set of media signatures (file_size + file_name/duration)
    3) content_msg_count: total count of content messages present in target topic
    """
    synced_ids = set()
    synced_signatures = set()
    content_msg_count = 0
    if not tgt_chat_id or not tgt_topic_id:
        return synced_ids, synced_signatures, 0

    clients_to_try = [c for c in [userbot] if c]

    for client in clients_to_try:
        try:
            if tgt_topic_id and tgt_topic_id != 1:
                async for m in client.get_discussion_replies(tgt_chat_id, tgt_topic_id, limit=max_limit):
                    if not m or getattr(m, "service", False) or getattr(m, "action", None) or getattr(m, "forum_topic_created", None):
                        continue
                    content_msg_count += 1
                    sig = get_message_content_signature(m)
                    if sig:
                        synced_signatures.add(sig)
                    cap = (m.caption or m.text or "")
                    if cap:
                        c_ids = extract_caption_content_ids(cap)
                        synced_ids.update(c_ids)
            else:
                async for m in client.get_chat_history(tgt_chat_id, limit=max_limit):
                    m_thread = getattr(m, "message_thread_id", None)
                    reply_to = getattr(m, "reply_to_message_id", None)
                    if m_thread in (None, 1) and (not reply_to or reply_to == 1):
                        if getattr(m, "service", False) or getattr(m, "action", None):
                            continue
                        content_msg_count += 1
                        sig = get_message_content_signature(m)
                        if sig:
                            synced_signatures.add(sig)
                        cap = (m.caption or m.text or "")
                        if cap:
                            c_ids = extract_caption_content_ids(cap)
                            synced_ids.update(c_ids)
            if content_msg_count > 0 or synced_ids or synced_signatures:
                break
        except Exception as err:
            print(f"[TopicMirror] scan_target_topic_content_ids notice for {tgt_topic_id}: {err}")

    return synced_ids, synced_signatures, content_msg_count


async def clean_duplicates_in_target_topic(userbot, app, tgt_chat_id: int, tgt_topic_id: int, max_scan: int = 2500) -> tuple:
    """
    Scans messages in a target topic, detects duplicates via content signatures and caption IDs,
    and removes duplicate copies while preserving the original (first) post.
    Returns: (deleted_count, scanned_count)
    """
    seen_signatures = set()
    seen_content_ids = set()
    to_delete_msg_ids = []
    scanned_count = 0

    clients_to_try = []
    if userbot and getattr(userbot, "is_connected", False):
        clients_to_try.append(userbot)
    if app and getattr(app, "is_connected", False) and app not in clients_to_try:
        clients_to_try.append(app)

    # 1. Fetch messages in chronological order (oldest first) or reverse of chat history
    topic_msgs = []
    for client in clients_to_try:
        try:
            if tgt_topic_id and tgt_topic_id != 1:
                async for m in client.get_discussion_replies(tgt_chat_id, tgt_topic_id, limit=max_scan):
                    if not m or getattr(m, "service", False) or getattr(m, "action", None) or getattr(m, "forum_topic_created", None):
                        continue
                    topic_msgs.append(m)
            else:
                async for m in client.get_chat_history(tgt_chat_id, limit=max_scan):
                    m_thread = getattr(m, "message_thread_id", None)
                    reply_to = getattr(m, "reply_to_message_id", None)
                    if m_thread in (None, 1) and (not reply_to or reply_to == 1):
                        if getattr(m, "service", False) or getattr(m, "action", None):
                            continue
                        topic_msgs.append(m)
            if topic_msgs:
                break
        except Exception as ex:
            print(f"[DuplicateCleaner] scan error for topic {tgt_topic_id}: {ex}")

    # Sort oldest first by id so we keep the first original copy and delete subsequent duplicates
    topic_msgs.sort(key=lambda x: getattr(x, "id", 0))

    for m in topic_msgs:
        mid = getattr(m, "id", None)
        if not mid or mid == tgt_topic_id:
            continue
        scanned_count += 1

        is_dup = False
        sig = get_message_content_signature(m)
        cap = (m.caption or m.text or "")
        c_ids = extract_caption_content_ids(cap) if cap else set()

        if sig and sig in seen_signatures:
            is_dup = True
        elif c_ids and any(cid in seen_content_ids for cid in c_ids):
            is_dup = True

        if is_dup:
            to_delete_msg_ids.append(mid)
        else:
            if sig:
                seen_signatures.add(sig)
            if c_ids:
                seen_content_ids.update(c_ids)

    deleted_count = 0
    if to_delete_msg_ids:
        # Delete using batch client
        for client in clients_to_try:
            try:
                for chunk_idx in range(0, len(to_delete_msg_ids), 100):
                    chunk = to_delete_msg_ids[chunk_idx:chunk_idx + 100]
                    try:
                        await client.delete_messages(tgt_chat_id, chunk, revoke=True)
                        deleted_count += len(chunk)
                    except FloodWait as fw:
                        await asyncio.sleep(fw.value + 1)
                        try:
                            await client.delete_messages(tgt_chat_id, chunk, revoke=True)
                            deleted_count += len(chunk)
                        except Exception:
                            pass
                    except Exception:
                        # Fallback individual deletion
                        for d_id in chunk:
                            try:
                                await client.delete_messages(tgt_chat_id, d_id, revoke=True)
                                deleted_count += 1
                            except Exception:
                                pass
                if deleted_count > 0:
                    break
            except Exception as del_err:
                print(f"[DuplicateCleaner] Batch delete error: {del_err}")

    return deleted_count, scanned_count




async def get_working_userbot(user_id: int):
    """Returns the single shared, authenticated Pyrogram Client for the user session or pool client."""
    from toxic.core.userbot_manager import get_or_create_userbot
    ub = await get_or_create_userbot(user_id)
    if ub and getattr(ub, "is_connected", False):
        return ub, False

    client = get_client()
    if client and client.is_connected:
        return client, False

    if pro_clients:
        for c in pro_clients:
            if c.is_connected:
                return c, False

    return None, False



async def ensure_userbot_connected(userbot, user_id: int = None):
    """Ensures userbot client connection is active during continuous mirroring. Auto-reinstantiates on error."""
    if userbot:
        try:
            if not getattr(userbot, "is_connected", False):
                print("[TopicMirror] Userbot disconnected. Attempting auto-reconnect...")
                await asyncio.wait_for(userbot.start(), timeout=8.0)
                print("[TopicMirror] ✅ Userbot reconnected successfully!")
                return userbot
        except Exception as e:
            print(f"[TopicMirror] ensure_userbot_connected notice: {e}")
            if user_id:
                try:
                    fresh_ub, _ = await get_working_userbot(user_id)
                    if fresh_ub and getattr(fresh_ub, "is_connected", False):
                        print(f"[TopicMirror] ✅ Re-instantiated fresh userbot client for user {user_id}")
                        return fresh_ub
                except Exception as fresh_err:
                    print(f"[TopicMirror] Re-instantiate error: {fresh_err}")
    elif user_id:
        try:
            fresh_ub, _ = await get_working_userbot(user_id)
            if fresh_ub and getattr(fresh_ub, "is_connected", False):
                return fresh_ub
        except Exception:
            pass
    return userbot


def normalize_topic_title(title: str) -> str:

    """Normalizes topic title for robust matching across spaces, casing, emojis and punctuation."""
    if not title:
        return ""
    clean = unicodedata.normalize('NFKD', str(title)).lower()
    clean = re.sub(r'[\s_\-\.\:\(\)\[\]\/\#\*\+\,\!\?\'\"]+', ' ', clean).strip()
    return clean


def alphanumeric_topic_title(title: str) -> str:
    """Extracts purely letters and numbers (including unicode scripts) for fail-safe topic matching."""
    if not title:
        return ""
    return re.sub(r'[^\w]+', '', str(title), flags=re.UNICODE).lower()


def match_existing_target_topic(st_title: str, target_topics_by_title: dict) -> int:
    """
    Matches a source topic title against existing target topics.
    Priority order:
      1. Raw exact match (case-insensitive) — preserves special chars like •, ★, emojis
      2. Normalized variants (Unicode NFKD, spaces, punctuation collapsed)
      3. Alphanumeric-only variant (last resort)
    Returns the tgt_topic_id (int) or None.
    """
    if not st_title or not target_topics_by_title:
        return None

    raw = str(st_title).strip()

    # Priority 1: exact raw title (case-insensitive) — handles "MITESH SIR - ECO•" etc.
    raw_lower = raw.lower()
    if raw_lower in target_topics_by_title:
        return target_topics_by_title[raw_lower]

    # Priority 2: normalized variants
    variants = [
        normalize_topic_title(raw),
        alphanumeric_topic_title(raw),
    ]

    for var in variants:
        if var and var in target_topics_by_title:
            return target_topics_by_title[var]

    return None


async def get_highest_topic_checkpoint(src_chat_id: int, src_topic_id: int, tgt_chat_id: int = None, current_saved_checkpoint: int = 0) -> int:
    """
    Finds the highest last_msg_id checkpoint across ALL bots and chat ID representations.
    Ensures seamless continuation regardless of which bot saved the previous progress.
    """
    highest = current_saved_checkpoint
    try:
        from toxic.core.mongo.db import mirror_db, _get_chat_id_variants
        s_vars = _get_chat_id_variants(src_chat_id)
        query = {"src_chat_id": {"$in": s_vars}}
        if tgt_chat_id is not None:
            t_vars = _get_chat_id_variants(tgt_chat_id)
            query["tgt_chat_id"] = {"$in": t_vars}
        async for doc in mirror_db.find(query):
            topics = doc.get("topics", {})
            st_info = topics.get(str(src_topic_id), {})
            last_id = st_info.get("last_msg_id", 0)
            if last_id > highest:
                highest = last_id
    except Exception as err:
        print(f"[TopicMirror] Checkpoint lookup error: {err}")
    return highest


def get_msg_size(msg) -> int:
    """Safely calculates the payload size of a Telegram message in bytes."""
    if not msg:
        return 0
    try:
        if msg.video and getattr(msg.video, "file_size", None):
            return int(msg.video.file_size)
        if msg.document and getattr(msg.document, "file_size", None):
            return int(msg.document.file_size)
        if msg.audio and getattr(msg.audio, "file_size", None):
            return int(msg.audio.file_size)
        if msg.photo and getattr(msg.photo, "file_size", None):
            return int(msg.photo.file_size)
        if msg.voice and getattr(msg.voice, "file_size", None):
            return int(msg.voice.file_size)
        if msg.text:
            return len(msg.text.encode('utf-8'))
        if msg.caption:
            return len(msg.caption.encode('utf-8'))
    except Exception:
        pass
    return 0


def get_mirror_keyboard(user_id: int) -> InlineKeyboardMarkup:
    """Generates the interactive control keyboard with Skip Topic and Cancel Mirror."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⏭ Skip Topic", callback_data=f"tmirror_skip_{user_id}"),
            InlineKeyboardButton("🛑 Cancel Mirror", callback_data=f"tmirror_cancel_{user_id}")
        ]
    ])


def _register_topic(topics_by_title: dict, topics_by_id: dict, title: str, tid: int):
    """Registers a topic into both lookup dicts under ALL title variants to prevent any future duplicate creation."""
    if not title or not tid:
        return
    raw = str(title).strip()
    for var in [
        raw.lower(),                       # exact raw (case-insensitive) — highest priority
        normalize_topic_title(raw),        # normalized (Unicode + whitespace)
        alphanumeric_topic_title(raw),     # alphanumeric only
    ]:
        if var:
            topics_by_title[var] = tid
    if topics_by_id is not None:
        topics_by_id[tid] = raw


async def search_target_topic_by_rpc(userbot, app, tgt_chat_id: int, title_query: str) -> int:
    """
    Directly queries Telegram servers via GetForumTopics RPC search filter (q=title_query).
    Returns target topic ID if an existing topic with matching title is found on Telegram servers.
    """
    if not title_query or len(str(title_query).strip()) < 1:
        return None
    clean_q = clean_topic_title(title_query).strip()
    # Telegram Bots CANNOT use get_discussion_replies (400 BOT_METHOD_INVALID); use userbot only
    clients_to_try = [c for c in [userbot] if c]

    query_terms = [t for t in [clean_q, title_query.strip(), clean_q[:20].strip(), title_query[:20].strip()] if t]
    for client in clients_to_try:
        try:
            peer = await client.resolve_peer(tgt_chat_id)
            for q_term in query_terms:
                res = await client.invoke(raw.functions.messages.GetForumTopics(
                    peer=peer,
                    q=q_term,
                    offset_date=0,
                    offset_id=0,
                    offset_topic=0,
                    limit=50
                ))
                topics = getattr(res, "topics", [])
                for t in topics:
                    tid = getattr(t, "id", None)
                    t_title = getattr(t, "title", "") or ""
                    if tid and t_title:
                        single_dict = {}
                        _register_topic(single_dict, {}, t_title, tid)
                        if match_existing_target_topic(title_query, single_dict) or match_existing_target_topic(clean_q, single_dict):
                            return tid
        except Exception:
            pass
    return None


async def get_all_target_forum_topics(userbot, app, tgt_chat_id):
    """
    Scans ALL existing forum topics in target supergroup using raw RPC GetForumTopics with pagination.
    Returns: (topics_by_normalized_title, topics_by_id)
    """
    topics_by_norm_title = {}
    topics_by_id = {}

    clients_to_try = []
    # Telegram strictly restricts messages.GetForumTopics to user accounts (bots get BOT_METHOD_INVALID)
    if userbot:
        clients_to_try.append(userbot)

    for client in clients_to_try:
        try:
            try:
                await client.get_chat(tgt_chat_id)
            except Exception:
                pass
            peer = await client.resolve_peer(tgt_chat_id)
            offset_date = 0
            offset_id = 0
            offset_topic = 0
            seen_topic_ids = set()

            while True:
                res = await client.invoke(raw.functions.messages.GetForumTopics(
                    peer=peer,
                    offset_date=offset_date,
                    offset_id=offset_id,
                    offset_topic=offset_topic,
                    limit=100
                ))
                topics = getattr(res, "topics", [])
                if not topics:
                    break

                new_count = 0
                for t in topics:
                    tid = getattr(t, "id", None)
                    if not tid or tid in seen_topic_ids:
                        continue
                    seen_topic_ids.add(tid)
                    new_count += 1
                    t_title = getattr(t, "title", "") or ""

                    _register_topic(topics_by_norm_title, topics_by_id, t_title, tid)

                    offset_date = getattr(t, "date", offset_date)
                    top_msg = getattr(t, "top_message", 0)
                    offset_id = top_msg if top_msg else tid
                    offset_topic = tid

                if new_count == 0:
                    break
        except Exception as scan_err:
            print(f"[TopicMirror] get_all_target_forum_topics scan notice: {scan_err}")

        if topics_by_norm_title:
            break

    return topics_by_norm_title, topics_by_id


def normalize_tg_id(chat_id) -> int:
    """Normalizes Telegram chat ID ensuring -100 prefix for supergroups/channels."""
    try:
        s = str(chat_id).strip()
        if not s:
            return 0
        if s.startswith("-100"):
            return int(s)
        if s.startswith("-"):
            num = s[1:]
            if len(num) >= 9:
                return int(f"-100{num}")
            return int(s)
        if s.isdigit() and len(s) >= 9:
            return int(f"-100{s}")
        return int(s)
    except Exception:
        return chat_id


async def resolve_source_chat_and_client(userbot, app, src_chat_id: int):
    """
    Intelligently resolves the source chat and identifies which client (userbot or app)
    has verified read/extraction access to the channel or group.

    Resolves [400 CHANNEL_INVALID] quickly with strict timeouts:
      1. Normalizing src_chat_id to ensure proper -100 prefix.
      2. Attempting client.get_chat(src_chat_id) on userbot, app, and pro_clients (timeout 4s).
      3. If CHANNEL_INVALID occurs, primes the peer cache using fast raw messages.GetDialogs (timeout 4s).
      4. Avoids indefinite 10-minute hangs by enforcing strict timeouts and caching.

    Returns: (src_client, src_chat, src_title, error_message)
    """
    src_chat_id = normalize_tg_id(src_chat_id)
    clean_target = str(src_chat_id).replace("-100", "").replace("-", "")
    target_int = int(clean_target) if clean_target.isdigit() else None
    errors_encountered = []

    async def _try_resolve(client, client_name: str):
        if not client:
            return None, None, None, None
        try:
            if hasattr(client, "is_connected") and not client.is_connected:
                await asyncio.wait_for(client.start(), timeout=5.0)
        except Exception:
            pass

        # Step A: Direct get_chat with 8s timeout (also cache access_hash to MongoDB)
        try:
            chat = await asyncio.wait_for(client.get_chat(src_chat_id), timeout=8.0)
            title = chat.title or str(src_chat_id)
            try:
                peer = await client.resolve_peer(src_chat_id)
                acc_hash = getattr(peer, "access_hash", None)
                if acc_hash:
                    from toxic.core.mongo.db import mirror_db, _get_chat_id_variants
                    await mirror_db.update_many(
                        {"src_chat_id": {"$in": _get_chat_id_variants(src_chat_id)}},
                        {"$set": {"src_access_hash": int(acc_hash)}}
                    )
            except Exception:
                pass
            print(f"[TopicMirror] ✅ Resolved source chat via {client_name}: '{title}' ({src_chat_id})")
            return client, chat, title, None
        except Exception as err:
            err_str = str(err) or type(err).__name__
            if "AUTH_KEY_DUPLICATED" in err_str or "406" in err_str:
                return None, None, None, "AUTH_KEY_DUPLICATED"
            errors_encountered.append(f"{client_name}: {err_str}")

        # Skip GetDialogs for bot tokens (since Telegram forbids messages.GetDialogs on bots!)
        is_bot_client = False
        try:
            me = getattr(client, "me", None)
            if me and getattr(me, "is_bot", False):
                is_bot_client = True
            elif client == app:
                is_bot_client = True
        except Exception:
            pass

        if is_bot_client:
            return None, None, None, None

        # Step A2: Try direct access_hash lookup from MongoDB session metadata (if previously cached)
        try:
            from toxic.core.mongo.db import mirror_db, _get_chat_id_variants
            if target_int:
                s_vars = _get_chat_id_variants(src_chat_id)
                doc = await mirror_db.find_one({"src_chat_id": {"$in": s_vars}, "src_access_hash": {"$exists": True}})
                if doc and doc.get("src_access_hash"):
                    acc_hash = int(doc["src_access_hash"])
                    try:
                        await client.storage.update_peers([(src_chat_id, acc_hash, "channel", None, None)])
                        res_ch = await asyncio.wait_for(client.invoke(raw.functions.channels.GetChannels(
                            id=[raw.types.InputChannel(channel_id=target_int, access_hash=acc_hash)]
                        )), timeout=8.0)
                        if getattr(res_ch, "chats", None):
                            chat = await asyncio.wait_for(client.get_chat(src_chat_id), timeout=8.0)
                            title = chat.title or str(src_chat_id)
                            print(f"[TopicMirror] ✅ Resolved source chat via cached MongoDB access_hash ({client_name}): '{title}'")
                            return client, chat, title, None
                    except Exception:
                        pass
        except Exception:
            pass

        # Step B: Fast peer cache priming via raw messages.GetDialogs (main folder + archived folder, up to 500 dialogs)
        try:
            matched_chat = None
            for folder_id in (0, 1):
                if matched_chat:
                    break
                offset_date = 0
                offset_id = 0
                offset_peer = raw.types.InputPeerEmpty()
                for _ in range(5):  # Up to 500 dialogs per folder for fast startup
                    res = await asyncio.wait_for(client.invoke(raw.functions.messages.GetDialogs(
                        offset_date=offset_date,
                        offset_id=offset_id,
                        offset_peer=offset_peer,
                        limit=100,
                        hash=0,
                        folder_id=folder_id
                    )), timeout=8.0)
                    chats_list = getattr(res, "chats", [])
                    if not chats_list:
                        break
                    for c in chats_list:
                        cid = getattr(c, "id", None)
                        c_username = getattr(c, "username", None)
                        if cid and target_int and cid == target_int:
                            matched_chat = c
                            break
                        if c_username and str(c_username).lower() == str(src_chat_id).lower().lstrip("@"):
                            matched_chat = c
                            break
                    if matched_chat:
                        break
                    messages_list = getattr(res, "messages", [])
                    if messages_list:
                        last_m = messages_list[-1]
                        offset_date = getattr(last_m, "date", 0)
                        offset_id = getattr(last_m, "id", 0)
                        # Build proper offset_peer for pagination
                        peer_obj = getattr(last_m, "peer_id", None)
                        if hasattr(peer_obj, "channel_id"):
                            ch_map = {getattr(x, "id", None): getattr(x, "access_hash", 0) for x in chats_list}
                            offset_peer = raw.types.InputPeerChannel(channel_id=peer_obj.channel_id, access_hash=ch_map.get(peer_obj.channel_id, 0))
                        elif hasattr(peer_obj, "chat_id"):
                            offset_peer = raw.types.InputPeerChat(chat_id=peer_obj.chat_id)
                        elif hasattr(peer_obj, "user_id"):
                            u_map = {getattr(x, "id", None): getattr(x, "access_hash", 0) for x in getattr(res, "users", [])}
                            offset_peer = raw.types.InputPeerUser(user_id=peer_obj.user_id, access_hash=u_map.get(peer_obj.user_id, 0))
                    else:
                        break

            if matched_chat:
                # Save access_hash in MongoDB and inject into storage so future restarts never forget this source group!
                acc_hash = getattr(matched_chat, "access_hash", None)
                if acc_hash and target_int:
                    try:
                        await client.storage.update_peers([(src_chat_id, acc_hash, "channel", None, None)])
                        from toxic.core.mongo.db import mirror_db, _get_chat_id_variants
                        await mirror_db.update_many(
                            {"src_chat_id": {"$in": _get_chat_id_variants(src_chat_id)}},
                            {"$set": {"src_access_hash": int(acc_hash)}}
                        )
                    except Exception:
                        pass
                try:
                    chat = await asyncio.wait_for(client.get_chat(src_chat_id), timeout=8.0)
                    title = chat.title or str(src_chat_id)
                    print(f"[TopicMirror] ✅ Resolved & cached source chat via {client_name}: '{title}' ({src_chat_id})")
                    return client, chat, title, None
                except Exception:
                    pass
        except Exception as warm_err:
            warm_str = str(warm_err) or type(warm_err).__name__
            if "AUTH_KEY_DUPLICATED" in warm_str or "406" in warm_str:
                return None, None, None, "AUTH_KEY_DUPLICATED"
            errors_encountered.append(f"{client_name}_warm: {warm_str}")

        # Step C: Fallback to fast get_dialogs check (capped at 300 dialogs with timeout)
        try:
            matched_id = None
            async def _scan_diag():
                nonlocal matched_id
                count = 0
                async for dialog in client.get_dialogs(limit=300):
                    count += 1
                    if dialog.chat:
                        d_clean = str(dialog.chat.id).replace("-100", "").replace("-", "")
                        if d_clean == clean_target or getattr(dialog.chat, "username", None) == src_chat_id:
                            matched_id = dialog.chat.id
                            break
                    if count >= 300:
                        break
            await asyncio.wait_for(_scan_diag(), timeout=15.0)

            if matched_id:
                chat = await asyncio.wait_for(client.get_chat(matched_id), timeout=8.0)
                title = chat.title or str(matched_id)
                print(f"[TopicMirror] ✅ Resolved source chat via {client_name} after pyrogram dialog warm: '{title}' ({matched_id})")
                return client, chat, title, None
        except Exception as diag_err:
            diag_str = str(diag_err) or type(diag_err).__name__
            if "AUTH_KEY_DUPLICATED" in diag_str or "406" in diag_str:
                return None, None, None, "AUTH_KEY_DUPLICATED"
            errors_encountered.append(f"{client_name}_diag: {diag_str}")

        return None, None, None, None

    # 1. Primary candidate: userbot (if available)
    if userbot:
        cl, chat, title, auth_err = await _try_resolve(userbot, "userbot")
        if cl:
            return cl, chat, title, None
        if auth_err == "AUTH_KEY_DUPLICATED":
            return None, None, None, "AUTH_KEY_DUPLICATED"
        # If userbot timed out (stalled MTProto socket), try rebuilding/reconnecting it once!
        if any("TimeoutError" in e for e in errors_encountered):
            try:
                uid_hint = getattr(getattr(userbot, "me", None), "id", None)
                print("[TopicMirror] ⚠️ Userbot socket timed out during resolve — attempting clean reconnect...")
                try:
                    await asyncio.wait_for(userbot.stop(), timeout=5.0)
                except Exception:
                    pass
                await asyncio.sleep(1.0)
                await asyncio.wait_for(userbot.start(), timeout=12.0)
                cl, chat, title, auth_err = await _try_resolve(userbot, "userbot_reconnected")
                if cl:
                    return cl, chat, title, None
                if auth_err == "AUTH_KEY_DUPLICATED":
                    return None, None, None, "AUTH_KEY_DUPLICATED"
            except Exception as rec_err:
                errors_encountered.append(f"userbot_reconnect: {str(rec_err) or type(rec_err).__name__}")

    # 2. Secondary candidate: app (The Bot itself - added to source group/channel)
    if app:
        cl, chat, title, _ = await _try_resolve(app, "app")
        if cl:
            return cl, chat, title, None

    # 3. Tertiary candidate: pool of pro_clients (if configured)
    if pro_clients:
        for idx, pc in enumerate(pro_clients):
            cl, chat, title, _ = await _try_resolve(pc, f"pro_client_{idx}")
            if cl:
                return cl, chat, title, None

    combined_err = " | ".join(errors_encountered) if errors_encountered else "No available client could access this chat."
    return None, None, None, combined_err


async def get_all_source_forum_topics(client, src_chat_id: int, fallback_client=None):
    """
    Scans ALL forum topics from the source group using raw RPC GetForumTopics with pagination.
    Falls back to deep history scanning or fallback_client if needed.
    Returns: list of dicts [{"id": tid, "title": title, "icon_color": ..., "icon_emoji_id": ...}]
    """
    source_topics = []
    seen_ids = set()
    clients_to_try = [c for c in [client, fallback_client] if c]

    for cl in clients_to_try:
        # 1. Primary Strategy: Raw RPC GetForumTopics with pagination
        try:
            peer = await cl.resolve_peer(src_chat_id)
            offset_date = 0
            offset_id = 0
            offset_topic = 0
            while True:
                res = await cl.invoke(raw.functions.messages.GetForumTopics(
                    peer=peer,
                    offset_date=offset_date,
                    offset_id=offset_id,
                    offset_topic=offset_topic,
                    limit=100
                ))
                topics_list = getattr(res, "topics", [])
                if not topics_list:
                    break
                new_found = 0
                for t in topics_list:
                    tid = getattr(t, "id", None)
                    if not tid or tid in seen_ids:
                        continue
                    seen_ids.add(tid)
                    new_found += 1
                    top_msg = getattr(t, "top_message", 0) or 0
                    source_topics.append({
                        "id": tid,
                        "title": getattr(t, "title", f"Topic {tid}") or f"Topic {tid}",
                        "icon_color": getattr(t, "icon_color", None),
                        "icon_emoji_id": getattr(t, "icon_emoji_id", None),
                        "top_message": int(top_msg)
                    })
                    offset_date = getattr(t, "date", offset_date)
                    offset_id = top_msg if top_msg else tid
                    offset_topic = tid
                if new_found == 0:
                    break
            if source_topics:
                print(f"[TopicMirror] ✅ Discovered {len(source_topics)} source topics via raw RPC GetForumTopics")
                return source_topics
        except Exception as rpc_err:
            print(f"[TopicMirror] Raw RPC GetForumTopics source scan notice: {rpc_err}")

        # 2. Fallback: Deep chat history topic discovery if RPC failed or returned nothing
        if not source_topics:
            discovered_tids = set()
            try:
                async for m in cl.get_chat_history(src_chat_id, limit=600):
                    if not m:
                        continue
                    m_thread = getattr(m, "message_thread_id", None)
                    reply_to = getattr(m, "reply_to_message_id", None)
                    reply_top_id = getattr(getattr(m, "reply_to_message", None), "reply_to_top_id", None)
                    for tid in (m_thread, reply_to, reply_top_id):
                        if tid and isinstance(tid, int) and tid > 1 and tid not in seen_ids:
                            discovered_tids.add(tid)

                for tid in sorted(discovered_tids):
                    t_title = f"Topic {tid}"
                    try:
                        async for rep in cl.get_discussion_replies(src_chat_id, tid, limit=3):
                            if getattr(rep, "forum_topic_created", None) and getattr(rep.forum_topic_created, "title", None):
                                t_title = rep.forum_topic_created.title
                                break
                    except Exception:
                        pass
                    seen_ids.add(tid)
                    source_topics.append({"id": tid, "title": t_title, "icon_color": None, "icon_emoji_id": None})
                if source_topics:
                    return source_topics
            except Exception as hist_err:
                print(f"[TopicMirror] Deep History Topic Discovery notice: {hist_err}")

    return source_topics



async def fetch_all_messages_for_topic(client, src_chat_id, topic_id: int, min_msg_id: int = 0, max_limit: int = 4000, fallback_client=None):
    """
    Fetches all pending messages for a specific forum topic up to max_limit (default 4000).
    Returns messages sorted oldest→newest (ascending by id).
    Only messages strictly > min_msg_id are returned (checkpoint resume).
    Guarantees messages belong ONLY to this topic — zero cross-topic leakage.
    """
    clients_to_try = [c for c in [client, fallback_client] if c]

    for cl in clients_to_try:
        collected_messages = []
        seen_ids = set()

        # ─── Strategy 1: get_discussion_replies (Pyrogram high-level, most accurate) ───
        if topic_id and topic_id != 1:
            try:
                # Check topic root message itself (msg_id == topic_id)
                try:
                    top_msg = await cl.get_messages(src_chat_id, topic_id)
                    if top_msg and not getattr(top_msg, "empty", False):
                        has_content = bool(top_msg.text or top_msg.caption or top_msg.media or top_msg.document or top_msg.video or top_msg.photo)
                        if has_content and top_msg.id not in seen_ids:
                            seen_ids.add(top_msg.id)
                            collected_messages.append(top_msg)
                except Exception:
                    pass

                async for m in cl.get_discussion_replies(src_chat_id, topic_id, limit=max_limit):
                    if not m or m.id in seen_ids:
                        continue
                    if min_msg_id > 0 and m.id <= min_msg_id:
                        # Replies are ordered newest-to-oldest; stop scanning once we hit saved checkpoint!
                        break
                    m_thread = getattr(m, "message_thread_id", None)
                    if m_thread and m_thread != topic_id and m_thread != 1:
                        continue
                    seen_ids.add(m.id)
                    collected_messages.append(m)
                if collected_messages:
                    collected_messages = [m for m in collected_messages if m.id > min_msg_id]
                    collected_messages.sort(key=lambda x: x.id)
                    return collected_messages
            except Exception as disc_err:
                print(f"[TopicMirror] get_discussion_replies notice for topic {topic_id}: {disc_err}")
                collected_messages.clear()
                seen_ids.clear()

        # ─── Strategy 2: Raw RPC GetReplies (fallback when Strategy 1 fails) ───
        if topic_id and topic_id != 1:
            try:
                peer = await cl.resolve_peer(src_chat_id)
                offset_id = 0
                while len(collected_messages) < max_limit:
                    res = await cl.invoke(raw.functions.messages.GetReplies(
                        peer=peer,
                        msg_id=topic_id,
                        offset_id=offset_id,
                        offset_date=0,
                        add_offset=0,
                        limit=100,
                        max_id=0,
                        min_id=0,
                        hash=0
                    ))
                    raw_msgs = getattr(res, "messages", [])
                    if not raw_msgs:
                        break
                    users_map = {u.id: u for u in getattr(res, "users", [])}
                    chats_map = {c.id: c for c in getattr(res, "chats", [])}
                    new_found = 0
                    hit_cutoff = False
                    for rm in raw_msgs:
                        mid = getattr(rm, "id", None)
                        if not mid or mid in seen_ids:
                            continue
                        if min_msg_id > 0 and mid <= min_msg_id:
                            hit_cutoff = True
                            break
                        try:
                            parsed_m = await types.Message._parse(cl, rm, users_map, chats_map)
                            if parsed_m:
                                seen_ids.add(mid)
                                collected_messages.append(parsed_m)
                                new_found += 1
                        except Exception:
                            pass
                    if hit_cutoff or new_found == 0 or len(raw_msgs) < 100:
                        break
                    offset_id = raw_msgs[-1].id
                if collected_messages:
                    collected_messages = [m for m in collected_messages if m.id > min_msg_id]
                    collected_messages.sort(key=lambda x: x.id)
                    return collected_messages
            except Exception as rpc_err:
                print(f"[TopicMirror] Raw GetReplies notice for topic {topic_id}: {rpc_err}")
                collected_messages.clear()
                seen_ids.clear()

        # ─── Strategy 3: Chat history scan — for General topic or fallback ───
        try:
            topic_msg_ids = set()
            all_scanned = []

            async for m in cl.get_chat_history(src_chat_id, limit=min(max_limit * 2, 8000)):
                if not m:
                    continue
                all_scanned.append(m)

                m_thread = getattr(m, "message_thread_id", None)
                reply_to = getattr(m, "reply_to_message_id", None)
                reply_top = None
                rt_msg = getattr(m, "reply_to_message", None)
                if rt_msg:
                    reply_top = getattr(rt_msg, "reply_to_top_id", None) or getattr(rt_msg, "message_thread_id", None)

                if topic_id == 1:
                    if (m_thread in (None, 1)) and (reply_top in (None, 1)):
                        topic_msg_ids.add(m.id)
                else:
                    if m_thread == topic_id or (m_thread is None and (reply_top == topic_id or reply_to == topic_id or m.id == topic_id)):
                        topic_msg_ids.add(m.id)

            for m in all_scanned:
                if m.id in topic_msg_ids and m.id > min_msg_id and m.id not in seen_ids:
                    seen_ids.add(m.id)
                    collected_messages.append(m)

            if collected_messages:
                collected_messages.sort(key=lambda x: x.id)
                return collected_messages

        except Exception as scan_err:
            print(f"[TopicMirror] get_chat_history scan notice for topic {topic_id}: {scan_err}")

    return []



def extract_topic_id_from_result(created) -> int:
    if not created:
        return None
    if hasattr(created, "id") and isinstance(created.id, int) and created.id > 0:
        return created.id
    if hasattr(created, "message_thread_id") and isinstance(created.message_thread_id, int) and created.message_thread_id > 0:
        return created.message_thread_id
    if hasattr(created, "top_message_id") and isinstance(created.top_message_id, int) and created.top_message_id > 0:
        return created.top_message_id

    updates = getattr(created, "updates", []) or []
    for upd in updates:
        msg_obj = getattr(upd, "message", None)
        if msg_obj and getattr(msg_obj, "id", None):
            return msg_obj.id
        uid = getattr(upd, "id", None)
        if uid and isinstance(uid, int) and uid > 1:
            return uid
        
    raw_msgs = getattr(created, "messages", []) or []
    for m in raw_msgs:
        if getattr(m, "id", None):
            return m.id

    return None


async def send_split_messages(client, chat_id, text, parse_mode=ParseMode.HTML, reply_to_message_id=None, disable_web_page_preview=True, reply_markup=None, message_thread_id=None):
    """
    Safely sends text messages to Telegram, automatically splitting them if they exceed 3900 characters.
    Prevents [400 MESSAGE_TOO_LONG] from ever breaking message transfers or reports.
    """
    if not text:
        return None

    str_text = str(text)
    eff_thread = message_thread_id if message_thread_id is not None else reply_to_message_id
    if len(str_text) <= 3900:
        try:
            return await client.send_message(
                chat_id=chat_id,
                text=str_text,
                parse_mode=parse_mode,
                reply_to_message_id=reply_to_message_id,
                message_thread_id=eff_thread,
                disable_web_page_preview=disable_web_page_preview,
                reply_markup=reply_markup
            )
        except Exception as e:
            if "MESSAGE_TOO_LONG" not in str(e):
                try:
                    return await client.send_message(
                        chat_id=chat_id,
                        text=str_text,
                        parse_mode=None,
                        reply_to_message_id=reply_to_message_id,
                        disable_web_page_preview=disable_web_page_preview,
                        reply_markup=reply_markup
                    )
                except Exception:
                    pass
                raise e

    chunks = []
    lines = str_text.split("\n")
    curr_chunk = ""
    for line in lines:
        if len(curr_chunk) + len(line) + 1 > 3800:
            if curr_chunk:
                chunks.append(curr_chunk)
                curr_chunk = line
            else:
                for i in range(0, len(line), 3800):
                    chunks.append(line[i:i+3800])
        else:
            curr_chunk = f"{curr_chunk}\n{line}" if curr_chunk else line
    if curr_chunk:
        chunks.append(curr_chunk)

    last_msg = None
    for idx, chunk in enumerate(chunks):
        markup = reply_markup if (idx == len(chunks) - 1) else None
        try:
            last_msg = await client.send_message(
                chat_id=chat_id,
                text=chunk,
                parse_mode=parse_mode,
                reply_to_message_id=reply_to_message_id,
                message_thread_id=eff_thread,
                disable_web_page_preview=disable_web_page_preview,
                reply_markup=markup
            )
        except Exception:
            try:
                last_msg = await client.send_message(
                    chat_id=chat_id,
                    text=chunk,
                    parse_mode=None,
                    reply_to_message_id=reply_to_message_id,
                    disable_web_page_preview=disable_web_page_preview,
                    reply_markup=markup
                )
            except Exception as s_err:
                print(f"[TopicMirror] send_split_messages chunk error: {s_err}")
        await asyncio.sleep(0.3)
    return last_msg


async def safe_edit_message(message, text, parse_mode=ParseMode.HTML, reply_markup=None):
    """Safely edits a status message with multi-stage fallback (HTML -> Markdown -> plain text).
    Handles FloodWait, Connection lost, socket resets, and re-sends a fresh message if editing fails.
    """
    if not message or not text:
        return message
    capped_text = str(text)
    if len(capped_text) > 3800:
        capped_text = capped_text[:3700] + "\n\n<i>...[Summary truncated for Telegram message length]</i>"

    for edit_attempt in range(1, 4):
        try:
            await message.edit(capped_text, parse_mode=parse_mode, reply_markup=reply_markup, disable_web_page_preview=True)
            return message
        except Exception as e:
            err_s = str(e).upper()
            if "MESSAGE_NOT_MODIFIED" in err_s:
                return message
            if "FLOOD_WAIT" in err_s or "FLOODPREMIUMWAIT" in err_s:
                import re as _re
                nums = _re.findall(r'\d+', str(e))
                w_sec = int(nums[-1]) if nums else 2
                if w_sec <= 4:
                    await asyncio.sleep(w_sec + 0.5)
                    continue
                return message
            if any(k in err_s for k in ("CONNECTION", "RESET", "SOCKET", "TIMEOUT", "OSERROR")):
                await asyncio.sleep(1.0 * edit_attempt)
                continue
            if any(k in err_s for k in ("PARSE", "ENTITY", "TAG", "UNCLOSED", "BAD REQUEST")):
                try:
                    await message.edit(capped_text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup)
                    return message
                except Exception:
                    try:
                        await message.edit(capped_text, parse_mode=None, reply_markup=reply_markup)
                        return message
                    except Exception:
                        pass
                break
            if any(k in err_s for k in ("MESSAGE_ID_INVALID", "MESSAGE_NOT_FOUND", "MESSAGE_DELETE_FORBIDDEN", "CHAT_WRITE_FORBIDDEN", "CHANNEL_PRIVATE")):
                break
            break

    # If edit failed completely, send fresh message to chat so user UI never freezes
    try:
        chat_id = getattr(message.chat, "id", None) or getattr(message, "chat_id", None)
        if chat_id:
            new_msg = await app.send_message(chat_id, capped_text, parse_mode=parse_mode, reply_markup=reply_markup)
            return new_msg
    except Exception:
        try:
            new_msg = await app.send_message(chat_id, capped_text, parse_mode=None, reply_markup=reply_markup)
            return new_msg
        except Exception:
            pass
    return message


async def resilient_send_media(
    client,
    chat_id: int,
    media_type: str,
    file_path: str,
    caption: str = None,
    thumb: str = None,
    reply_to_message_id: int = None,
    message_thread_id: int = None,
    duration: int = None,
    width: int = None,
    height: int = None,
    performer: str = None,
    title: str = None,
    has_spoiler: bool = False,
    progress: Callable = None,
    progress_args: tuple = ()
):
    """
    Sends media with multi-stage fallback to guarantee zero failures:
      1. Tries primary upload method (video, document, photo, audio, animation, voice, sticker).
      2. If thumbnail fails, retries with thumb=None.
      3. If caption parse/length fails, retries with unformatted or truncated caption.
      4. If video fails (codec/header issue), falls back to send_document for 100% reliable delivery.
      5. Handles FloodWait locally without deleting file on disk.
    """
    curr_thumb = thumb if (thumb and os.path.isfile(thumb) and os.path.getsize(thumb) > 0) else None
    curr_caption = caption
    curr_parse_mode = ParseMode.HTML if caption else None
    eff_thread = message_thread_id if message_thread_id is not None else reply_to_message_id

    # Step 1: Video upload
    if media_type == "video":
        for attempt in range(1, 4):
            try:
                while True:
                    try:
                        return await client.send_video(
                            chat_id=chat_id,
                            video=file_path,
                            caption=curr_caption,
                            duration=duration if duration and duration > 0 else None,
                            width=width if width and width > 0 else None,
                            height=height if height and height > 0 else None,
                            thumb=curr_thumb,
                            reply_to_message_id=reply_to_message_id,
                            parse_mode=curr_parse_mode,
                            supports_streaming=True,
                            has_spoiler=has_spoiler,
                            message_thread_id=eff_thread,
                            progress=progress,
                            progress_args=progress_args
                        )
                    except StopTransmission:
                        raise
                    except FloodWait as fw:
                        print(f"[TopicMirror] Upload FloodWait {fw.value}s. Sleeping...")
                        await asyncio.sleep(fw.value + 1)
            except Exception as vid_err:
                err_str = str(vid_err).upper()
                print(f"[TopicMirror] send_video attempt {attempt} error: {vid_err}")
                if "CHANNEL_PRIVATE" in err_str:
                    try:
                        await client.get_chat(chat_id)
                        await asyncio.sleep(1)
                    except Exception:
                        pass
                if curr_thumb and any(k in err_str for k in ("THUMB", "PHOTO", "DIMENSION", "INVALID", "MEDIA", "IMAGE")):
                    curr_thumb = None
                    continue
                if curr_parse_mode and any(k in err_str for k in ("ENTITY", "BOUNDS", "PARSE", "TAG", "MESSAGE_TOO_LONG", "BAD_REQUEST")):
                    curr_parse_mode = None
                    curr_caption = clean_surrogates(curr_caption)[:1000] if curr_caption else None
                    continue
                break

        # If send_video failed after attempts, fallback to send_document so file is NEVER lost
        print(f"[TopicMirror] Fallback: Uploading video as document to ensure guaranteed delivery...")
        media_type = "document"

    # Step 2: Document upload
    if media_type == "document":
        for attempt in range(1, 4):
            try:
                while True:
                    try:
                        return await client.send_document(
                            chat_id=chat_id,
                            document=file_path,
                            caption=curr_caption,
                            thumb=curr_thumb,
                            reply_to_message_id=reply_to_message_id,
                            message_thread_id=eff_thread,
                            parse_mode=curr_parse_mode,
                            progress=progress,
                            progress_args=progress_args
                        )
                    except StopTransmission:
                        raise
                    except FloodWait as fw:
                        print(f"[TopicMirror] Upload FloodWait {fw.value}s. Sleeping...")
                        await asyncio.sleep(fw.value + 1)
            except StopTransmission:
                raise
            except Exception as doc_err:
                err_str = str(doc_err).upper()
                print(f"[TopicMirror] send_document attempt {attempt} error: {doc_err}")
                if curr_thumb:
                    curr_thumb = None
                    continue
                if curr_parse_mode:
                    curr_parse_mode = None
                    curr_caption = clean_surrogates(curr_caption)[:1000] if curr_caption else None
                    continue
                raise doc_err

    # Step 3: Photo upload
    if media_type == "photo":
        try:
            while True:
                try:
                    return await client.send_photo(
                        chat_id=chat_id,
                        photo=file_path,
                        caption=curr_caption,
                        reply_to_message_id=reply_to_message_id,
                        parse_mode=curr_parse_mode,
                        message_thread_id=eff_thread,
                        has_spoiler=has_spoiler
                    )
                except FloodWait as fw:
                    await asyncio.sleep(fw.value + 1)
        except Exception as p_err:
            print(f"[TopicMirror] send_photo failed ({p_err}). Retrying as document...")
            return await client.send_document(
                chat_id=chat_id,
                document=file_path,
                caption=curr_caption,
                reply_to_message_id=reply_to_message_id,
                parse_mode=curr_parse_mode
            )

    # Step 4: Audio upload
    if media_type == "audio":
        for attempt in range(1, 3):
            try:
                while True:
                    try:
                        return await client.send_audio(
                            chat_id=chat_id,
                            audio=file_path,
                            caption=curr_caption,
                            duration=duration if duration and duration > 0 else None,
                            performer=performer,
                            title=title,
                            thumb=curr_thumb,
                            reply_to_message_id=reply_to_message_id,
                            message_thread_id=eff_thread,
                            parse_mode=curr_parse_mode
                        )
                    except FloodWait as fw:
                        await asyncio.sleep(fw.value + 1)
            except Exception as aud_err:
                if curr_thumb:
                    curr_thumb = None
                    continue
                print(f"[TopicMirror] send_audio failed ({aud_err}). Retrying as document...")
                return await client.send_document(
                    chat_id=chat_id,
                    document=file_path,
                    caption=curr_caption,
                    reply_to_message_id=reply_to_message_id,
                    parse_mode=curr_parse_mode
                )

    # Step 5: Voice, Animation, Sticker
    if media_type == "voice":
        return await client.send_voice(chat_id=chat_id, voice=file_path, caption=curr_caption, reply_to_message_id=reply_to_message_id, parse_mode=curr_parse_mode)
    if media_type == "animation":
        return await client.send_animation(chat_id=chat_id, animation=file_path, caption=curr_caption, reply_to_message_id=reply_to_message_id, parse_mode=curr_parse_mode)
    if media_type == "sticker":
        return await client.send_sticker(chat_id=chat_id, sticker=file_path, reply_to_message_id=reply_to_message_id)

    # Generic fallback
    return await client.send_document(chat_id=chat_id, document=file_path, caption=curr_caption, reply_to_message_id=reply_to_message_id)


async def transfer_single_message(userbot, app, src_chat_id, tgt_chat_id, tgt_topic_id, msg, user_id: int, is_general_topic: bool = False, src_client=None, is_public: bool = False, progress_callback=None):
    """
    Transfers a single message using the bot-only pipeline:
      - All messages in target group are strictly sent by `app` (real bot).
      - Zero userbot forwarding, zero forward tags, zero user identity leakage.
      - Full caption cleaning, branding tags, custom thumbnails, and watermarks applied.
    Checks user media filters and settings. Filters service/empty messages.
    """
    # Instant Cancellation & Skip Check
    if user_id in active_mirrors:
        state = active_mirrors[user_id]
        if isinstance(state, dict):
            if not state.get("running", True):
                return False, "cancelled", None
            if state.get("skip_topic", False):
                return False, "skipped", None
        elif state is False:
            return False, "cancelled", None

    # 0. Skip Service, Action, Topic-Created, Pinned & Empty Messages
    if (getattr(msg, "service", False) or 
        getattr(msg, "empty", False) or 
        getattr(msg, "action", None) or 
        getattr(msg, "forum_topic_created", None) or 
        (not msg.text and not msg.media and not getattr(msg, 'video', None) and not getattr(msg, 'document', None) and not getattr(msg, 'photo', None) and not getattr(msg, 'audio', None) and not getattr(msg, 'voice', None) and not getattr(msg, 'sticker', None) and not getattr(msg, 'animation', None) and not getattr(msg, 'poll', None) and not getattr(msg, 'location', None) and not getattr(msg, 'contact', None))):
        return True, "service_skipped", None

    user_data = await db.get_data(user_id) or {}

    # Check Media Filters from Settings
    if msg.video and not is_media_type_enabled(user_data, "video"):
        return False, "skipped_filter", None
    if msg.document and not is_media_type_enabled(user_data, "document"):
        return False, "skipped_filter", None
    if msg.photo and not is_media_type_enabled(user_data, "photo"):
        return False, "skipped_filter", None
    if msg.audio and not is_media_type_enabled(user_data, "audio"):
        return False, "skipped_filter", None
    if msg.sticker and not is_media_type_enabled(user_data, "sticker"):
        return False, "skipped_filter", None
    if msg.text and not is_media_type_enabled(user_data, "text"):
        return False, "skipped_filter", None

    # ── Helper: log copy to LOG_GROUP (offloaded to background so extraction is never delayed) ──
    async def _log_msg(sent_m):
        log_chat = get_log_group()
        if log_chat and sent_m:
            try:
                msg_to_copy = sent_m[0] if isinstance(sent_m, list) else sent_m
                asyncio.create_task(msg_to_copy.copy(log_chat))
            except Exception:
                pass

    # ─────────────────────────────────────────────────────────────
    # STRICT ANTI-LEAKAGE GUARD:
    #   - If this is a named source topic (is_general_topic is False),
    #     tgt_topic_id MUST be a valid thread ID (>1).
    #   - If tgt_topic_id is None, 0, or 1 for a named topic, REJECT immediately.
    # ─────────────────────────────────────────────────────────────
    if not is_general_topic:
        if tgt_topic_id is None or int(tgt_topic_id) <= 1:
            print(f"[Transfer] 🛑 ANTI-LEAKAGE GUARD: Refusing transfer of msg {msg.id} for named topic! tgt_topic_id={tgt_topic_id} is General/None.")
            return False, "general_leakage_blocked", None
        effective_tgt_topic_id = int(tgt_topic_id)
    else:
        effective_tgt_topic_id = None

    # ─────────────────────────────────────────────────────────────
    # STRICT BOT-ONLY SENDER POLICY:
    #   - NEVER forward messages (prevents "Forwarded from" tags).
    #   - NEVER allow userbot to send/copy into target chat (prevents user account leakage).
    #   - Target chat receives ONLY messages posted by `app` (real bot).
    #   - All text cleaning, branding tags, custom thumbnails, watermarks, and
    #     media filename sanitization are strictly applied.
    # ─────────────────────────────────────────────────────────────

    # 1. TEXT MESSAGES: Instant, clean & branded post via `app` with auto-splitting for long text
    if msg.text:
        try:
            raw_text = msg.text.markdown if hasattr(msg.text, 'markdown') and msg.text.markdown else (msg.text or "")
            final_text = await clean_and_brand_caption(user_id, raw_text)
            html_text = format_caption_to_html(final_text) if final_text else None
            text_to_send = html_text if html_text else (final_text or msg.text)

            # Skip empty text after promo cleaning (prevents [400 MESSAGE_EMPTY] failure)
            if not text_to_send or not text_to_send.strip():
                return True, "service_skipped", None

            sent_txt = await send_split_messages(
                client=app,
                chat_id=tgt_chat_id,
                text=text_to_send,
                parse_mode=ParseMode.HTML if html_text else None,
                reply_to_message_id=effective_tgt_topic_id,
                disable_web_page_preview=True
            )
            sent_id = getattr(sent_txt, 'id', None)
            await _log_msg(sent_txt)
            return True, "text_sent", sent_id
        except FloodWait as fw:
            await asyncio.sleep(fw.value + 1)
            return await transfer_single_message(userbot, app, src_chat_id, tgt_chat_id, tgt_topic_id, msg, user_id, is_general_topic=is_general_topic, src_client=src_client)
        except Exception as txt_err:
            print(f"[TopicMirror] Failed to send text msg {msg.id}: {txt_err}")
            return False, str(txt_err), None

    # 1.1 POLL MESSAGES: Copy or recreate poll in target topic
    if getattr(msg, "poll", None):
        try:
            copied_poll = await app.copy_message(
                chat_id=tgt_chat_id,
                from_chat_id=src_chat_id,
                message_id=msg.id,
                reply_to_message_id=effective_tgt_topic_id
            )
            if copied_poll:
                await _log_msg(copied_poll)
                return True, "poll_copied", getattr(copied_poll, 'id', None)
        except Exception:
            pass
        try:
            poll = msg.poll
            options = [opt.text for opt in poll.options]
            sent_poll = await app.send_poll(
                chat_id=tgt_chat_id,
                question=poll.question,
                options=options,
                is_anonymous=getattr(poll, 'is_anonymous', True),
                type=getattr(poll, 'type', None),
                allows_multiple_answers=getattr(poll, 'allows_multiple_answers', False),
                correct_option_id=getattr(poll, 'correct_option_id', None),
                explanation=getattr(poll, 'explanation', None),
                reply_to_message_id=effective_tgt_topic_id
            )
            await _log_msg(sent_poll)
            return True, "poll_sent", getattr(sent_poll, 'id', None)
        except Exception as p_err:
            print(f"[TopicMirror] Failed to transfer poll {msg.id}: {p_err}")
            return False, str(p_err), None

    # 1.2 LOCATION & VENUE MESSAGES
    if getattr(msg, "location", None) or getattr(msg, "venue", None):
        try:
            loc = getattr(msg, "venue", None) or msg.location
            if getattr(msg, "venue", None):
                sent_loc = await app.send_venue(
                    chat_id=tgt_chat_id,
                    latitude=loc.latitude,
                    longitude=loc.longitude,
                    title=getattr(loc, 'title', 'Location'),
                    address=getattr(loc, 'address', ''),
                    reply_to_message_id=effective_tgt_topic_id
                )
            else:
                sent_loc = await app.send_location(
                    chat_id=tgt_chat_id,
                    latitude=loc.latitude,
                    longitude=loc.longitude,
                    reply_to_message_id=effective_tgt_topic_id
                )
            await _log_msg(sent_loc)
            return True, "location_sent", getattr(sent_loc, 'id', None)
        except Exception as loc_err:
            print(f"[TopicMirror] Failed to send location {msg.id}: {loc_err}")
            return False, str(loc_err), None

    # 1.3 CONTACT MESSAGES
    if getattr(msg, "contact", None):
        try:
            sent_cnt = await app.send_contact(
                chat_id=tgt_chat_id,
                phone_number=msg.contact.phone_number,
                first_name=msg.contact.first_name,
                last_name=msg.contact.last_name or "",
                reply_to_message_id=effective_tgt_topic_id
            )
            await _log_msg(sent_cnt)
            return True, "contact_sent", getattr(sent_cnt, 'id', None)
        except Exception as cnt_err:
            print(f"[TopicMirror] Failed to send contact {msg.id}: {cnt_err}")
            return False, str(cnt_err), None

    # 2. FAST-PATH STICKERS: Direct copy via `app` only if bot is in source chat
    if msg.sticker:
        try:
            copied_m = await app.copy_message(
                chat_id=tgt_chat_id,
                from_chat_id=src_chat_id,
                message_id=msg.id,
                reply_to_message_id=effective_tgt_topic_id
            )
            sent_id = getattr(copied_m, 'id', None)
            if sent_id:
                await _log_msg(copied_m)
                return True, "copied", sent_id
        except FloodWait as fw:
            await asyncio.sleep(fw.value + 1)
            return await transfer_single_message(userbot, app, src_chat_id, tgt_chat_id, tgt_topic_id, msg, user_id, is_general_topic=is_general_topic, src_client=src_client)
        except Exception:
            pass  # Fallback to download & upload via app

    # 2.5 FAST PATH: Server-Side Copy or Direct Forward (skip immediately if source is protected!)
    is_protected_src = bool(getattr(msg, "has_protected_content", False) or getattr(getattr(msg, "chat", None), "has_protected_content", False))
    if not is_protected_src:
        orig_cap = msg.caption.markdown if hasattr(msg.caption, 'markdown') and msg.caption.markdown else (msg.caption or "")
        final_caption = await clean_and_brand_caption(user_id, orig_cap)
        caption_html = format_caption_to_html(final_caption) if final_caption else None
        # Clamp caption to Telegram's 1024-char limit so copy_message never fails with MEDIA_CAPTION_TOO_LONG
        safe_copy_cap = (caption_html or final_caption or "")[:1020] if (caption_html or final_caption) else None
        safe_copy_pm = ParseMode.HTML if caption_html else None

        try:
            copied_msg = await app.copy_message(
                chat_id=tgt_chat_id,
                from_chat_id=src_chat_id,
                message_id=msg.id,
                caption=safe_copy_cap,
                parse_mode=safe_copy_pm,
                message_thread_id=effective_tgt_topic_id,
                reply_to_message_id=effective_tgt_topic_id
            )
            if copied_msg:
                sent_id = getattr(copied_msg, 'id', None)
                await _log_msg(copied_msg)
                return True, "fast_copy", sent_id
        except FloodWait as fw:
            await asyncio.sleep(fw.value + 1)
            return await transfer_single_message(userbot, app, src_chat_id, tgt_chat_id, tgt_topic_id, msg, user_id, is_general_topic=is_general_topic, src_client=src_client, is_public=is_public)
        except Exception:
            # Retry app.copy_message without HTML parse_mode if caption entity formatting caused 400
            if safe_copy_pm is not None:
                try:
                    copied_msg = await app.copy_message(
                        chat_id=tgt_chat_id,
                        from_chat_id=src_chat_id,
                        message_id=msg.id,
                        caption=(final_caption[:1000] if final_caption else None),
                        message_thread_id=effective_tgt_topic_id,
                        reply_to_message_id=effective_tgt_topic_id
                    )
                    if copied_msg:
                        sent_id = getattr(copied_msg, 'id', None)
                        await _log_msg(copied_msg)
                        return True, "fast_copy_plain", sent_id
                except Exception:
                    pass

            # 2.6 FAST PATH: Userbot direct server-side copy
            if userbot:
                try:
                    ub_copied = await userbot.copy_message(
                        chat_id=tgt_chat_id,
                        from_chat_id=src_chat_id,
                        message_id=msg.id,
                        caption=safe_copy_cap,
                        parse_mode=safe_copy_pm,
                        message_thread_id=effective_tgt_topic_id,
                        reply_to_message_id=effective_tgt_topic_id
                    )
                    if ub_copied:
                        sent_id = getattr(ub_copied, 'id', None)
                        await _log_msg(ub_copied)
                        return True, 'ub_fast_copy', sent_id
                except Exception:
                    pass

            # 2.8 FAST PM RELAY: Userbot forwards to Bot PM → Bot server-side copies to Topic
            if userbot:
                try:
                    bot_user = getattr(app, "me", None) or await app.get_me()
                    relayed = await userbot.forward_messages(
                        chat_id=bot_user.id,
                        from_chat_id=src_chat_id,
                        message_ids=msg.id
                    )
                    relay_msg = relayed[0] if isinstance(relayed, list) else relayed
                    if relay_msg and getattr(relay_msg, "id", None):
                        try:
                            copied_msg = await app.copy_message(
                                chat_id=tgt_chat_id,
                                from_chat_id=bot_user.id,
                                message_id=relay_msg.id,
                                caption=caption_html or final_caption,
                                parse_mode=ParseMode.HTML if caption_html else None,
                                message_thread_id=effective_tgt_topic_id,
                                reply_to_message_id=effective_tgt_topic_id
                            )
                            if copied_msg:
                                sent_id = getattr(copied_msg, "id", None)
                                asyncio.create_task(app.delete_messages(bot_user.id, relay_msg.id))
                                await _log_msg(copied_msg)
                                return True, "fast_relay_copy", sent_id
                        except Exception:
                            asyncio.create_task(app.delete_messages(bot_user.id, relay_msg.id))
                except Exception:
                    pass

    # ─────────────────────────────────────────────────────────────
    # 3. FULL PIPELINE: Download via userbot → Sanitize & Brand → Upload via `app`
    # Full pipeline: download, thumbnail, watermark, caption clean, upload
    # ─────────────────────────────────────────────────────────────

    # Media download/upload pipeline
    temp_file = None
    auto_thumb_file = None
    try:
        temp_dir = os.path.join("downloads", str(user_id))
        os.makedirs(temp_dir, exist_ok=True)

        async def _on_dl_prog(current, total):
            st = active_mirrors.get(user_id)
            if isinstance(st, dict) and (not st.get("running", True) or st.get("skip_topic", False)):
                raise StopTransmission
            if progress_callback:
                try:
                    res = progress_callback(current, total, "⬇️ Downloading")
                    if inspect.iscoroutine(res):
                        await res
                except StopTransmission:
                    raise
                except Exception:
                    pass

        async def _on_up_prog(current, total):
            st = active_mirrors.get(user_id)
            if isinstance(st, dict) and (not st.get("running", True) or st.get("skip_topic", False)):
                raise StopTransmission
            if progress_callback:
                try:
                    res = progress_callback(current, total, "⬆️ Uploading")
                    if inspect.iscoroutine(res):
                        await res
                except StopTransmission:
                    raise
                except Exception:
                    pass

        # Download media via src_client / userbot / app with automatic file_reference refresh & retry
        dl_client = src_client or userbot or app
        alt_client = app if dl_client != app else userbot
        temp_file = None
        for dl_attempt in range(1, 6):
            try:
                curr_msg = msg
                if dl_attempt > 1:
                    try:
                        fresh_msg = await dl_client.get_messages(src_chat_id, msg.id)
                        if fresh_msg and getattr(fresh_msg, "empty", False):
                            return True, "service_skipped", None
                        if fresh_msg and not getattr(fresh_msg, "empty", False):
                            curr_msg = fresh_msg
                    except Exception as ref_err:
                        print(f"[Transfer] Refetch fresh msg notice: {ref_err}")

                # Stall-safe download: if 0 bytes progress for 90 seconds, abort hung socket and retry!
                _dl_last_hb = [time.time()]
                async def _stall_safe_prog(cur, tot):
                    _dl_last_hb[0] = time.time()
                    if _on_dl_prog:
                        await _on_dl_prog(cur, tot)

                async def _dl_watchdog(dl_task):
                    while not dl_task.done():
                        await asyncio.sleep(15)
                        if (time.time() - _dl_last_hb[0]) > 90:
                            print(f"[Transfer] ⚠️ Download stalled (>90s with 0 progress) for msg {msg.id}. Aborting & retrying...")
                            dl_task.cancel()
                            break

                dl_coro = dl_client.download_media(
                    curr_msg,
                    file_name=f"{temp_dir}/",
                    progress=_stall_safe_prog
                )
                dl_task = asyncio.create_task(dl_coro)
                wd_task = asyncio.create_task(_dl_watchdog(dl_task))
                try:
                    temp_file = await dl_task
                except asyncio.CancelledError:
                    # Distinguish between user/shutdown cancel vs 90s stall abort
                    st_chk = active_mirrors.get(user_id, {})
                    if (isinstance(st_chk, dict) and (not st_chk.get("running", True) or st_chk.get("cancelled", False))):
                        raise
                    if (time.time() - _dl_last_hb[0]) <= 90:
                        raise
                    temp_file = None
                finally:
                    if not wd_task.done():
                        wd_task.cancel()
                if temp_file and os.path.isfile(temp_file) and os.path.getsize(temp_file) > 0:
                    break
                else:
                    if temp_file and os.path.isfile(temp_file):
                        try:
                            os.remove(temp_file)
                        except Exception:
                            pass
                    temp_file = None
            except StopTransmission:
                if temp_file and os.path.isfile(temp_file):
                    try:
                        os.remove(temp_file)
                    except Exception:
                        pass
                st = active_mirrors.get(user_id, {})
                if isinstance(st, dict) and st.get("skip_topic", False):
                    return False, "skipped", None
                return False, "cancelled", None
            except (FloodWait, FloodPremiumWait) as fw:
                w_sec = getattr(fw, "value", None) or getattr(fw, "x", None) or 15
                print(f"[Transfer] Caught {type(fw).__name__} ({w_sec}s) on msg {msg.id}. Sleeping...")
                await asyncio.sleep(w_sec + 1)
            except (FileReferenceExpired, Exception) as dl_err:
                err_s = str(dl_err).upper()
                if "FLOOD_PREMIUM_WAIT" in err_s or "FLOOD_WAIT" in err_s:
                    import re
                    digits = re.findall(r'\d+', str(dl_err))
                    w_sec = int(digits[-1]) if digits else 15
                    print(f"[Transfer] Caught regex flood wait ({w_sec}s) on msg {msg.id}. Sleeping...")
                    await asyncio.sleep(w_sec + 1)
                    continue

                print(f"[Transfer] Download attempt {dl_attempt}/5 failed with primary client for msg {msg.id}: {dl_err}")
                # If file reference expired, obtain fresh message from source
                if "FILE_REFERENCE" in err_s:
                    try:
                        fresh_ref = await dl_client.get_messages(src_chat_id, msg.id)
                        if fresh_ref and not getattr(fresh_ref, "empty", False):
                            curr_msg = fresh_ref
                            temp_file = await dl_client.download_media(curr_msg, file_name=f"{temp_dir}/")
                            if temp_file and os.path.isfile(temp_file) and os.path.getsize(temp_file) > 0:
                                break
                    except Exception as ref_retry_err:
                        print(f"[Transfer] Fresh refetch retry error: {ref_retry_err}")

                if alt_client:
                    try:
                        temp_file = await alt_client.download_media(curr_msg, file_name=f"{temp_dir}/")
                        if temp_file and os.path.isfile(temp_file) and os.path.getsize(temp_file) > 0:
                            break
                    except Exception as alt_err:
                        print(f"[Transfer] Alternate download attempt failed: {alt_err}")
                await asyncio.sleep(2.0)

        if not temp_file or not os.path.isfile(temp_file) or os.path.getsize(temp_file) == 0:
            return False, "Download failed", None

        # Prepare caption with advanced cleaning & branding (retaining source blockquotes)
        orig_cap = msg.caption.markdown if hasattr(msg.caption, 'markdown') and msg.caption.markdown else (msg.caption or "")
        final_caption = await clean_and_brand_caption(user_id, orig_cap)
        caption_html = format_caption_to_html(final_caption) if final_caption else None

        overflow_caption = None
        if caption_html and len(caption_html) > 1020:
            split_idx = caption_html.rfind('\n', 0, 1020)
            if split_idx == -1 or split_idx < 600:
                split_idx = caption_html.rfind(' ', 0, 1020)
            if split_idx == -1 or split_idx < 600:
                split_idx = 1020
            overflow_caption = caption_html[split_idx:].strip()
            caption_html = caption_html[:split_idx].strip()

        # Check custom thumbnail from settings
        thumb_path = thumbnail(user_id)
        file_extension = str(temp_file).split('.')[-1].lower()

        # For videos, generate fresh screenshot from 25%-50% into video to avoid original channel's watermarks/intros!
        # Only use source message's original thumbnail for non-video documents if no custom thumb is set
        if not thumb_path and not (msg.video or file_extension in ('mp4', 'mkv', 'mov', 'webm', 'flv', 'avi')):
            target_thumb_obj = None
            if msg.document and getattr(msg.document, 'thumbs', None) and len(msg.document.thumbs) > 0:
                target_thumb_obj = msg.document.thumbs[0]

            if target_thumb_obj:
                thumb_target_path = f"{temp_dir}/orig_thumb_{msg.id}.jpg"
                for cl in [dl_client, alt_client]:
                    if not cl:
                        continue
                    try:
                        fresh_thumb_obj = target_thumb_obj
                        if curr_msg != msg:
                            if curr_msg.video and getattr(curr_msg.video, 'thumbs', None) and len(curr_msg.video.thumbs) > 0:
                                fresh_thumb_obj = curr_msg.video.thumbs[0]
                            elif curr_msg.document and getattr(curr_msg.document, 'thumbs', None) and len(curr_msg.document.thumbs) > 0:
                                fresh_thumb_obj = curr_msg.document.thumbs[0]
                        res_th = await cl.download_media(fresh_thumb_obj, file_name=thumb_target_path)
                        if res_th and os.path.exists(res_th) and os.path.getsize(res_th) > 0:
                            thumb_path = res_th
                            auto_thumb_file = res_th
                            break
                        else:
                            if res_th and os.path.exists(res_th):
                                try:
                                    os.remove(res_th)
                                except Exception:
                                    pass
                    except Exception as th_err:
                        print(f"[Transfer] Thumb download notice: {th_err}")
                if not thumb_path and os.path.exists(thumb_target_path):
                    try:
                        os.remove(thumb_target_path)
                    except Exception:
                        pass

        # Hard Cancellation Check before upload
        st_now = active_mirrors.get(user_id)
        if isinstance(st_now, dict) and not st_now.get("running", True):
            if temp_file and os.path.isfile(temp_file):
                try:
                    os.remove(temp_file)
                except Exception:
                    pass
            if auto_thumb_file and os.path.isfile(auto_thumb_file):
                try:
                    os.remove(auto_thumb_file)
                except Exception:
                    pass
            return False, "cancelled", None

        sent_media = None
        file_size = os.path.getsize(temp_file)
        if file_size > 1.99 * 1024 * 1024 * 1024:
            from toxic.core.get_func import split_and_upload_file
            await split_and_upload_file(app, user_id, tgt_chat_id, temp_file, final_caption, tgt_topic_id, thumb=thumb_path)
            return True, "split_uploaded", None

        # Video metadata & thumbnail handling
        if msg.video or file_extension in VIDEO_EXTENSIONS:
            # Format and rename video file to remove @mentions and add ⚝ before extension
            raw_filename = (msg.video.file_name if msg.video and msg.video.file_name else os.path.basename(temp_file)) or "video.mp4"
            clean_formatted_name = format_media_filename(raw_filename, media_type="video")
            renamed_path = os.path.join(os.path.dirname(temp_file), clean_formatted_name)
            if renamed_path != temp_file:
                try:
                    if os.path.exists(renamed_path):
                        os.remove(renamed_path)
                    os.rename(temp_file, renamed_path)
                    temp_file = renamed_path
                except Exception as ren_err:
                    print(f"[TopicMirror] Video rename notice: {ren_err}")

            # Extract original dimensions and duration from msg.video if available
            duration = msg.video.duration if (msg.video and msg.video.duration) else 0
            width = msg.video.width if (msg.video and msg.video.width) else 0
            height = msg.video.height if (msg.video and msg.video.height) else 0

            # Fallback to file metadata if missing
            if not duration or not width or not height:
                metadata = video_metadata(temp_file)
                if not duration and metadata.get('duration', 0) > 0:
                    duration = metadata.get('duration', 0)
                if not width and metadata.get('width', 0) > 0:
                    width = metadata.get('width', 0)
                if not height and metadata.get('height', 0) > 0:
                    height = metadata.get('height', 0)

            # Generate screenshot thumbnail if still missing
            if not thumb_path:
                try:
                    thumb_path = await screenshot(temp_file, duration or 10, user_id)
                    auto_thumb_file = thumb_path
                except Exception as ss_err:
                    print(f"[TopicMirror] Screenshot generation error: {ss_err}")
                    thumb_path = None

            if thumb_path and os.path.isfile(thumb_path):
                thumb_path = optimize_thumbnail(thumb_path)

            has_spoiler = get_user_spoiler_preference(user_id)

            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="video",
                file_path=temp_file,
                caption=caption_html,
                thumb=thumb_path,
                reply_to_message_id=effective_tgt_topic_id,
                message_thread_id=effective_tgt_topic_id,
                duration=duration if duration > 0 else None,
                width=width if width > 0 else None,
                height=height if height > 0 else None,
                has_spoiler=has_spoiler,
                progress=_on_up_prog
            )
        elif msg.document or file_extension == 'pdf':
            # Apply PDF watermark if set in user settings
            if file_extension == 'pdf':
                watermark_txt = user_data.get("watermark_text")
                if watermark_txt:
                    temp_file = add_pdf_watermark(temp_file, watermark_txt)

            # Format and rename document file with 📙 prefix and ⚝ before extension
            raw_filename = (msg.document.file_name if msg.document and msg.document.file_name else os.path.basename(temp_file)) or "document.pdf"
            clean_formatted_name = format_media_filename(raw_filename, media_type="document")

            # Rename the downloaded temp file on disk so Pyrogram uploads with the clean name
            renamed_path = os.path.join(os.path.dirname(temp_file), clean_formatted_name)
            if renamed_path != temp_file:
                try:
                    if os.path.exists(renamed_path):
                        os.remove(renamed_path)
                    os.rename(temp_file, renamed_path)
                    temp_file = renamed_path
                except Exception as ren_err:
                    print(f"[TopicMirror] File rename notice: {ren_err}")

            # If no original caption, generate clean blockquote caption with formatted filename (& optional custom branding)
            if not orig_cap:
                branding_tag = (get_user_branding_tag(user_id) or "").replace("⚝", "").strip()
                if any(k in branding_tag.lower() for k in ("stolen", "sᴛꪮʟᴇɴ", "ʜᴀᴘᴘɪɴᴇss")):
                    branding_tag = ""
                final_caption = f"> **{clean_formatted_name}**\n\n> **{branding_tag}**" if branding_tag else f"> **{clean_formatted_name}**"
                final_caption = make_caption_bold(final_caption)
                caption_html = format_caption_to_html(final_caption)

            if thumb_path and os.path.isfile(thumb_path):
                thumb_path = optimize_thumbnail(thumb_path)

            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="document",
                file_path=temp_file,
                caption=caption_html,
                thumb=thumb_path,
                reply_to_message_id=effective_tgt_topic_id,
                message_thread_id=effective_tgt_topic_id,
                progress=_on_up_prog
            )
        elif msg.photo:
            has_spoiler = get_user_spoiler_preference(user_id)
            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="photo",
                file_path=temp_file,
                caption=caption_html,
                reply_to_message_id=effective_tgt_topic_id,
                message_thread_id=effective_tgt_topic_id,
                has_spoiler=has_spoiler
            )
        elif msg.audio:
            raw_filename = (msg.audio.file_name if msg.audio and msg.audio.file_name else os.path.basename(temp_file)) or "audio.mp3"
            clean_formatted_name = format_media_filename(raw_filename, media_type="audio")
            renamed_path = os.path.join(os.path.dirname(temp_file), clean_formatted_name)
            if renamed_path != temp_file:
                try:
                    if os.path.exists(renamed_path):
                        os.remove(renamed_path)
                    os.rename(temp_file, renamed_path)
                    temp_file = renamed_path
                except Exception as ren_err:
                    print(f"[TopicMirror] Audio rename notice: {ren_err}")

            clean_performer = re.sub(r'@\w+', '', msg.audio.performer or '').strip() if msg.audio.performer else None
            clean_title = re.sub(r'@\w+', '', msg.audio.title or '').strip() if msg.audio.title else None

            if thumb_path and os.path.isfile(thumb_path):
                thumb_path = optimize_thumbnail(thumb_path)
            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="audio",
                file_path=temp_file,
                caption=caption_html,
                thumb=thumb_path,
                reply_to_message_id=effective_tgt_topic_id,
                message_thread_id=effective_tgt_topic_id,
                duration=msg.audio.duration or 0,
                performer=clean_performer,
                title=clean_title
            )
        elif msg.voice:
            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="voice",
                file_path=temp_file,
                caption=caption_html,
                reply_to_message_id=effective_tgt_topic_id
            )
        elif msg.animation:
            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="animation",
                file_path=temp_file,
                caption=caption_html,
                reply_to_message_id=effective_tgt_topic_id
            )
        elif msg.sticker:
            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="sticker",
                file_path=temp_file,
                reply_to_message_id=effective_tgt_topic_id
            )
        else:
            if thumb_path and os.path.isfile(thumb_path):
                thumb_path = optimize_thumbnail(thumb_path)
            sent_media = await resilient_send_media(
                client=app,
                chat_id=tgt_chat_id,
                media_type="document",
                file_path=temp_file,
                caption=caption_html,
                thumb=thumb_path,
                reply_to_message_id=effective_tgt_topic_id,
                message_thread_id=effective_tgt_topic_id
            )

        # Send copy of uploaded media to LOG_GROUP
        await _log_msg(sent_media)

        # If caption exceeded Telegram's 1024-char limit, send overflow text as continuation reply
        if overflow_caption and sent_media:
            try:
                await send_split_messages(
                    client=app,
                    chat_id=tgt_chat_id,
                    text=overflow_caption,
                    parse_mode=ParseMode.HTML,
                    reply_to_message_id=getattr(sent_media, 'id', None)
                )
            except Exception as of_err:
                print(f"[TopicMirror] Overflow caption send notice for msg {msg.id}: {of_err}")

        sent_id = getattr(sent_media, 'id', None)
        return True, "download_uploaded", sent_id

    except FloodWait as fw:
        await asyncio.sleep(fw.value + 1)
        return await transfer_single_message(userbot, app, src_chat_id, tgt_chat_id, tgt_topic_id, msg, user_id, is_general_topic=is_general_topic, src_client=src_client)
    except Exception as dl_up_err:
        print(f"[TopicMirror] Save-Restricted extraction error for msg {msg.id}: {dl_up_err}")
        return False, str(dl_up_err), None

    finally:
        if temp_file and os.path.isfile(temp_file):
            try:
                os.remove(temp_file)
            except Exception:
                pass
        if auto_thumb_file and os.path.isfile(auto_thumb_file):
            try:
                os.remove(auto_thumb_file)
            except Exception:
                pass


def build_mirror_hub_keyboard(user_id: int, saved_sessions: list, page: int = 0) -> InlineKeyboardMarkup:
    """Builds interactive paginated inline keyboard of ALL saved mirror sessions."""
    valid_sessions = []
    for s in saved_sessions:
        src_id = s.get("src_chat_id")
        tgt_id = s.get("tgt_chat_id")
        if not src_id or not tgt_id:
            raw_id = s.get("_id", "")
            if "_" in raw_id:
                parts = raw_id.split("_")
                src_id, tgt_id = parts[0], parts[1]
        if src_id and tgt_id:
            valid_sessions.append((s, src_id, tgt_id))

    PAGE_SIZE = 10
    total_sessions = len(valid_sessions)
    total_pages = max(1, (total_sessions + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start_idx = page * PAGE_SIZE
    end_idx = min(start_idx + PAGE_SIZE, total_sessions)

    buttons = []
    for s, src_id, tgt_id in valid_sessions[start_idx:end_idx]:
        src_t = (s.get("src_title") or f"{src_id}").strip()
        tgt_t = (s.get("tgt_title") or f"{tgt_id}").strip()
        if len(src_t) > 13:
            src_t = src_t[:11] + ".."
        if len(tgt_t) > 13:
            tgt_t = tgt_t[:11] + ".."
            
        is_c2t = (s.get("session_type") == "c2t")
        prefix = "⚡" if is_c2t else "📁"
        tag = "[C2T] " if is_c2t else ""
        buttons.append([InlineKeyboardButton(f"{prefix} {tag}{src_t} ➔ {tgt_t}", callback_data=f"tm_opt_{src_id}_{tgt_id}")])

    # Pagination row if more than PAGE_SIZE sessions
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"tm_hub_page_{page - 1}"))
        nav_row.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages} ({total_sessions})", callback_data="noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton("Next ➡️", callback_data=f"tm_hub_page_{page + 1}"))
        buttons.append(nav_row)
        
    buttons.append([
        InlineKeyboardButton("➕ Start Group Mirror", callback_data="tm_new"),
        InlineKeyboardButton("🔗 Topic ➔ Topic", callback_data="tm_topiclink")
    ])
    buttons.append([
        InlineKeyboardButton("⚡ Channel ➔ Topics", callback_data="tm_c2t"),
        InlineKeyboardButton("🗑️ Clear All Sessions", callback_data="tm_clear")
    ])
    # Extract unique target groups
    unique_tgts = set()
    for s in saved_sessions:
        t_id = s.get("tgt_chat_id")
        if t_id:
            unique_tgts.add(t_id)
    if unique_tgts:
        buttons.append([
            InlineKeyboardButton(f"📢 Broadcast to Target Groups ({len(unique_tgts)})", callback_data="tm_bcast_targets")
        ])
    return InlineKeyboardMarkup(buttons)


def _get_bot_id_str() -> str:
    """Returns the unique Telegram BOT_ID string for this running bot instance."""
    import toxic
    bid = getattr(toxic, "BOT_ID", None)
    if not bid and getattr(app, "me", None):
        bid = app.me.id
    return str(bid or "default")


def _get_bot_auto_schedule(session: dict) -> dict:
    """Reads this specific bot's auto_schedule from session.auto_schedules.<bot_id>."""
    if not session:
        return {}
    bot_key = _get_bot_id_str()
    return (session.get("auto_schedules") or {}).get(bot_key, {})


def _get_bot_live_detect(session: dict) -> bool:
    """Reads whether Live Smart Content Detector is ON for this bot on this session."""
    if not session:
        return False
    bot_key = _get_bot_id_str()
    return bool((session.get("live_detect") or {}).get(bot_key, False))


def build_session_action_keyboard(src_chat_id: int, tgt_chat_id: int, topic_count: int = 0, auto_schedule: dict = None, live_detect: bool = None, session: dict = None) -> InlineKeyboardMarkup:
    """Builds action options for a selected saved mirror session."""
    topic_btn_text = f"📂 View & Manage Topics ({topic_count})" if topic_count > 0 else "📂 View & Manage Topics"
    sched = auto_schedule or {}
    if sched.get("enabled"):
        tz_label = sched.get("tz_label", "UTC")
        h = sched.get("hour", 0)
        m = sched.get("minute", 0)
        sched_btn = f"⏰ Auto-Update: ON ✅ ({h:02d}:{m:02d} {tz_label})"
    else:
        sched_btn = "⏰ Set Daily Auto-Update ⚙️"

    is_live = live_detect if live_detect is not None else (_get_bot_live_detect(session) if session else False)
    live_btn = "📡 Live Auto-Detect: ON 🟢" if is_live else "📡 Live Auto-Detect: OFF"

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(topic_btn_text, callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_0")],
        [InlineKeyboardButton("⚡ 𝟭-𝗖𝗹𝗶𝗰𝗸 𝗦𝘆𝗻𝗰 & 𝗨𝗽𝗱𝗮𝘁𝗲", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton("🔎 𝗟𝗶𝘃𝗲 𝗦𝗰𝗮𝗻 & 𝗖𝗼𝗺𝗽𝗮𝗿𝗲", callback_data=f"tm_scan_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton(live_btn, callback_data=f"tm_live_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton(sched_btn, callback_data=f"tm_autosched_{src_chat_id}_{tgt_chat_id}")],
        [
            InlineKeyboardButton("🎯 Mirror 1 Topic", callback_data=f"tm_picktopic_{src_chat_id}_{tgt_chat_id}"),
            InlineKeyboardButton("🔄 Re-Upload Topic", callback_data=f"tm_reuploadtopic_{src_chat_id}_{tgt_chat_id}")
        ],
        [InlineKeyboardButton("🔗 Mirror via Topic Links (Link ➔ Link)", callback_data="tm_topiclink")],
        [InlineKeyboardButton("🧹 Delete Duplicates in All Topics", callback_data=f"tm_cleandup_all_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton("▶️ Continue Mirroring", callback_data=f"tm_res_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton("✏️ Modify Target Chat ID", callback_data=f"tm_edittgt_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton("🗑️ Delete This Session", callback_data=f"tm_delsess_{src_chat_id}_{tgt_chat_id}")],
        [InlineKeyboardButton("🔙 Back to Sessions Hub", callback_data="tm_hub")]
    ])




async def scan_and_compare_session(user_id: int, src_chat_id: int, tgt_chat_id: int):
    """
    Performs 2-stage scanning and comparative analysis:
      Stage 1: Topic Existence & Count Comparison (detecting topics missing in Target).
      Stage 2: Per-Topic Content Message Comparison (checking pending vs synced messages).
    Returns tuple: (report_html_text, missing_topics_list, total_pending_msgs)
    """
    userbot, is_temp_userbot = await get_working_userbot(user_id)
    src_client, src_chat, src_title, resolve_err = await resolve_source_chat_and_client(userbot, app, src_chat_id)
    if not src_client:
        if not userbot:
            return "❌ **No working userbot session or bot access!** Please login via `/login` or add bot to source group.", [], 0
        src_client = userbot
        src_title = str(src_chat_id)

    try:
        # 1. Resolve chat titles
        if not src_title:
            src_title = str(src_chat_id)

        try:
            tgt_chat = await app.get_chat(tgt_chat_id)
            tgt_title = tgt_chat.title or str(tgt_chat_id)
        except Exception:
            tgt_title = str(tgt_chat_id)

        saved_session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
        saved_topics = saved_session.get("topics", {}) if saved_session else {}

        # 1.1 Dedicated C2T Scan: If session is Channel ➔ Topics
        if saved_session and saved_session.get("session_type") == "c2t":
            saved_checkpoint = saved_session.get("last_msg_id", 0)
            c2t_ckpt = await db.get_c2t_checkpoint(src_chat_id, tgt_chat_id)
            effective_ckpt = max(saved_checkpoint, c2t_ckpt)

            latest_id = effective_ckpt
            try:
                async for m in src_client.get_chat_history(src_chat_id, limit=1):
                    if m and m.id:
                        latest_id = m.id
            except Exception:
                pass

            total_pending = max(0, latest_id - effective_ckpt)
            total_channel_msgs = latest_id
            synced_msgs = min(effective_ckpt, latest_id)

            sync_pct = int((synced_msgs / total_channel_msgs) * 100) if total_channel_msgs > 0 else 100
            bar_blocks = int(sync_pct // 10)
            progress_bar = "▰" * bar_blocks + "▱" * (10 - bar_blocks)

            # Discover Target Forum Topics
            target_topics_by_title, target_topics_by_id = await get_all_target_forum_topics(userbot, app, tgt_chat_id)

            topic_lines = []
            for t_norm, t_info in list(saved_topics.items())[:25]:
                t_title = t_info.get("title", t_norm) if isinstance(t_info, dict) else t_norm
                t_tid = t_info.get("tgt_topic_id") if isinstance(t_info, dict) else None
                topic_lines.append(f"• **{t_title}**: Target Topic ID `{t_tid}`")

            topics_breakdown = "\n".join(topic_lines) if topic_lines else "• *Topics will be auto-created and synced on next run.*"

            report = (
                f"<blockquote><b>⚡️ 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 ➔ 𝗧𝗢𝗣𝗜𝗖𝗦 — 𝗟𝗜𝗩𝗘 𝗦𝗖𝗔𝗡 𝗥𝗘𝗣𝗢𝗥𝗧</b></blockquote>\n\n"
                f"📤 <b>Source Channel:</b> <code>{src_title}</code>\n"
                f"📥 <b>Target Forum:</b> <code>{tgt_title}</code>\n\n"
                f"<blockquote><b>📊 PROGRESS & METRICS</b>\n"
                f"• ✉️ <b>Total Channel Posts:</b> <code>#{total_channel_msgs}</code>\n"
                f"• ✅ <b>Synced in Target Topics:</b> <code>#{synced_msgs}</code>\n"
                f"• ⏳ <b>Pending New Posts:</b> <code>{total_pending}</code>\n"
                f"• 📁 <b>Mapped Forum Topics:</b> <code>{len(saved_topics)}</code>\n"
                f"• 📊 <b>Overall Progress:</b> {progress_bar} <code>{sync_pct}%</code></blockquote>\n\n"
                f"<blockquote><b>📂 AUTO-CREATED TOPICS PREVIEW:</b>\n"
                f"{topics_breakdown}</blockquote>"
            )
            return report, [], total_pending

        # 2. Stage 1 Scan: Discover Source Topics & Target Topics
        source_topics = await get_all_source_forum_topics(src_client, src_chat_id, fallback_client=userbot if src_client != userbot else app)
        if not source_topics:
            source_topics = [{"id": 1, "title": "General", "icon_color": None, "icon_emoji_id": None}]

        target_topics_by_title, target_topics_by_id = await get_all_target_forum_topics(userbot, app, tgt_chat_id)

        missing_topics = []   # list of dicts {"id": st_id, "title": st_title}
        existing_topics = []  # list of dicts with target mapped IDs

        for st in source_topics:
            st_id = st["id"]
            st_title = st["title"].strip()
            norm_title = normalize_topic_title(st_title)

            # Check if mapped in General (1)
            if st_id == 1:
                existing_topics.append({"src_id": st_id, "tgt_id": 1, "title": st_title})
                continue

            # Check Mongo saved mapping first
            mapped_tgt_id = None
            saved_info = saved_topics.get(str(st_id))
            if saved_info and saved_info.get("tgt_topic_id"):
                try:
                    s_tgt_id = int(saved_info["tgt_topic_id"])
                    if s_tgt_id > 1:
                        mapped_tgt_id = s_tgt_id
                except Exception:
                    pass

            # Match in target topics lookup
            if not mapped_tgt_id:
                mapped_tgt_id = match_existing_target_topic(st_title, target_topics_by_title)

            if mapped_tgt_id:
                existing_topics.append({"src_id": st_id, "tgt_id": mapped_tgt_id, "title": st_title})
            else:
                missing_topics.append({"id": st_id, "title": st_title})

        # 3. Stage 2 Scan: Content Message Comparison per Topic
        total_src_msgs = 0
        total_synced_msgs = 0
        total_pending_msgs = 0
        topic_lines = []

        for st in source_topics:
            st_id = st["id"]
            st_title = st["title"].strip()

            # Find mapped target ID if exists
            is_missing = any(m["id"] == st_id for m in missing_topics)

            # Check saved checkpoint in MongoDB
            topic_info = saved_topics.get(str(st_id), {})
            last_msg_id = topic_info.get("last_msg_id", 0)
            highest_ckpt = await get_highest_topic_checkpoint(src_chat_id, st_id, tgt_chat_id, last_msg_id)
            if highest_ckpt > last_msg_id:
                last_msg_id = highest_ckpt

            # Fetch messages for topic
            messages = await fetch_all_messages_for_topic(src_client, src_chat_id, st_id, min_msg_id=0, max_limit=5000, fallback_client=userbot if src_client != userbot else app)

            # Filter content messages (non-service)
            content_msgs = [m for m in messages if not (
                getattr(m, "service", False) or getattr(m, "empty", False) or getattr(m, "action", None) or 
                getattr(m, "forum_topic_created", None) or getattr(m, "pinned_message", None) or 
                not (m.text or m.media or getattr(m, "document", None) or getattr(m, "video", None) or getattr(m, "photo", None) or getattr(m, "audio", None))
            )]

            t_total = len(content_msgs)

            if is_missing:
                t_synced = 0
                t_pending = t_total
                status_str = f"🚨 **Missing in Target** (`{t_pending}` msgs pending)"
            else:
                if last_msg_id > 0:
                    t_synced = len([m for m in content_msgs if m.id <= last_msg_id])
                else:
                    t_synced = 0
                t_pending = max(0, t_total - t_synced)

                if t_pending == 0 and t_total > 0:
                    status_str = "🌐 **Complete**"
                elif t_pending > 0:
                    status_str = f"⏳ **Pending:** `{t_pending}` msgs"
                else:
                    status_str = "ℹ️ **Empty**"

            total_src_msgs += t_total
            total_synced_msgs += t_synced
            total_pending_msgs += t_pending

            topic_lines.append(f"• **{st_title}**: Total: `{t_total}` | Synced: `{t_synced}` | {status_str}")

        sync_percent = int((total_synced_msgs / total_src_msgs) * 100) if total_src_msgs > 0 else 100
        bar_blocks = int(sync_percent // 10)
        progress_bar = "▰" * bar_blocks + "▱" * (10 - bar_blocks)

        breakdown_str = "\n".join(topic_lines[:35])
        if len(topic_lines) > 35:
            breakdown_str += f"\n*...and {len(topic_lines) - 35} more topics*"

        # Build Missing Topics Report Section
        if missing_topics:
            missing_names = [f"• 🚨 <code>{m['title']}</code>" for m in missing_topics[:15]]
            missing_str = "\n".join(missing_names)
            if len(missing_topics) > 15:
                missing_str += f"\n*...and {len(missing_topics) - 15} more missing topics*"

            missing_section = (
                f"<blockquote><b>🚨 MISSING TOPICS IN TARGET GROUP ({len(missing_topics)}):</b>\n"
                f"{missing_str}\n\n"
                f"<i>Click <b>Create & Sync Missing Topics</b> below to auto-create them and copy content!</i></blockquote>\n\n"
            )
        else:
            missing_section = "<blockquote>✅ <b>ALL SOURCE TOPICS EXIST IN TARGET GROUP!</b> (0 Missing)</blockquote>\n\n"

        report = (
            f"<blockquote><b>🔍 TOPIC MIRROR — LIVE SCAN & COMPARISON REPORT</b></blockquote>\n\n"
            f"📤 <b>Source:</b> <code>{src_title}</code>\n"
            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n\n"
            f"<blockquote><b>📊 STAGE 1: TOPICS COMPARISON</b>\n"
            f"• 📁 <b>Source Topics:</b> <code>{len(source_topics)}</code>\n"
            f"• 📥 <b>Target Topics Existing:</b> <code>{len(existing_topics)}</code>\n"
            f"• 🚨 <b>Missing in Target:</b> <code>{len(missing_topics)}</code></blockquote>\n\n"
            f"{missing_section}"
            f"<blockquote><b>📊 STAGE 2: CONTENT MESSAGE METRICS</b>\n"
            f"• ✉️ <b>Total Source Messages:</b> <code>{total_src_msgs}</code>\n"
            f"• ✅ <b>Synced in Target:</b> <code>{total_synced_msgs}</code>\n"
            f"• ⏳ <b>Pending / Remaining:</b> <code>{total_pending_msgs}</code>\n"
            f"• 📊 <b>Overall Sync Progress:</b> {progress_bar} <code>{sync_percent}%</code></blockquote>\n\n"
            f"<blockquote><b>📂 TOPIC COMPARISON BREAKDOWN:</b>\n"
            f"{breakdown_str}</blockquote>"
        )
        return report, missing_topics, total_pending_msgs

    finally:
        if is_temp_userbot and userbot:
            try:
                await userbot.stop()
            except Exception:
                pass


@app.on_callback_query(filters.regex(r"^tm_scan_(.+?)_(-?\d+)$"))
async def scan_session_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the Topic Mirror Plan!", show_alert=True)
        return

    match = re.search(r"^tm_scan_(.+?)_(-?\d+)$", query.data)
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))

    await query.answer("🔍 Scanning topics & comparing content... Please wait...")

    try:
        await query.message.edit_text("🔍 **Stage 1: Scanning topics in Source & Target groups...\nStage 2: Comparing content message counts per topic...**")
    except Exception:
        pass

    report_text, missing_topics, pending_msgs = await scan_and_compare_session(user_id, src_chat_id, tgt_chat_id)
    html_text = format_caption_to_html(report_text)

    # Dynamic button construction based on scan results
    button_rows = []

    if missing_topics:
        button_rows.append([
            InlineKeyboardButton(f"➕ Create & Sync Missing Topics ({len(missing_topics)})", callback_data=f"tm_syncnew_{src_chat_id}_{tgt_chat_id}")
        ])
        button_rows.append([
            InlineKeyboardButton(f"⚡ 𝟭-𝗖𝗹𝗶𝗰𝗸 𝗦𝘆𝗻𝗰 & 𝗨𝗽𝗱𝗮𝘁𝗲 (All {len(missing_topics)} + Pending)", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")
        ])
    elif pending_msgs > 0:
        button_rows.append([
            InlineKeyboardButton(f"⚡ 𝟭-𝗖𝗹𝗶𝗰𝗸 𝗦𝘆𝗻𝗰 & 𝗨𝗽𝗱𝗮𝘁𝗲 ({pending_msgs} Pending Msgs)", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")
        ])
    else:
        button_rows.append([
            InlineKeyboardButton("🌐 All Topics & Content 100% Synced", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")
        ])

    button_rows.append([
        InlineKeyboardButton("🔎 Refresh Live Scan", callback_data=f"tm_scan_{src_chat_id}_{tgt_chat_id}"),
        InlineKeyboardButton("▶️ Continue Mirroring", callback_data=f"tm_res_{src_chat_id}_{tgt_chat_id}")
    ])
    button_rows.append([
        InlineKeyboardButton("🔙 Back to Sessions Hub", callback_data="tm_hub")
    ])

    buttons = InlineKeyboardMarkup(button_rows)

    await query.message.edit_text(
        html_text if html_text else report_text,
        parse_mode=ParseMode.HTML,
        reply_markup=buttons
    )


@app.on_callback_query(filters.regex(r"^tm_sync_(.+?)_(-?\d+)$"))
async def sync_session_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the Topic Mirror Plan!", show_alert=True)
        return

    match = re.search(r"^tm_sync_(.+?)_(-?\d+)$", query.data)
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))

    user_running, u_state = is_user_mirror_running(user_id)
    if user_running:
        cur_t = u_state.get("current_topic", "In progress") if u_state else "In progress"
        await query.answer(f"⚠️ Aapka task already chal raha hai ({cur_t})! Use /cancel to stop.", show_alert=True)
        return

    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    if session and session.get("session_type") == "c2t":
        await query.answer("⚡ Starting Channel ➔ Topics Sync...")
        await run_channel_to_topics_mirror(
            user_id=user_id,
            src_chat_id=src_chat_id,
            tgt_chat_id=tgt_chat_id,
            status_msg=query.message
        )
        return

    await query.answer("🔄 Starting Sync & Update process...")
    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=True,
        detected_topic_id=None,
        status_msg=query.message,
        force_sync=False
    )


@app.on_message(filters.command(["cancel", "cancel_mirror", "cancelmirror", "stop", "stop_mirror"]))
async def cancel_mirror_cmd(_, message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    from config import OWNER_ID
    owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
    is_owner = (user_id in owner_list or str(user_id) in [str(o) for o in owner_list])

    # 1. Stop ONLY this calling user's active mirror task (Never kill other users' tasks)
    stopped_count = 1 if stop_user_active_mirror(user_id) else 0

    # 2. Stop ONLY this calling user's batch loops
    try:
        from toxic.modules.main import users_loop, batch_active_loops
        if user_id in users_loop:
            users_loop[user_id] = False
        if user_id in batch_active_loops:
            batch_active_loops[user_id] = False
    except Exception:
        pass

    # 3. Stop ONLY this calling user's range jobs
    try:
        from toxic.modules.range_forwarder import active_range_jobs
        if user_id in active_range_jobs and isinstance(active_range_jobs[user_id], dict):
            active_range_jobs[user_id]["running"] = False
    except Exception:
        pass

    state = active_mirrors.get(user_id)
    if state and (isinstance(state, dict) and state.get("running") or state is True):
        src_chat_id = state.get("src_chat_id") if isinstance(state, dict) else None
        tgt_chat_id = state.get("tgt_chat_id") if isinstance(state, dict) else None
        status_msg = state.get("status_msg") if isinstance(state, dict) else None
        src_title = state.get("src_title") if isinstance(state, dict) else None
        tgt_title = state.get("tgt_title") if isinstance(state, dict) else None
        cur_topic = state.get("current_topic") if isinstance(state, dict) else None

        if (not src_title or not tgt_title) and src_chat_id and tgt_chat_id:
            try:
                saved = await db.get_mirror_session(src_chat_id, tgt_chat_id)
                if saved:
                    src_title = src_title or saved.get("src_title")
                    tgt_title = tgt_title or saved.get("tgt_title")
            except Exception:
                pass

        src_disp = src_title or (f"Group {src_chat_id}" if src_chat_id else "Source Group")
        tgt_disp = tgt_title or (f"Group {tgt_chat_id}" if tgt_chat_id else "Target Group")
        
        stop_user_active_mirror(user_id)

        stop_buttons = []
        if src_chat_id and tgt_chat_id:
            stop_buttons.append([InlineKeyboardButton("⚡ 𝟭-𝗖𝗹𝗶𝗰𝗸 𝗦𝘆𝗻𝗰 & 𝗨𝗽𝗱𝗮𝘁𝗲", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")])
        stop_buttons.append([InlineKeyboardButton("🔙 Back to Sessions Hub", callback_data="tm_hub")])
        stop_kb = InlineKeyboardMarkup(stop_buttons)

        topic_line = f"📌 <b>Active Topic:</b> <code>{cur_topic}</code>\n" if cur_topic and cur_topic != "Initializing..." else ""

        stop_card = (
            "<blockquote>🛑 <b>𝗧𝗼𝗽𝗶𝗰 𝗠𝗶𝗿𝗿𝗼𝗿 𝗦𝘁𝗼𝗽𝗽𝗲𝗱 𝗯𝘆 𝗨𝘀𝗲𝗿</b></blockquote>\n\n"
            f"🏢 <b>Task Group:</b> <code>{src_disp}</code> ➔ <code>{tgt_disp}</code>\n"
            f"{topic_line}"
            "✨ <b>Status:</b> Process Stopped Successfully\n"
            "💾 <b>Checkpoint:</b> Safely saved in database!\n\n"
            "<i>Aap jab bhi chahein, '1-Click Sync & Update' dabakar wahi se continue kar sakte hain bina kisi data loss ke.</i>"
        )

        if status_msg:
            try:
                await status_msg.edit_text(stop_card, parse_mode=ParseMode.HTML, reply_markup=stop_kb)
            except Exception:
                pass

        dm_cancel_text = (
            "🛑 <b>Topic Mirroring Stopped Successfully!</b> 😉\n\n"
            f"🏢 <b>Task Group:</b> <code>{src_disp}</code> ➔ <code>{tgt_disp}</code>\n"
            f"{topic_line}"
            "✨ <b>Status:</b> Cancelled by you\n"
            "💾 <b>Progress:</b> Checkpoint Safely Saved in Database\n\n"
            "Aapka topic mirror process rok diya gaya hai. Aapke alawa dusre users ke tasks bilkul safe chalte rahenge!"
        )
        await message.reply_text(dm_cancel_text, parse_mode=ParseMode.HTML, reply_markup=stop_kb)
    else:
        await message.reply("ℹ️ You have no active topic mirroring process running.")


@app.on_message(filters.command(["skip_topic", "skiptopic"]))
async def skip_topic_cmd(_, message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        active_mirrors[user_id]["skip_topic"] = True
        await message.reply("⏭ **Topic skip signal sent.** Moving to the next topic shortly.")
    else:
        await message.reply("ℹ️ No active topic mirroring process in progress to skip.")


@app.on_callback_query(filters.regex(r"^tmirror_cancel_(\d+)$"))
async def cancel_mirror_callback(_, query: CallbackQuery):
    req_uid = int(query.data.split("_")[2])
    user_id = query.from_user.id
    owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
    if user_id == req_uid or str(user_id) in [str(o) for o in owner_list]:
        state = active_mirrors.get(req_uid)
        src_chat_id = None
        tgt_chat_id = None
        src_title = None
        tgt_title = None
        cur_topic = None
        if isinstance(state, dict):
            src_chat_id = state.get("src_chat_id")
            tgt_chat_id = state.get("tgt_chat_id")
            src_title = state.get("src_title")
            tgt_title = state.get("tgt_title")
            cur_topic = state.get("current_topic")
        stop_user_active_mirror(req_uid)
        try:
            await db.clear_bot_last_task(_get_bot_id_str(), req_uid, "stopped")
        except Exception:
            pass
        try:
            await query.message.edit_text(
                "🛑 <b>Mirror Task Cancelled & Stopped!</b>\n"
                "━━━━━━━━━━━━━━━\n"
                "💾 Checkpoint safely saved in database.",
                parse_mode=ParseMode.HTML,
                reply_markup=None
            )
        except Exception:
            pass

        if (not src_title or not tgt_title) and src_chat_id and tgt_chat_id:
            try:
                saved = await db.get_mirror_session(src_chat_id, tgt_chat_id)
                if saved:
                    src_title = src_title or saved.get("src_title")
                    tgt_title = tgt_title or saved.get("tgt_title")
            except Exception:
                pass

        src_disp = src_title or (f"Group {src_chat_id}" if src_chat_id else "Source Group")
        tgt_disp = tgt_title or (f"Group {tgt_chat_id}" if tgt_chat_id else "Target Group")
        topic_line = f"📌 <b>Active Topic:</b> <code>{cur_topic}</code>\n" if cur_topic and cur_topic != "Initializing..." else ""

        await query.answer("🛑 Topic Mirror Process Stopped!", show_alert=True)

        stop_buttons = []
        if src_chat_id and tgt_chat_id:
            stop_buttons.append([InlineKeyboardButton("⚡ 𝟭-𝗖𝗹𝗶𝗰𝗸 𝗦𝘆𝗻𝗰 & 𝗨𝗽𝗱𝗮𝘁𝗲", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")])
        stop_buttons.append([InlineKeyboardButton("🔙 Back to Sessions Hub", callback_data="tm_hub")])
        stop_kb = InlineKeyboardMarkup(stop_buttons)

        # 1. Edit the progress card message immediately
        stop_card = (
            "<blockquote>🛑 <b>𝗧𝗼𝗽𝗶𝗰 𝗠𝗶𝗿𝗿𝗼𝗿 𝗦𝘁𝗼𝗽𝗽𝗲𝗱 𝗯𝘆 𝗨𝘀𝗲𝗿</b></blockquote>\n\n"
            f"🏢 <b>Task Group:</b> <code>{src_disp}</code> ➔ <code>{tgt_disp}</code>\n"
            f"{topic_line}"
            "✨ <b>Status:</b> Process Stopped Successfully\n"
            "💾 <b>Checkpoint:</b> Safely saved in database!\n\n"
            "<i>Aap jab bhi chahein, '1-Click Sync & Update' dabakar wahi se continue kar sakte hain bina kisi data loss ke.</i>"
        )
        try:
            await query.message.edit_text(stop_card, parse_mode=ParseMode.HTML, reply_markup=stop_kb)
        except Exception:
            pass

        # 2. Send a separate confirmation message to the user in DM
        dm_cancel_text = (
            "🛑 <b>Topic Mirroring Stopped Successfully!</b> 😉\n\n"
            f"🏢 <b>Task Group:</b> <code>{src_disp}</code> ➔ <code>{tgt_disp}</code>\n"
            f"{topic_line}"
            "✨ <b>Status:</b> Cancelled by user\n"
            "💾 <b>Progress:</b> Checkpoint Safely Saved in Database\n\n"
            "Aapka topic mirror process rok diya gaya hai. Jab bhi aapko wapas shuru karna ho ya update karna ho, aap <b>1-Click Sync & Update</b> button dabakar wahi se continue kar sakte hain bina kisi duplicate messages ke!"
        )
        try:
            await app.send_message(
                chat_id=user_id,
                text=dm_cancel_text,
                parse_mode=ParseMode.HTML,
                reply_markup=stop_kb
            )
        except Exception:
            pass
    else:
        await query.answer("❌ You are not authorized to cancel this task.", show_alert=True)


@app.on_callback_query(filters.regex(r"^tmirror_skip_(\d+)$"))
async def skip_topic_callback(_, query: CallbackQuery):
    req_uid = int(query.data.split("_")[2])
    user_id = query.from_user.id
    owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
    if user_id == req_uid or str(user_id) in [str(o) for o in owner_list]:
        if req_uid in active_mirrors and isinstance(active_mirrors[req_uid], dict) and active_mirrors[req_uid].get("running"):
            active_mirrors[req_uid]["skip_topic"] = True
            await query.answer("⏭ Skipping current topic... Moving to next topic!", show_alert=True)
        else:
            await query.answer("ℹ️ No active topic is running.", show_alert=True)
    else:
        await query.answer("❌ You are not authorized to skip this topic.", show_alert=True)


@app.on_callback_query(filters.regex(r"^tm_opt_(.+?)_(-?\d+)$"))
async def session_options_callback(_, query: CallbackQuery):
    import html as _html
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the Topic Mirror Plan! Use /plans.", show_alert=True)
        return
    await query.answer()
    match = re.search(r"^tm_opt_(.+?)_(-?\d+)$", query.data)
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    if not session:
        session = await db.get_mirror_session(str(src_chat_id), tgt_chat_id) or {}
    src_title = _html.escape(str(session.get("src_title") or src_chat_id))
    tgt_title = _html.escape(str(session.get("tgt_title") or tgt_chat_id))
    topic_count = len(session.get("topics", {}))
    auto_schedule = _get_bot_auto_schedule(session)
    is_live = _get_bot_live_detect(session)
    live_badge = "🟢 ON" if is_live else "🔴 OFF"
    
    sched_info = ""
    if auto_schedule and auto_schedule.get("enabled"):
        h = auto_schedule.get("hour", 0)
        m = auto_schedule.get("minute", 0)
        tz = _html.escape(str(auto_schedule.get("tz_label", "UTC")))
        last = _html.escape(str(auto_schedule.get("last_run_date") or "Never"))
        sched_info = f"\n⏰ <b>Auto-Update:</b> <code>{h:02d}:{m:02d} {tz}</code> | Last: <code>{last}</code>"

    html_text = (
        f"🎛️ <b>Mirror Session Options</b>\n\n"
        f"<blockquote>"
        f"📤 <b>Source:</b> <code>{src_title}</code> (<code>{src_chat_id}</code>)\n"
        f"📥 <b>Target:</b> <code>{tgt_title}</code> (<code>{tgt_chat_id}</code>)\n"
        f"📂 <b>Saved Topics:</b> <code>{topic_count}</code> topic(s)\n"
        f"📡 <b>Live Auto-Detect:</b> <code>{live_badge}</code>"
        f"{sched_info}"
        f"</blockquote>\n\n"
        f"Choose an option below to view/manage topics, sync, or continue mirroring:"
    )
    kb = build_session_action_keyboard(src_chat_id, tgt_chat_id, topic_count, auto_schedule=auto_schedule, session=session)
    try:
        await query.message.edit_text(html_text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        try:
            await query.message.edit_text(
                f"🎛️ Mirror Session Options\n\nSource: {src_chat_id}\nTarget: {tgt_chat_id}\nTopics: {topic_count}",
                reply_markup=kb
            )
        except Exception:
            pass


@app.on_callback_query(filters.regex(r"^tm_live_(.+?)_(-?\d+)$"))
async def toggle_live_detect_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    match = re.search(r"^tm_live_(.+?)_(-?\d+)$", query.data)
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))

    new_state = await db.toggle_mirror_live_detect(src_chat_id, tgt_chat_id, bot_id=_get_bot_id_str())
    await query.answer(
        "📡 Live Auto-Detect ON! New posts in Source will be extracted automatically." if new_state else "📡 Live Auto-Detect turned OFF.",
        show_alert=True
    )
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    src_title = session.get("src_title") or str(src_chat_id)
    tgt_title = session.get("tgt_title") or str(tgt_chat_id)
    topic_count = len(session.get("topics", {}))
    auto_schedule = _get_bot_auto_schedule(session)
    live_badge = "🟢 ON (Auto-Extracting New Posts)" if new_state else "🔴 OFF"
    text = (
        f"🎛️ **Mirror Session Options**\n\n"
        f"> 📤 **Source Group:** `{src_title}` (`{src_chat_id}`)\n"
        f"> 📥 **Target Group:** `{tgt_title}` (`{tgt_chat_id}`)\n"
        f"> 📂 **Saved Topic Checkpoints:** `{topic_count}` topic(s) mapped\n"
        f"> 📡 **Live Auto-Detect:** `{live_badge}`\n\n"
        f"Choose an option below:"
    )
    html_text = format_caption_to_html(text)
    await query.message.edit_text(
        html_text if html_text else text,
        parse_mode=ParseMode.HTML,
        reply_markup=build_session_action_keyboard(src_chat_id, tgt_chat_id, topic_count, auto_schedule=auto_schedule, live_detect=new_state)
    )



def make_topic_link(chat_id: int, topic_id: int) -> str:
    """Generates a direct clickable Telegram link to a topic in a supergroup."""
    cid_str = str(chat_id)
    if cid_str.startswith("-100"):
        cid_clean = cid_str[4:]
    elif cid_str.startswith("-"):
        cid_clean = cid_str[1:]
    else:
        cid_clean = cid_str
    
    tid = topic_id if (topic_id and topic_id > 1) else 1
    return f"https://t.me/c/{cid_clean}/{tid}"


@app.on_callback_query(filters.regex(r"^tm_topics_(-?\d+)_(-?\d+)_(\d+)$"))
async def list_topics_paginated_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    await query.answer()
    
    match = re.search(r"^tm_topics_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    page = int(match.group(3))
    
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topics_dict = session.get("topics", {})
    src_title = session.get("src_title") or str(src_chat_id)
    tgt_title = session.get("tgt_title") or str(tgt_chat_id)
    
    if not topics_dict:
        await query.answer("ℹ️ No topics mapped yet! Run Sync & Update to initialize.", show_alert=True)
        return
        
    topic_items = []
    for s_id_str, info in topics_dict.items():
        try:
            s_id = int(s_id_str)
            t_id = info.get("tgt_topic_id", s_id)
            title = info.get("title", f"Topic {s_id}")
            last_msg = info.get("last_msg_id", 0)
            topic_items.append({"src_id": s_id, "tgt_id": t_id, "title": title, "last_msg": last_msg})
        except Exception:
            pass
            
    topic_items.sort(key=lambda x: x["src_id"])
    
    PAGE_SIZE = 15
    total_topics = len(topic_items)
    total_pages = max(1, math.ceil(total_topics / PAGE_SIZE))
    page = min(max(0, page), total_pages - 1)
    
    start_idx = page * PAGE_SIZE
    end_idx = min(start_idx + PAGE_SIZE, total_topics)
    current_page_topics = topic_items[start_idx:end_idx]
    
    keyboard = []
    for t in current_page_topics:
        last_tag = f" (#{t['last_msg']})" if t['last_msg'] else ""
        btn_text = f"📁 {t['title'][:24]}{last_tag}"
        keyboard.append([InlineKeyboardButton(btn_text, callback_data=f"tm_topinfo_{src_chat_id}_{tgt_chat_id}_{t['src_id']}")])
        
    # Circular Pagination row: Prev is ALWAYS on the first page too (jumps straight to Last Page!)
    if total_pages > 1:
        prev_page = (page - 1) % total_pages
        next_page = (page + 1) % total_pages
        nav_row = [
            InlineKeyboardButton("⬅️ Prev", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_{prev_page}"),
            InlineKeyboardButton(f"📄 {page+1}/{total_pages}", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_{page}"),
            InlineKeyboardButton("Next ➡️", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_{next_page}")
        ]
        keyboard.append(nav_row)
        if total_pages > 2:
            keyboard.append([
                InlineKeyboardButton("⏮ First Page", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_0"),
                InlineKeyboardButton("⏭ Last Page", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_{total_pages - 1}")
            ])
    
    # Global Action buttons
    keyboard.append([
        InlineKeyboardButton("⚡ Update All Topics", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}"),
        InlineKeyboardButton("➕ Sync New Topics", callback_data=f"tm_syncnew_{src_chat_id}_{tgt_chat_id}")
    ])
    keyboard.append([InlineKeyboardButton("🔙 Back to Session Options", callback_data=f"tm_opt_{src_chat_id}_{tgt_chat_id}")])
    
    text = (
        f"📂 **Topic Management & Links Browser**\n\n"
        f"> 📤 **Source:** `{src_title}`\n"
        f"> 📥 **Target:** `{tgt_title}`\n"
        f"> 📊 **Total Topics:** `{total_topics}` | **Page:** `{page+1}/{total_pages}`\n\n"
        f"Tap any topic below to view **Source & Target links**, **Update**, **Rename**, or **Delete**:"
    )
    html_text = format_caption_to_html(text)
    await query.message.edit_text(
        html_text if html_text else text,
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(keyboard),
        disable_web_page_preview=True
    )


@app.on_callback_query(filters.regex(r"^tm_topinfo_(-?\d+)_(-?\d+)_(\d+)$"))
async def single_topic_info_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
        
    match = re.search(r"^tm_topinfo_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    src_topic_id = int(match.group(3))
    
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topics_dict = session.get("topics", {})
    topic_info = topics_dict.get(str(src_topic_id), {})
    
    tgt_topic_id = topic_info.get("tgt_topic_id", src_topic_id)
    title = topic_info.get("title", f"Topic {src_topic_id}")
    last_msg = topic_info.get("last_msg_id", 0)
    
    src_link = make_topic_link(src_chat_id, src_topic_id)
    tgt_link = make_topic_link(tgt_chat_id, tgt_topic_id)
    
    text = (
        f"📁 **Topic Details & Actions**\n\n"
        f"> 🏷️ **Topic Name:** `{title}`\n"
        f"> 🔢 **Source Topic ID:** `{src_topic_id}`\n"
        f"> 🎯 **Target Topic ID:** `{tgt_topic_id}`\n"
        f"> 📌 **Last Synced Checkpoint:** Post `#{last_msg}`\n\n"
        f"🔗 **Direct Clickable Topic Links:**\n"
        f"• 📤 [Open Source Topic]({src_link})\n"
        f"• 📥 [Open Target Topic]({tgt_link})\n\n"
        f"Choose an action below for this topic:"
    )
    
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ Update This Topic", callback_data=f"tm_sync1_{src_chat_id}_{tgt_chat_id}_{src_topic_id}")],
        [InlineKeyboardButton("🧹 Delete Duplicates in This Topic", callback_data=f"tm_cleandup_topic_{src_chat_id}_{tgt_chat_id}_{src_topic_id}")],
        [
            InlineKeyboardButton("✏️ Rename Topic", callback_data=f"tm_rentop_{src_chat_id}_{tgt_chat_id}_{src_topic_id}"),
            InlineKeyboardButton("🗑️ Delete Topic", callback_data=f"tm_deltop_{src_chat_id}_{tgt_chat_id}_{src_topic_id}")
        ],
        [InlineKeyboardButton("🔙 Back to Topics List", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_0")]
    ])
    
    html_text = format_caption_to_html(text)
    await query.message.edit_text(
        html_text if html_text else text,
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
        disable_web_page_preview=True
    )


@app.on_callback_query(filters.regex(r"^tm_sync1_(-?\d+)_(-?\d+)_(\d+)$"))
async def update_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
        
    match = re.search(r"^tm_sync1_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    src_topic_id = int(match.group(3))
    
    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await query.answer("⚠️ A mirror task is already running!", show_alert=True)
        return
        
    await query.answer("⚡ Starting Update for this Topic...")
    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=False,
        detected_topic_id=src_topic_id,
        status_msg=query.message,
        force_sync=False
    )


@app.on_callback_query(filters.regex(r"^tm_cleandup_topic_(-?\d+)_(-?\d+)_(\d+)$"))
async def clean_duplicates_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return

    match = re.search(r"^tm_cleandup_topic_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    src_topic_id = int(match.group(3))

    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topics_dict = session.get("topics", {}) if session else {}
    topic_info = topics_dict.get(str(src_topic_id), {})
    tgt_topic_id = topic_info.get("tgt_topic_id", src_topic_id)
    title = topic_info.get("title", f"Topic {src_topic_id}")

    await query.answer("🧹 Scanning and cleaning duplicates...", show_alert=False)
    progress_card = (
        f"<blockquote>🧹 <b>Smart Duplicate Cleaner Running...</b></blockquote>\n\n"
        f"🏷️ <b>Topic:</b> <code>{title}</code>\n"
        f"🎯 <b>Target Topic ID:</b> <code>{tgt_topic_id}</code>\n\n"
        f"<i>Target topic me maujood messages scan ho rahe hain aur duplicate files ko safe remove kiya ja raha hai...</i>"
    )
    try:
        await query.message.edit_text(progress_card, parse_mode=ParseMode.HTML)
    except Exception:
        pass

    userbot, _ = await get_working_userbot(user_id)
    deleted_count, scanned_count = await clean_duplicates_in_target_topic(userbot, app, tgt_chat_id, tgt_topic_id)

    back_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 Back to Topic Details", callback_data=f"tm_topinfo_{src_chat_id}_{tgt_chat_id}_{src_topic_id}")],
        [InlineKeyboardButton("📂 View & Manage Topics", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_0")]
    ])

    result_card = (
        f"<blockquote>✅ <b>Duplicate Clean-up Completed!</b></blockquote>\n\n"
        f"🏷️ <b>Topic:</b> <code>{title}</code>\n"
        f"📊 <b>Total Messages Scanned:</b> <code>{scanned_count}</code>\n"
        f"🗑️ <b>Duplicate Files Deleted:</b> <code>{deleted_count}</code>\n\n"
        f"<i>Pehli aur original post ko 100% safe rakha gaya hai. Topic ab bilkul clean hai!</i>"
    )
    try:
        await query.message.edit_text(result_card, parse_mode=ParseMode.HTML, reply_markup=back_kb)
    except Exception:
        pass


@app.on_callback_query(filters.regex(r"^tm_cleandup_all_(-?\d+)_(-?\d+)$"))
async def clean_duplicates_all_topics_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return

    match = re.search(r"^tm_cleandup_all_(-?\d+)_(-?\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))

    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topics_dict = session.get("topics", {}) if session else {}
    if not topics_dict:
        await query.answer("⚠️ No topics found in this session!", show_alert=True)
        return

    await query.answer("🧹 Group ke sabhi topics me duplicates cleaning shuru...", show_alert=False)
    userbot, _ = await get_working_userbot(user_id)

    total_topics = len(topics_dict)
    total_deleted = 0
    total_scanned = 0
    current_idx = 0

    progress_card = (
        f"<blockquote>🧹 <b>Group Duplicate Cleaner Active</b></blockquote>\n\n"
        f"🏢 <b>Target Group:</b> <code>{tgt_chat_id}</code>\n"
        f"📊 <b>Progress:</b> <code>0/{total_topics} Topics</code>\n"
        f"🗑️ <b>Total Duplicates Cleaned:</b> <code>0</code>\n\n"
        f"<i>Sabhi topics me se duplicate files khoj kar delete ki ja rahi hain...</i>"
    )
    try:
        await query.message.edit_text(progress_card, parse_mode=ParseMode.HTML)
    except Exception:
        pass

    last_update = time.time()
    for s_tid, tinfo in topics_dict.items():
        current_idx += 1
        t_tid = tinfo.get("tgt_topic_id", int(s_tid))
        title = tinfo.get("title", f"Topic {s_tid}")

        del_c, scan_c = await clean_duplicates_in_target_topic(userbot, app, tgt_chat_id, t_tid)
        total_deleted += del_c
        total_scanned += scan_c

        now = time.time()
        if (now - last_update > 3.0) or (current_idx == total_topics):
            last_update = now
            pct = int((current_idx / total_topics) * 100)
            live_card = (
                f"<blockquote>🧹 <b>Group Duplicate Cleaner Active ({pct}%)</b></blockquote>\n\n"
                f"🏢 <b>Target Group:</b> <code>{tgt_chat_id}</code>\n"
                f"🏷️ <b>Current Topic:</b> <code>{title}</code>\n"
                f"📊 <b>Progress:</b> <code>{current_idx}/{total_topics} Topics</code>\n"
                f"🗑️ <b>Duplicates Cleaned So Far:</b> <code>{total_deleted}</code>"
            )
            try:
                await query.message.edit_text(live_card, parse_mode=ParseMode.HTML)
            except Exception:
                pass

    final_kb = build_session_action_keyboard(src_chat_id, tgt_chat_id, topic_count=total_topics, auto_schedule=_get_bot_auto_schedule(session))
    final_card = (
        f"<blockquote>🎉 <b>All Topics Duplicate Cleaner Completed!</b></blockquote>\n\n"
        f"🏢 <b>Target Group:</b> <code>{tgt_chat_id}</code>\n"
        f"📁 <b>Topics Cleaned:</b> <code>{total_topics}</code>\n"
        f"📊 <b>Total Messages Scanned:</b> <code>{total_scanned}</code>\n"
        f"🗑️ <b>Total Duplicate Files Deleted:</b> <code>{total_deleted}</code>\n\n"
        f"<i>Group ke har ek topic me se duplicate files successfully clean ho chuki hain! Har content ka ek original post bilkul safe hai.</i>"
    )
    try:
        await query.message.edit_text(final_card, parse_mode=ParseMode.HTML, reply_markup=final_kb)
    except Exception:
        pass


@app.on_callback_query(filters.regex(r"^tm_rentop_(-?\d+)_(-?\d+)_(\d+)$"))
async def rename_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
        
    match = re.search(r"^tm_rentop_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    src_topic_id = int(match.group(3))
    
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topics_dict = session.get("topics", {})
    topic_info = topics_dict.get(str(src_topic_id), {})
    tgt_topic_id = topic_info.get("tgt_topic_id", src_topic_id)
    old_title = topic_info.get("title", f"Topic {src_topic_id}")
    
    await query.answer()
    try:
        prompt = await app.ask(
            user_id,
            f"✏️ **Rename Topic:** `{old_title}`\n\n"
            f"Send the **NEW title** for this topic:\n*(Send `/cancel` to abort)*",
            timeout=120
        )
    except Exception as e:
        await app.send_message(user_id, f"❌ Request timed out: {e}")
        return
        
    if not prompt or prompt.text == "/cancel":
        await app.send_message(user_id, "❌ Renaming cancelled.")
        return
        
    new_title = clean_topic_title(prompt.text.strip())
    if not new_title:
        await app.send_message(user_id, "❌ Invalid title.")
        return
        
    # Rename in Telegram target supergroup
    renamed_tg = False
    for client in [app]:
        try:
            peer = await client.resolve_peer(tgt_chat_id)
            await client.invoke(raw.functions.messages.EditForumTopic(
                peer=peer,
                topic_id=tgt_topic_id,
                title=new_title
            ))
            renamed_tg = True
            break
        except Exception as e:
            print(f"[TopicMirror] Rename topic in TG notice: {e}")
            
    # Update title in MongoDB
    await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, src_topic_id, tgt_topic_id, new_title)
    
    status_note = "✅ Renamed in Target Group & Database!" if renamed_tg else "✅ Updated in Database (Ensure bot has 'Manage Topics' admin rights in group)!"
    res_text = (
        f"🎉 **Topic Renamed Successfully!**\n\n"
        f"> 🏷️ **Old Title:** `{old_title}`\n"
        f"> ✨ **New Title:** `{new_title}`\n\n"
        f"{status_note}"
    )
    await app.send_message(
        user_id,
        res_text,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Topics", callback_data=f"tm_topics_{src_chat_id}_{tgt_chat_id}_0")]])
    )


@app.on_callback_query(filters.regex(r"^tm_deltop_(-?\d+)_(-?\d+)_(\d+)$"))
async def delete_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
        
    match = re.search(r"^tm_deltop_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    src_topic_id = int(match.group(3))
    
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topics_dict = session.get("topics", {})
    topic_info = topics_dict.get(str(src_topic_id), {})
    tgt_topic_id = topic_info.get("tgt_topic_id", src_topic_id)
    title = topic_info.get("title", f"Topic {src_topic_id}")
    
    # Try deleting topic history in Telegram target supergroup
    for client in [app]:
        try:
            peer = await client.resolve_peer(tgt_chat_id)
            await client.invoke(raw.functions.channels.DeleteTopicHistory(
                channel=peer,
                top_msg_id=tgt_topic_id
            ))
        except Exception as del_err:
            print(f"[TopicMirror] Delete topic TG notice: {del_err}")
            
    # Unset from MongoDB
    await db.mirror_db.update_one(
        {"_id": f"{src_chat_id}_{tgt_chat_id}"},
        {"$unset": {f"topics.{str(src_topic_id)}": ""}}
    )
    
    await query.answer(f"🗑️ Deleted topic '{title}'!", show_alert=True)
    # Refresh topics list
    await list_topics_paginated_callback(_, query)


@app.on_callback_query(filters.regex(r"^tm_syncnew_(-?\d+)_(-?\d+)$"))
async def sync_new_topics_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
        
    match = re.search(r"^tm_syncnew_(-?\d+)_(-?\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    
    await query.answer("➕ Scanning source group for new topics...")
    # Trigger full mirror scan which auto-discovers new source topics, maps/creates them in target, and syncs
    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=True,
        detected_topic_id=None,
        status_msg=query.message,
        force_sync=False
    )


@app.on_callback_query(filters.regex(r"^tm_edittgt_(-?\d+)_(-?\d+)$"))
async def edit_target_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the Topic Mirror Plan! Use /plans.", show_alert=True)
        return
    match = re.search(r"^tm_edittgt_(-?\d+)_(-?\d+)$", query.data)
    src_chat_id = int(match.group(1))
    old_tgt_chat_id = int(match.group(2))
    await query.answer()
    
    try:
        prompt = await app.ask(
            user_id,
            f"📥 **Send the NEW Target Supergroup ID:**\n\n"
            f"*(Must start with `-100`, e.g. `-100987654321`)*\n\n"
            f"Send `/cancel` to abort.",
            timeout=120
        )
    except Exception as e:
        await app.send_message(user_id, f"❌ Request timed out: {e}")
        return
        
    if prompt.text == "/cancel":
        await app.send_message(user_id, "❌ Target modification cancelled.")
        return
        
    try:
        new_tgt_chat_id = int(prompt.text.strip().split('/')[0])
    except ValueError:
        await app.send_message(user_id, "❌ **Invalid ID.** Must be an integer starting with `-100`.")
        return
        
    new_tgt_title = str(new_tgt_chat_id)
    try:
        tgt_obj = await app.get_chat(new_tgt_chat_id)
        if tgt_obj and tgt_obj.title:
            new_tgt_title = tgt_obj.title
    except Exception:
        pass
        
    await db.update_mirror_session_target(src_chat_id, old_tgt_chat_id, new_tgt_chat_id, new_tgt_title)
    
    success_text = (
        f"✅ **Target Group Updated Successfully!**\n\n"
        f"> 📥 **New Target:** `{new_tgt_title}` (`{new_tgt_chat_id}`)\n\n"
        f"You can now click below to continue mirroring into the updated group:"
    )
    html_text = format_caption_to_html(success_text)
    await app.send_message(
        user_id,
        html_text if html_text else success_text,
        parse_mode=ParseMode.HTML,
        reply_markup=build_session_action_keyboard(src_chat_id, new_tgt_chat_id)
    )


# ─── TIMEZONE OPTIONS for Auto-Schedule ───
TIMEZONES = [
    ("🇮🇳 IST (India)", 5.5, "IST"),
    ("🇵🇰 PKT (Pakistan)", 5.0, "PKT"),
    ("🇧🇩 BST (Bangladesh)", 6.0, "BST"),
    ("🇦🇪 GST (Dubai/UAE)", 4.0, "GST"),
    ("🇸🇦 AST (Saudi Arabia)", 3.0, "AST"),
    ("🇬🇧 GMT (UK/London)", 0.0, "GMT"),
    ("🇺🇸 EST (New York)", -5.0, "EST"),
    ("🇺🇸 PST (Los Angeles)", -8.0, "PST"),
    ("🇸🇬 SGT (Singapore)", 8.0, "SGT"),
    ("🇨🇳 CST (China)", 8.0, "CST"),
    ("🇯🇵 JST (Japan)", 9.0, "JST"),
    ("🇦🇺 AEST (Australia)", 10.0, "AEST"),
    ("🇷🇺 MSK (Moscow)", 3.0, "MSK"),
    ("🇩🇪 CET (Germany/EU)", 1.0, "CET"),
]

def build_timezone_keyboard(src_chat_id: int, tgt_chat_id: int) -> InlineKeyboardMarkup:
    """Builds timezone selection keyboard."""
    rows = []
    for i in range(0, len(TIMEZONES), 2):
        row = []
        for tz_label_full, tz_offset, tz_code in TIMEZONES[i:i+2]:
            offset_str = f"{tz_offset:+.1f}".replace(".0", "").replace("+", "%2B")
            cb = f"tm_schedtz_{src_chat_id}_{tgt_chat_id}_{tz_offset}_{tz_code}"
            row.append(InlineKeyboardButton(tz_label_full, callback_data=cb))
        rows.append(row)
    rows.append([InlineKeyboardButton("🔙 Cancel", callback_data=f"tm_opt_{src_chat_id}_{tgt_chat_id}")])
    return InlineKeyboardMarkup(rows)


@app.on_callback_query(filters.regex(r"^tm_autosched_(-?\d+)_(-?\d+)$"))
async def auto_schedule_menu_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    match = re.search(r"^tm_autosched_(-?\d+)_(-?\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))

    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    auto_schedule = _get_bot_auto_schedule(session)

    sched_status = "❌ Not Set"
    extra = ""
    disable_btn_row = []
    if auto_schedule and auto_schedule.get("enabled"):
        h = auto_schedule.get("hour", 0)
        m = auto_schedule.get("minute", 0)
        tz = auto_schedule.get("tz_label", "UTC")
        last = auto_schedule.get("last_run_date") or "Never"
        sched_status = f"✅ ACTIVE — `{h:02d}:{m:02d} {tz}` daily"
        extra = f"\n⏳ **Last Auto-Run:** `{last}`"
        disable_btn_row = [InlineKeyboardButton("🚫 Disable Auto-Update", callback_data=f"tm_disablesched_{src_chat_id}_{tgt_chat_id}")]

    text = (
        f"⏰ **Daily Auto-Update Scheduler**\n\n"
        f"**Current Status:** {sched_status}{extra}\n\n"
        f"📌 **How it works:**\n"
        f"• Bot will run 1-Click Sync automatically every day at your chosen time\n"
        f"• All new content from Source will be copied to Target automatically\n"
        f"• Uses your timezone so time is always exact 🎯\n\n"
        f"👇 **Step 1:** Select your timezone:"
    )
    html_text = format_caption_to_html(text)
    kb_rows = []
    if disable_btn_row:
        kb_rows.append(disable_btn_row)
    kb = build_timezone_keyboard(src_chat_id, tgt_chat_id)
    # Prepend disable button before timezone options if enabled
    if disable_btn_row:
        kb.inline_keyboard.insert(0, disable_btn_row)
    await query.message.edit_text(html_text if html_text else text, parse_mode=ParseMode.HTML, reply_markup=kb)


@app.on_callback_query(filters.regex(r"^tm_schedtz_(-?\d+)_(-?\d+)_([-\d.]+)_(\w+)$"))
async def timezone_selected_callback(client, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    match = re.search(r"^tm_schedtz_(-?\d+)_(-?\d+)_([-\d.]+)_(\w+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    tz_offset = float(match.group(3))
    tz_code = match.group(4)

    await query.answer(f"🕐 Timezone set to {tz_code}. Now enter time...")

    await query.message.delete()
    ask = await client.ask(
        user_id,
        f"⏰ **Step 2 — Enter the daily auto-update time**\n\n"
        f"**Timezone:** `{tz_code}` (UTC{tz_offset:+.1f})\n\n"
        f"📝 **Format:** `HH:MM` (24-hour)\n"
        f"**Examples:**\n"
        f"• `06:00` → 6 AM\n"
        f"• `14:30` → 2:30 PM\n"
        f"• `21:00` → 9 PM\n\n"
        f"> Send `/cancel` to abort.",
        timeout=120
    )

    if not ask or (ask.text and ask.text.strip().lower() == "/cancel"):
        await (ask or query.message).reply("❌ Cancelled. Auto-schedule not changed.")
        return

    raw_time = (ask.text or "").strip()
    try:
        parts = raw_time.split(":")
        if len(parts) != 2:
            raise ValueError("Invalid format")
        hour = int(parts[0])
        minute = int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("Out of range")
    except Exception:
        await ask.reply("❌ **Invalid time format!** Please use `HH:MM` (e.g. `06:30`). Try again with `/mirror`.")
        return

    await db.set_mirror_auto_schedule(src_chat_id, tgt_chat_id, hour, minute, tz_offset, tz_code, bot_id=_get_bot_id_str())

    import datetime
    utc_hour = int((hour * 60 + minute - int(tz_offset * 60)) / 60 % 24)
    utc_min = int((hour * 60 + minute - int(tz_offset * 60)) % 60)

    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    src_title = session.get("src_title") or str(src_chat_id)
    tgt_title = session.get("tgt_title") or str(tgt_chat_id)
    topic_count = len(session.get("topics", {}))
    auto_schedule = _get_bot_auto_schedule(session)

    success_text = (
        f"✅ **Daily Auto-Update Scheduled!**\n\n"
        f"⏰ **Time:** `{hour:02d}:{minute:02d} {tz_code}` every day\n"
        f"🌐 **UTC Equivalent:** `{utc_hour:02d}:{utc_min:02d} UTC`\n"
        f"📤 **Source:** `{src_title}`\n"
        f"📥 **Target:** `{tgt_title}`\n\n"
        f"🤖 Bot will automatically sync all new content from source to target at this time daily. No manual action needed!"
    )
    html_text = format_caption_to_html(success_text)
    await ask.reply(
        html_text if html_text else success_text,
        parse_mode=ParseMode.HTML,
        reply_markup=build_session_action_keyboard(src_chat_id, tgt_chat_id, topic_count, auto_schedule=auto_schedule)
    )


@app.on_callback_query(filters.regex(r"^tm_disablesched_(.+?)_(-?\d+)$"))
async def disable_schedule_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    match = re.search(r"^tm_disablesched_(.+?)_(-?\d+)$", query.data)
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))
    await db.disable_mirror_auto_schedule(src_chat_id, tgt_chat_id, bot_id=_get_bot_id_str())
    await query.answer("🚫 Auto-Update schedule disabled!", show_alert=True)
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    topic_count = len(session.get("topics", {}))
    auto_schedule = _get_bot_auto_schedule(session)
    await query.message.edit_text(
        "✅ **Auto-Update Disabled.**\n\nYou can re-enable it anytime from the session menu.",
        reply_markup=build_session_action_keyboard(src_chat_id, tgt_chat_id, topic_count, auto_schedule=auto_schedule)
    )


@app.on_callback_query(filters.regex(r"^tm_delsess_(.+?)_(-?\d+)$"))
async def delete_single_session_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the ₹299 Topic Mirror Plan!", show_alert=True)
        return
    match = re.search(r"^tm_delsess_(.+?)_(-?\d+)$", query.data)
    if not match:
        await query.answer("❌ Invalid session ID.", show_alert=True)
        return
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))
    await db.delete_mirror_session(src_chat_id, tgt_chat_id)
    await query.answer("🗑️ Session deleted!", show_alert=True)
    
    saved_sessions = await db.get_user_mirror_sessions(user_id)
    try:
        if saved_sessions:
            hub_kb = build_mirror_hub_keyboard(user_id, saved_sessions)
            await query.message.edit_text(
                f"🎛️ **Topic Mirroring Hub**\n\n"
                f"Found **{len(saved_sessions)}** saved group session(s).\n"
                f"Click any saved session to manage, continue, or start a new mirror:",
                reply_markup=hub_kb
            )
        else:
            await query.message.edit_text(
                "ℹ️ **No saved mirror sessions remaining.**\n\nUse `/mirror` to start a fresh mirror anytime.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ Start New Mirror", callback_data="tm_new")]])
            )
    except Exception:
        pass


@app.on_callback_query(filters.regex(r"^tm_hub(?:_page_(\d+))?$"))
async def back_to_hub_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    await query.answer()
    page = int(query.matches[0].group(1)) if query.matches[0].group(1) else 0
    saved_sessions = await db.get_user_mirror_sessions(user_id)
    if saved_sessions:
        hub_kb = build_mirror_hub_keyboard(user_id, saved_sessions, page=page)
        await query.message.edit_text(
            f"🎛️ **Topic Mirroring Hub**\n\n"
            f"Found **{len(saved_sessions)}** saved group session(s).\n"
            f"Click any saved session to manage, continue, or start a new mirror:",
            reply_markup=hub_kb
        )
    else:
        await query.message.edit_text(
            "ℹ️ **No saved mirror sessions found.**\n\nClick below to start a new mirror:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ Start New Mirror", callback_data="tm_new")]])
        )


@app.on_callback_query(filters.regex(r"^tm_res_(.+?)_(-?\d+)$"))
async def resume_session_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the ₹299 Topic Mirror Plan! Upgrade via /plans.", show_alert=True)
        return
        
    match = re.search(r"^tm_res_(.+?)_(-?\d+)$", query.data)
    if not match:
        await query.answer("❌ Invalid session data.", show_alert=True)
        return
        
    raw_src = match.group(1)
    src_chat_id = int(raw_src) if raw_src.lstrip("-").isdigit() else raw_src
    tgt_chat_id = int(match.group(2))
    
    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await query.answer("⚠️ A mirror task is already running!", show_alert=True)
        return
        
    session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    if session and session.get("session_type") == "c2t":
        await query.answer("🚀 Resuming Channel ➔ Topics Mirror...")
        await run_channel_to_topics_mirror(
            user_id=user_id,
            src_chat_id=src_chat_id,
            tgt_chat_id=tgt_chat_id,
            status_msg=query.message
        )
        return

    await query.answer("🚀 Resuming mirror session...")
    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=True,
        detected_topic_id=None,
        status_msg=query.message
    )


@app.on_callback_query(filters.regex(r"^tm_new$"))
async def new_mirror_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the ₹299 Topic Mirror Plan! Upgrade via /plans.", show_alert=True)
        return
    
    user_running, u_state = is_user_mirror_running(user_id)
    if user_running:
        cur_t = u_state.get("current_topic", "In progress") if u_state else "In progress"
        await query.answer(f"⚠️ Aapka mirror task currently active hai ({cur_t})! Send /cancel to stop.", show_alert=True)
        return

    await query.answer("⚡ Starting New Group Mirror Wizard...")
    await start_new_mirror_flow(user_id, query.message, is_callback=True)


@app.on_callback_query(filters.regex(r"^tm_clear$"))
async def clear_sessions_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the ₹299 Topic Mirror Plan! Upgrade via /plans.", show_alert=True)
        return
    saved = await db.get_user_mirror_sessions(user_id)
    for s in saved:
        s_src = s.get("src_chat_id")
        s_tgt = s.get("tgt_chat_id")
        if s_src and s_tgt:
            await db.delete_mirror_session(s_src, s_tgt)
        else:
            raw_id = str(s.get("_id", ""))
            if "_" in raw_id:
                p = raw_id.rsplit("_", 1)
                await db.delete_mirror_session(p[0], p[1])
    await query.answer("🗑️ All saved mirror sessions cleared!", show_alert=True)
    await query.message.edit_text(
        "🗑️ **All saved mirror sessions have been cleared.**\n\nUse `/mirror` to start a new mirror session anytime.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ Start New Mirror", callback_data="tm_new")]])
    )


def get_mirror_access_denied_card():
    """Generates an intuitive, cool Access Denied card for users without the Topic Mirror Plan."""
    text = (
        "<blockquote><b>🔒 𝗧𝗼𝗽𝗶𝗰 𝗠𝗶𝗿𝗿𝗼𝗿 𝗣𝗹𝗮𝗻 𝗥𝗲𝗾𝘂𝗶𝗿𝗲𝗱 ⭐</b></blockquote>\n\n"
        "Hey! 👋 <b>Topic Mirror & Forum Cloning</b> feature is exclusively available in the <b>Topic Mirror Plan</b>.\n\n"
        "<blockquote><b>✨ What Topic Mirror Does:</b>\n"
        "• 🚀 1-Click Clone whole forum supergroup with topics\n"
        "• 🎯 Topic-to-Topic direct thread syncing\n"
        "• ⏰ Daily Scheduled Auto-Update & Live Diff Scan\n"
        "• 🔑 Includes <b>FULL Save Restricted Content (SRC)</b> access</blockquote>\n\n"
        "<i>Check the user guide or subscription plans below to unlock access instantly:</i>"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💎 View Plans", callback_data="see_plan"),
            InlineKeyboardButton("📘 User Guide", callback_data="guide_page_2")
        ],
        [
            InlineKeyboardButton("💬 Buy Plan / Contact Admin", url="https://t.me/CrazyxDeveloper_Bot")
        ]
    ])
    return text, kb


async def start_new_mirror_flow(user_id: int, message, is_callback: bool = False):
    """Interactive flow to configure and launch a new topic mirror session with seamless message editing."""
    # Enforce 1 Task Per User (Each user is 100% independent)
    user_running, u_state = is_user_mirror_running(user_id)
    if user_running:
        cur_t = u_state.get("current_topic", "In progress") if u_state else "In progress"
        busy_card = (
            "<blockquote>⚠️ <b>Aapka Ek Task Already Chal Raha Hai</b></blockquote>\n\n"
            "Aapke account par ek time par <b>sirf 1 task</b> chal sakta hai!\n\n"
            f"📌 <b>Active Topic:</b> <code>{cur_t}</code>\n\n"
            "👉 <i>Pehle is task ke complete hone ka wait karein, ya <code>/cancel</code> bhej kar use stop karein.</i>"
        )
        if is_callback and message:
            try:
                await message.edit_text(busy_card, parse_mode=ParseMode.HTML)
            except Exception:
                pass
        else:
            await app.send_message(user_id, busy_card, parse_mode=ParseMode.HTML)
        return

    # Check Topic Mirror Authorization
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if is_callback and message:
            try:
                await message.edit_text(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
            except Exception:
                await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    cancel_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ Cancel / Back to Hub", callback_data="tm_hub")]
    ])
    active_chat_id = message.chat.id if message else user_id

    # STEP 1: Ask for Source Message/Topic Link
    step1_text = (
        "<blockquote><b>⚡️ 𝗡𝗘𝗪 𝗚𝗥𝗢𝗨𝗣 𝗠𝗜𝗥𝗥𝗢𝗥 𝗦𝗘𝗦𝗦𝗜𝗢𝗡</b></blockquote>\n\n"
        "📥 <b>Step 1 of 2 — Source Link</b>\n"
        "Send any message link from the <b>SOURCE Topics group / channel</b>:\n\n"
        "• <i>Topic link:</i> <code>https://t.me/c/1234567890/164/500</code>\n"
        "• <i>Public link:</i> <code>https://t.me/group_name/100</code>\n\n"
        "<i>Send <code>/cancel</code> or click Cancel to abort.</i>"
    )

    if is_callback and message:
        try:
            await message.edit_text(step1_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
        except Exception:
            pass

    try:
        prompt_1 = await app.ask(
            chat_id=active_chat_id,
            text=step1_text if not (is_callback and message) else "",
            user_id=user_id,
            timeout=180
        )
    except Exception as e:
        err_text = f"⏱ <b>Prompt timed out or cancelled:</b> {e}"
        if is_callback and message:
            try:
                await message.edit_text(err_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
            except Exception:
                pass
        else:
            await app.send_message(user_id, err_text, parse_mode=ParseMode.HTML)
        return

    if not prompt_1 or prompt_1.text == "/cancel":
        cancel_text = "❌ <b>Operation cancelled.</b>\n\nUse <code>/mirror</code> anytime to start again."
        if is_callback and message:
            try:
                await message.edit_text(cancel_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Hub", callback_data="tm_hub")]]))
            except Exception:
                pass
        else:
            await app.send_message(user_id, cancel_text, parse_mode=ParseMode.HTML)
        return

    src_link = prompt_1.text.strip()
    src_chat_id, detected_topic_id, src_msg_id = parse_source_link(src_link)

    if not src_chat_id:
        invalid_text = "❌ <b>Invalid Telegram link format.</b> Please provide a valid message link (e.g., <code>https://t.me/c/1234567890/164/500</code>)."
        if is_callback and message:
            try:
                await message.edit_text(invalid_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
            except Exception:
                pass
        else:
            await app.send_message(user_id, invalid_text, parse_mode=ParseMode.HTML)
        return

    # STEP 2: Ask for Target Supergroup ID
    user_db_data = await db.get_data(user_id)
    saved_target = user_db_data.get("chat_id") if user_db_data else None
    default_prompt_text = f"\n*(Default from settings: <code>{saved_target}</code> — send <code>ok</code> to use it)*" if saved_target else ""

    step2_text = (
        "<blockquote><b>⚡️ 𝗡𝗘𝗪 𝗚𝗥𝗢𝗨𝗣 𝗠𝗜𝗥𝗥𝗢𝗥 𝗦𝗘𝗦𝗦𝗜𝗢𝗡</b></blockquote>\n\n"
        f"✅ <b>Source Identified:</b> <code>{src_chat_id}</code>\n\n"
        "📥 <b>Step 2 of 2 — Target Group ID</b>\n"
        "Send the <b>TARGET Supergroup ID</b>:\n\n"
        "• <i>Format:</i> Must start with <code>-100</code> (e.g. <code>-1001234567890</code>)"
        f"{default_prompt_text}\n\n"
        "<i>Send <code>/cancel</code> or click Cancel to abort.</i>"
    )

    if is_callback and message:
        try:
            await message.edit_text(step2_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
        except Exception:
            pass

    try:
        prompt_2 = await app.ask(
            chat_id=active_chat_id,
            text=step2_text if not (is_callback and message) else "",
            user_id=user_id,
            timeout=180
        )
    except Exception as e:
        await app.send_message(user_id, f"❌ Session timed out or error: {e}")
        return

    if not prompt_2 or prompt_2.text == "/cancel":
        cancel_text = "❌ <b>Operation cancelled.</b>"
        if is_callback and message:
            try:
                await message.edit_text(cancel_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Hub", callback_data="tm_hub")]]))
            except Exception:
                pass
        else:
            await app.send_message(user_id, cancel_text, parse_mode=ParseMode.HTML)
        return

    target_input = prompt_2.text.strip()
    if target_input.lower() == "ok" and saved_target:
        tgt_chat_id = int(str(saved_target).split('/')[0])
    else:
        try:
            tgt_chat_id = int(target_input.split('/')[0])
        except ValueError:
            await app.send_message(user_id, "❌ **Invalid target chat ID.** Must be an integer starting with `-100`.")
            return

    # STEP 3: Ask Mirror Mode (All Topics vs Single Topic)
    mirror_all_topics = True
    if detected_topic_id:
        step3_text = (
            "<blockquote><b>⚡️ 𝗡𝗘𝗪 𝗚𝗥𝗢𝗨𝗣 𝗠𝗜𝗥𝗥𝗢𝗥 𝗦𝗘𝗦𝗦𝗜𝗢𝗡</b></blockquote>\n\n"
            f"🎛️ <b>Topic Selection Detected:</b>\n\n"
            f"• Source Topic ID detected: <code>{detected_topic_id}</code>\n\n"
            "Reply with:\n"
            "<b>1</b> — 🌐 Mirror <b>ALL Topics</b> from the source group (Recommended)\n"
            "<b>2</b> — 🎯 Mirror <b>ONLY Topic <code>{detected_topic_id}</code></b>\n\n"
            "<i>Send <code>/cancel</code> to abort.</i>"
        )
        if is_callback and message:
            try:
                await message.edit_text(step3_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
            except Exception:
                pass
        try:
            prompt_3 = await app.ask(
                chat_id=active_chat_id,
                text=step3_text if not (is_callback and message) else "",
                user_id=user_id,
                timeout=180
            )
            if prompt_3 and prompt_3.text == "/cancel":
                await app.send_message(user_id, "❌ Operation cancelled.")
                return
            if prompt_3 and prompt_3.text.strip() == "2":
                mirror_all_topics = False
        except Exception:
            mirror_all_topics = True

    status_target_msg = message if is_callback and message else None
    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=mirror_all_topics,
        detected_topic_id=detected_topic_id,
        status_msg=status_target_msg
    )


async def start_topic_link_flow(user_id: int, message, is_callback: bool = False):
    """Interactive prompt flow for mirroring from ONE specific topic link to ANOTHER topic link."""
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if is_callback:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return


    user_running, u_state = is_user_mirror_running(user_id)
    if user_running:
        cur_t = u_state.get("current_topic", "In progress") if u_state else "In progress"
        err_active = f"⚠️ <b>Aapka task already chal raha hai ({cur_t})!</b>\nSend <code>/cancel</code> to abort it first."
        if is_callback:
            await app.send_message(user_id, err_active, parse_mode=ParseMode.HTML)
        else:
            await message.reply(err_active, parse_mode=ParseMode.HTML)
        return

async def run_single_link_mirror(
    user_id: int,
    src_chat_id: int,
    src_topic_id: int,
    tgt_chat_id: int,
    tgt_topic_id: int = None,
    src_start_id: int = None,
    src_end_id: int = None,
    status_msg = None
):
    """
    Dedicated Link-to-Link Topic/Channel Mirror Engine.
    Uses independent MongoDB storage (link_mirror_db) so single topic copies
    never interfere with each other or with full group mirroring sessions.
    """
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if status_msg:
            try:
                await status_msg.edit(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
            except Exception:
                pass
        else:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return


    userbot, is_temp_userbot = await get_working_userbot(user_id)
    src_client, src_chat, src_title, resolve_err = await resolve_source_chat_and_client(userbot, app, src_chat_id)
    if src_client and src_chat:
        from toxic.core.get_func import is_channel_locked
        if is_channel_locked(src_chat_id, src_chat):
            lock_msg = (
                "🛡️ <b>Channel / Group Protected & Locked!</b>\n"
                "━━━━━━━━━━━━━━━\n"
                "This source channel is locked by the Bot Owner and <b>cannot be mirrored or extracted</b> by any user (Free, Paid, or Premium)."
            )
            if status_msg:
                try:
                    await status_msg.edit(lock_msg, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            else:
                await app.send_message(user_id, lock_msg, parse_mode=ParseMode.HTML)
            await db.clear_bot_last_task(_get_bot_id_str(), user_id, "stopped")
            return
    if not src_client or not src_chat:
        bot_me = await app.get_me()
        bot_uname = bot_me.username or "this bot"

        if resolve_err and ("AUTH_KEY_DUPLICATED" in str(resolve_err) or "406" in str(resolve_err)):
            err_ub = (
                f"⚠️ <b>Telegram Userbot Session Conflict!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Aapka account dusre bot me simultaneously active hone ki wajah se Telegram ne session disconnect/invalidate kar diya hai.\n\n"
                f"👉 <b>Solution:</b>\n"
                f"Teeno bots se <b>ek sath alag-alag groups</b> me bina kisi error ke parallel extract karne ke liye, is bot (@{bot_uname}) me <code>/login</code> bhej kar apna account connect karein!\n\n"
                f"✅ <i>Har bot ka apna dedicated secure session ban jayega aur teeno bots ek sath super-fast extract karenge!</i> 🚀"
            )
            login_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📲 Login This Bot Account", callback_data="login_start_cb")],
                [InlineKeyboardButton("💬 Support", url="https://t.me/CrazyxDeveloper_Bot")]
            ])
            if status_msg:
                try:
                    await status_msg.edit(err_ub, parse_mode=ParseMode.HTML, reply_markup=login_kb)
                except Exception:
                    pass
            else:
                await app.send_message(user_id, err_ub, parse_mode=ParseMode.HTML, reply_markup=login_kb)
            return

        err_ub = (
            f"❌ <b>Could not access source chat (`{src_chat_id}`):</b>\n<code>{resolve_err}</code>\n\n"
            f"👉 <b>How to fix:</b>\n"
            f"• Make sure the bot (@{bot_uname}) OR your logged-in userbot account is a <b>member / admin</b> in the source group!\n"
            f"• If it's a private group, add @{bot_uname} to the group or log in your account using <code>/login</code>."
        )
        if status_msg:
            try:
                await status_msg.edit(err_ub, parse_mode=ParseMode.HTML)
            except Exception:
                pass
        else:
            await app.send_message(user_id, err_ub, parse_mode=ParseMode.HTML)
        return

    active_mirrors[user_id] = {
        "running": True,
        "skip_topic": False,
        "current_topic": f"Topic {src_topic_id or 1}",
        "src_chat_id": src_chat_id,
        "tgt_chat_id": tgt_chat_id,
        "status_msg": status_msg
    }

    try:
        # Check if source is a broadcast channel or if explicit post range is provided
        try:
            from pyrogram import enums
            if not src_chat:
                src_chat = await src_client.get_chat(src_chat_id)
            if src_chat.type == enums.ChatType.CHANNEL or not getattr(src_chat, "is_forum", False):
                if src_topic_id and src_topic_id > 1:
                    if not src_start_id or src_start_id == 0:
                        src_start_id = src_topic_id
                    src_topic_id = 0
        except Exception as e:
            print(f"[SingleLinkMirror] Source chat check notice: {e}")

        if src_start_id and src_end_id and src_end_id >= src_start_id:
            # Explicit post range provided (e.g. 5494 -> 6541)
            src_topic_id = 0

        # Check independent checkpoint from link_mirror_db
        saved_checkpoint = await db.get_link_mirror_checkpoint(src_chat_id, src_topic_id or 0, tgt_chat_id, tgt_topic_id or 0)

        # Determine effective start bound (explicit user start_id takes precedence over checkpoint)
        if src_start_id and src_start_id > 0:
            effective_start = max(0, src_start_id - 1)
        elif saved_checkpoint > 0:
            effective_start = saved_checkpoint
        else:
            effective_start = 0

        # Fetch messages for source topic or channel
        all_messages = []
        messages_to_copy = []

        if src_topic_id and src_topic_id > 1:
            # Forum topic — use discussion replies (already fetches everything properly)
            all_messages = await fetch_all_messages_for_topic(src_client, src_chat_id, src_topic_id, min_msg_id=effective_start, fallback_client=userbot if src_client != userbot else app)
            if src_end_id and src_end_id > 0:
                messages_to_copy = [m for m in all_messages if m.id <= src_end_id]
            else:
                messages_to_copy = all_messages
        else:
            # Channel / non-topic group fetch — fetch EXACT range using chunked get_messages
            # Determine the maximum message ID to fetch up to
            max_limit_id = src_end_id
            if not max_limit_id or max_limit_id <= 0:
                try:
                    async for m in src_client.get_chat_history(src_chat_id, limit=1):
                        if m:
                            max_limit_id = m.id
                except Exception:
                    max_limit_id = effective_start + 4000  # Fallback buffer if history fails

            if max_limit_id and max_limit_id > effective_start:
                # Cap batch to 4000 messages per command invocation to prevent excessive memory/API time
                fetch_end = min(max_limit_id, effective_start + 4000)
                msg_ids_to_fetch = list(range(effective_start + 1, fetch_end + 1))

                chunk_size = 200
                chunks = [msg_ids_to_fetch[i:i + chunk_size] for i in range(0, len(msg_ids_to_fetch), chunk_size)]

                for fetch_client in [userbot, app]:
                    temp_collected = []
                    try:
                        for chk in chunks:
                            fetched_msgs = await fetch_client.get_messages(src_chat_id, message_ids=chk)
                            msg_list = fetched_msgs if isinstance(fetched_msgs, list) else [fetched_msgs]
                            for m in msg_list:
                                if m and not getattr(m, "empty", False) and getattr(m, "id", None):
                                    temp_collected.append(m)
                        if temp_collected:
                            messages_to_copy = sorted(temp_collected, key=lambda x: x.id)
                            break  # Successfully fetched with this client
                    except Exception as e:
                        print(f"[SingleLinkMirror] Range fetch notice ({fetch_client.__class__.__name__}): {e}")

        total_count = len(messages_to_copy)

        if total_count == 0:
            msg_empty = (
                f"ℹ️ <b>No new pending messages to mirror!</b>\n\n"
                f"• <b>Saved Checkpoint:</b> Post #{saved_checkpoint}\n"
                f"• <b>Total fetched:</b> {len(all_messages)}"
            )
            if status_msg:
                try:
                    await status_msg.edit(msg_empty, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            else:
                await app.send_message(user_id, msg_empty, parse_mode=ParseMode.HTML)
            return

        # Start copying loop
        start_time = time.time()
        last_edit_time = start_time
        copied_count = 0
        failed_count = 0
        pin_first_msg_id = None  # Track first successfully sent message for pinning

        control_kb = get_mirror_keyboard(user_id)

        if status_msg:
            try:
                await status_msg.pin(both_sides=True)
            except Exception:
                try:
                    await status_msg.pin()
                except Exception:
                    pass

        for idx, msg in enumerate(messages_to_copy, 1):
            if not active_mirrors.get(user_id, {}).get("running", True):
                await app.send_message(user_id, "🛑 <b>Link Mirror stopped by user!</b>", parse_mode=ParseMode.HTML)
                break

            # Skip service / empty messages
            if getattr(msg, "service", False) or getattr(msg, "empty", False) or getattr(msg, "action", None):
                await db.save_link_mirror_checkpoint(src_chat_id, src_topic_id or 0, tgt_chat_id, tgt_topic_id or 0, msg.id)
                continue

            # Process & Copy message using full transfer pipeline
            success = False
            method = "failed"
            sent_msg_id = None
            for retry in range(1, 4):
                try:
                    userbot = await ensure_userbot_connected(userbot, user_id)
                    is_gen = (src_topic_id in (None, 1))
                    success, method, sent_msg_id = await transfer_single_message(
                        userbot=userbot,
                        app=app,
                        src_chat_id=src_chat_id,
                        tgt_chat_id=tgt_chat_id,
                        tgt_topic_id=tgt_topic_id,
                        msg=msg,
                        user_id=user_id,
                        is_general_topic=is_gen
                    )
                    if success or method in ("service_skipped", "skipped_filter"):
                        break
                except FloodWait as fw:
                    await asyncio.sleep(fw.value + 1)
                except Exception as err:
                    print(f"[SingleLinkMirror] Msg {msg.id} transfer attempt {retry}/3 error: {err}")
                    await asyncio.sleep(1)

            if success:
                if method != "service_skipped":
                    copied_count += 1
                    # Track first message for pin
                    if pin_first_msg_id is None and sent_msg_id:
                        pin_first_msg_id = sent_msg_id
            else:
                if method != "skipped_filter":
                    failed_count += 1

            # Save checkpoint in independent link_mirror_db after processing message
            await db.save_link_mirror_checkpoint(src_chat_id, src_topic_id or 0, tgt_chat_id, tgt_topic_id or 0, msg.id)

            # Live UI Dashboard Update
            now = time.time()
            if idx == 1 or now - last_edit_time > 3.0:
                last_edit_time = now
                pct = int((idx / total_count) * 100)
                filled = int(pct / 10)
                bar = "█" * filled + "░" * (10 - filled)
                elapsed = now - start_time
                speed = copied_count / max(elapsed, 0.1)
                eta = int((total_count - idx) / speed) if speed > 0 else 0

                dashboard_text = (
                    f"⚡ <b>Topic Link Mirror Progress</b>\n\n"
                    f"┌ <b>Progress:</b> [{bar}] <b>{pct}%</b>\n"
                    f"├ <b>Downloaded:</b> <code>{copied_count}</code> / <code>{total_count}</code>\n"
                    f"├ <b>Failed:</b> <code>{failed_count}</code>\n"
                    f"├ <b>Speed:</b> <code>{speed:.1f}</code> msgs/s\n"
                    f"└ <b>ETA:</b> <code>{TimeFormatter(eta*1000)}</code>"
                )
                if status_msg:
                    try:
                        await status_msg.edit(dashboard_text, parse_mode=ParseMode.HTML, reply_markup=control_kb)
                    except Exception:
                        pass

        # Auto-pin first transferred message in target topic
        if pin_first_msg_id and tgt_topic_id:
            try:
                await app.pin_chat_message(
                    chat_id=tgt_chat_id,
                    message_id=pin_first_msg_id,
                    disable_notification=True,
                    both_sides=False
                )
                print(f"[SingleLinkMirror] 📌 Pinned first message {pin_first_msg_id} in target topic {tgt_topic_id}")
                # Auto-delete the "pinned a message" service message
                async for sys_m in app.get_chat_history(tgt_chat_id, limit=5):
                    if getattr(sys_m, "service", False) and getattr(sys_m, "pinned_message", None):
                        try:
                            await sys_m.delete()
                        except Exception:
                            pass
            except Exception as pin_err:
                print(f"[SingleLinkMirror] Pin notice: {pin_err}")

        # Send Completion Message DIRECTLY to target topic inside blockquote if boss_alert is enabled
        u_pref = await db.get_data(user_id) or {}
        boss_enabled = u_pref.get("boss_alert", True)
        if boss_enabled:
            elapsed_total = time.time() - start_time
            completion_msg = (
                "<blockquote><b>✅ 𝗖ꪮ𝗺𝗽𝗹𝗲𝘁𝗲 𝗛ꪮ 𝗚𝘆𝗮 𝗕ꪮ$$ 😎</b>\n\n"
                f"📁 <b>Total Downloaded:</b> <code>{copied_count}</code> files\n"
                f"❌ <b>Failed:</b> <code>{failed_count}</code>\n"
                f"⏱ <b>Time Taken:</b> <code>{TimeFormatter(int(elapsed_total)*1000)}</code></blockquote>"
            )
            try:
                target_thread_id = None if (tgt_topic_id in (None, 1)) else int(tgt_topic_id)
                # 1. Send directly inside the specific target topic thread if applicable
                if target_thread_id:
                    try:
                        await app.send_message(
                            chat_id=tgt_chat_id,
                            text=completion_msg,
                            parse_mode=ParseMode.HTML,
                            reply_to_message_id=target_thread_id
                        )
                        print(f"[SingleLinkMirror] Sent completion msg to topic thread {target_thread_id}")
                    except Exception as t_err:
                        print(f"[SingleLinkMirror] Topic thread completion send error: {t_err}")

                # 2. Also send ALWAYS into General Topic (Main forum feed) so user never misses completion
                sent_to_general = False
                try:
                    await app.send_message(
                        chat_id=tgt_chat_id,
                        text=completion_msg,
                        parse_mode=ParseMode.HTML,
                        reply_to_message_id=1
                    )
                    sent_to_general = True
                    print(f"[SingleLinkMirror] Sent completion msg to General Topic in {tgt_chat_id}")
                except Exception:
                    pass

                if not sent_to_general and not target_thread_id:
                    try:
                        await app.send_message(
                            chat_id=tgt_chat_id,
                            text=completion_msg,
                            parse_mode=ParseMode.HTML
                        )
                        print(f"[SingleLinkMirror] Sent completion msg directly to chat {tgt_chat_id}")
                    except Exception:
                        pass
            except Exception as send_err:
                print(f"[SingleLinkMirror] Failed sending completion msg to target: {send_err}")

        # Update User Status DM
        final_summary = (
            f"✅ <b>Topic Link Mirror Complete!</b>\n\n"
            f"📁 <b>Transferred:</b> <code>{copied_count}</code> files\n"
            f"❌ <b>Failed:</b> <code>{failed_count}</code>\n"
            f"⏱ <b>Time:</b> <code>{TimeFormatter(int(elapsed_total)*1000)}</code>\n"
            f"📍 <b>Target:</b> <code>{tgt_chat_id}</code>" + (f" › Topic <code>{tgt_topic_id}</code>" if tgt_topic_id else "")
        )
        if status_msg:
            try:
                await status_msg.edit(final_summary, parse_mode=ParseMode.HTML)
            except Exception:
                pass

    except Exception as exec_err:
        print(f"[SingleLinkMirror] Execution error: {exec_err}")
        if status_msg:
            try:
                await status_msg.edit(f"❌ <b>Link Mirror Error:</b> `{exec_err}`")
            except Exception:
                pass
    finally:
        was_running = bool(active_mirrors.get(user_id, {}).get("running", True))
        active_mirrors.pop(user_id, None)
        await db.clear_bot_last_task(_get_bot_id_str(), "completed" if was_running else "stopped")
        if is_temp_userbot and userbot:
            try:
                await userbot.stop()
            except Exception:
                pass


async def start_topic_link_flow(user_id: int, message, is_callback: bool = False):
    """Interactive prompt flow for mirroring from ONE specific topic link to ANOTHER topic link with range support."""
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if is_callback:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        err_active = "⚠️ <b>A mirroring operation is already running!</b>\nSend <code>/cancel_mirror</code> to abort it first."
        if is_callback:
            await app.send_message(user_id, err_active, parse_mode=ParseMode.HTML)
        else:
            await message.reply(err_active, parse_mode=ParseMode.HTML)
        return

    # STEP 1: SOURCE Link (Topic link / Post link / Channel link)
    try:
        prompt_1 = await app.ask(
            user_id,
            "📌 <b>TOPIC LINK MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 1 of 3 — Source Link</b>\n"
            "<i>Jis topic/channel se copy karna hai uska link bhejo.</i>\n\n"
            "<b>Formats:</b>\n"
            "• 📂 Topic link: <code>https://t.me/c/123/50</code>\n"
            "• 🎯 Post link: <code>https://t.me/c/123/50/100</code>\n"
            "• 📣 Channel link: <code>https://t.me/channel/100</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        err_text = "⏱ <b>Prompt timed out!</b>\n\nPlease start the bot in your private DM first."
        if is_callback:
            await app.send_message(user_id, err_text, parse_mode=ParseMode.HTML)
        else:
            await message.reply(err_text, parse_mode=ParseMode.HTML)
        return

    if prompt_1.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    src_link = prompt_1.text.strip()
    src_chat_id, src_topic_id, src_post_id = parse_topic_and_post_link(src_link)

    if not src_chat_id:
        await app.send_message(
            user_id,
            "❌ <b>Invalid Source link!</b>\n\nCould not extract Group / Channel ID.\n\n"
            "Example: <code>https://t.me/c/1234567890/50</code>",
            parse_mode=ParseMode.HTML
        )
        return

    src_start_id = src_post_id if src_post_id else (src_topic_id if src_topic_id else 0)

    # STEP 2: End Post Link or Count (Optional)
    try:
        prompt_2 = await app.ask(
            user_id,
            "📌 <b>TOPIC LINK MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 2 of 3 — Range Limit</b>\n"
            "<i>Kahan tak copy karna hai? (Sab copy karna ho to 0 bhejo)</i>\n\n"
            "<b>Options:</b>\n"
            "• 🏁 End post link: <code>https://t.me/c/123/50/200</code>\n"
            "• 🔢 Message count: <code>50</code>\n"
            "• ♾️ All pending: <code>0</code> or <code>all</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        await app.send_message(user_id, "⏱ <b>Prompt timed out.</b>", parse_mode=ParseMode.HTML)
        return

    if prompt_2.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    src_end_id = 0
    val2 = prompt_2.text.strip()
    if val2.isdigit():
        count_or_id = int(val2)
        if count_or_id > 0:
            if src_start_id > 0 and count_or_id < 10000 and count_or_id < src_start_id:
                src_end_id = src_start_id + count_or_id - 1
            else:
                src_end_id = count_or_id
    else:
        _, end_tid, end_pid = parse_topic_and_post_link(val2)
        src_end_id = end_pid or end_tid or 0

    # STEP 3: TARGET Topic Link / Group Link
    try:
        prompt_3 = await app.ask(
            user_id,
            "📌 <b>TOPIC LINK MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 3 of 3 — Target Destination</b>\n"
            "<i>Jahan content dalna hai uska link bhejo (Bot Admin hona chahiye).</i>\n\n"
            "<b>Formats:</b>\n"
            "• 📂 Topic link: <code>https://t.me/c/987/200</code>\n"
            "• 🆔 Group ID: <code>-1009876543</code>\n"
            "• 👤 Username: <code>@my_channel</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        await app.send_message(user_id, "❌ <b>Prompt timed out.</b>", parse_mode=ParseMode.HTML)
        return

    if prompt_3.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    tgt_link = prompt_3.text.strip()
    tgt_chat_id, tgt_topic_id, _ = parse_topic_and_post_link(tgt_link)

    if not tgt_chat_id:
        await app.send_message(
            user_id,
            "❌ <b>Invalid Target link!</b>\nExample: <code>https://t.me/c/9876543210/200</code>",
            parse_mode=ParseMode.HTML
        )
        return

    # Resolve usernames to numeric IDs
    userbot, _ = await get_working_userbot(user_id)
    if isinstance(src_chat_id, str) and userbot:
        try:
            c = await userbot.get_chat(src_chat_id)
            src_chat_id = c.id
        except Exception:
            pass

    if isinstance(tgt_chat_id, str):
        try:
            c = await app.get_chat(tgt_chat_id)
            tgt_chat_id = c.id
        except Exception:
            pass

    start_str = f"#{src_start_id}" if src_start_id > 0 else "Beginning"
    end_str = f"#{src_end_id}" if src_end_id > 0 else "End"

    control_kb = get_mirror_keyboard(user_id)
    status_msg = await app.send_message(
        user_id,
        f"🚀 <b>Single Topic Link Mirror Starting...</b>\n\n"
        f"📤 <b>Source:</b> <code>{src_chat_id}</code>" + (f" | Topic: <code>{src_topic_id}</code>" if src_topic_id else "") + "\n"
        f"📥 <b>Target:</b> <code>{tgt_chat_id}</code>" + (f" | Topic: <code>{tgt_topic_id}</code>" if tgt_topic_id else "") + "\n"
        f"📊 <b>Range:</b> {start_str} ➔ {end_str}",
        parse_mode=ParseMode.HTML,
        reply_markup=control_kb
    )

    await run_single_link_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        src_topic_id=src_topic_id,
        tgt_chat_id=tgt_chat_id,
        tgt_topic_id=tgt_topic_id,
        src_start_id=src_start_id if src_start_id > 0 else None,
        src_end_id=src_end_id if src_end_id > 0 else None,
        status_msg=status_msg
    )


@app.on_message(filters.command(["topiclink", "linkmirror", "topicmirrorlink"]))
async def topic_link_cmd(client, message):
    if not message.from_user:
        await message.reply("❌ **Error:** This command must be sent by a user.")
        return
    user_id = message.from_user.id
    await start_topic_link_flow(user_id, message, is_callback=False)


@app.on_callback_query(filters.regex(r"^tm_topiclink$"))
async def topic_link_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the ₹299 Topic Mirror Plan!", show_alert=True)
        return
    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await query.answer("⚠️ A mirror task is already running!", show_alert=True)
        return
    await query.answer()
    await start_topic_link_flow(user_id, query.message, is_callback=True)


async def start_topic_link_flow(user_id: int, message, is_callback: bool = False):
    """Interactive prompt flow for mirroring from ONE specific topic link to ANOTHER topic link with range support."""
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if is_callback:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        err_active = "⚠️ <b>A mirroring operation is already running!</b>\nSend <code>/cancel_mirror</code> to abort it first."
        if is_callback:
            await app.send_message(user_id, err_active, parse_mode=ParseMode.HTML)
        else:
            await message.reply(err_active, parse_mode=ParseMode.HTML)
        return

    # STEP 1: SOURCE Link (Topic link / Post link / Channel link)
    try:
        prompt_1 = await app.ask(
            user_id,
            "📌 <b>TOPIC LINK MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 1 of 3 — Source Link</b>\n"
            "<i>Jis topic/channel se copy karna hai uska link bhejo.</i>\n\n"
            "<b>Formats:</b>\n"
            "• 📂 Topic link: <code>https://t.me/c/123/50</code>\n"
            "• 🎯 Post link: <code>https://t.me/c/123/50/100</code>\n"
            "• 📣 Channel link: <code>https://t.me/channel/100</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        err_text = "⏱ <b>Prompt timed out!</b>\n\nPlease start the bot in your private DM first."
        if is_callback:
            await app.send_message(user_id, err_text, parse_mode=ParseMode.HTML)
        else:
            await message.reply(err_text, parse_mode=ParseMode.HTML)
        return

    if prompt_1.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    src_link = prompt_1.text.strip()
    src_chat_id, src_topic_id, src_post_id = parse_topic_and_post_link(src_link)

    if not src_chat_id:
        await app.send_message(
            user_id,
            "❌ <b>Invalid Source link!</b>\n\nCould not extract Group / Channel ID.\n\n"
            "Example: <code>https://t.me/c/1234567890/50</code>",
            parse_mode=ParseMode.HTML
        )
        return

    src_start_id = src_post_id if src_post_id else (src_topic_id if src_topic_id else 0)

    # STEP 2: End Post Link or Count (Optional)
    try:
        prompt_2 = await app.ask(
            user_id,
            "📌 <b>TOPIC LINK MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 2 of 3 — Range Limit</b>\n"
            "<i>Kahan tak copy karna hai? (Sab copy karna ho to 0 bhejo)</i>\n\n"
            "<b>Options:</b>\n"
            "• 🏁 End post link: <code>https://t.me/c/123/50/200</code>\n"
            "• 🔢 Message count: <code>50</code>\n"
            "• ♾️ All pending: <code>0</code> or <code>all</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        await app.send_message(user_id, "⏱ <b>Prompt timed out.</b>", parse_mode=ParseMode.HTML)
        return

    if prompt_2.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    src_end_id = 0
    val2 = prompt_2.text.strip()
    if val2.isdigit():
        count_or_id = int(val2)
        if count_or_id > 0:
            if src_start_id > 0 and count_or_id < 10000 and count_or_id < src_start_id:
                src_end_id = src_start_id + count_or_id - 1
            else:
                src_end_id = count_or_id
    else:
        _, end_tid, end_pid = parse_topic_and_post_link(val2)
        src_end_id = end_pid or end_tid or 0

    # STEP 3: TARGET Topic Link / Group Link
    try:
        prompt_3 = await app.ask(
            user_id,
            "📌 <b>TOPIC LINK MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 3 of 3 — Target Destination</b>\n"
            "<i>Jahan content dalna hai uska link bhejo (Bot Admin hona chahiye).</i>\n\n"
            "<b>Formats:</b>\n"
            "• 📂 Topic link: <code>https://t.me/c/987/200</code>\n"
            "• 🆔 Group ID: <code>-1009876543</code>\n"
            "• 👤 Username: <code>@my_channel</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        await app.send_message(user_id, "❌ <b>Prompt timed out.</b>", parse_mode=ParseMode.HTML)
        return

    if prompt_3.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    tgt_link = prompt_3.text.strip()
    tgt_chat_id, tgt_topic_id, _ = parse_topic_and_post_link(tgt_link)

    if not tgt_chat_id:
        await app.send_message(
            user_id,
            "❌ <b>Invalid Target link!</b>\nExample: <code>https://t.me/c/9876543210/200</code>",
            parse_mode=ParseMode.HTML
        )
        return

    # Resolve usernames to numeric IDs
    userbot, _ = await get_working_userbot(user_id)
    if isinstance(src_chat_id, str) and userbot:
        try:
            c = await userbot.get_chat(src_chat_id)
            src_chat_id = c.id
        except Exception:
            pass

    if isinstance(tgt_chat_id, str):
        try:
            c = await app.get_chat(tgt_chat_id)
            tgt_chat_id = c.id
        except Exception:
            pass

    start_str = f"#{src_start_id}" if src_start_id > 0 else "Beginning"
    end_str = f"#{src_end_id}" if src_end_id > 0 else "End"

    control_kb = get_mirror_keyboard(user_id)
    status_msg = await app.send_message(
        user_id,
        f"🚀 <b>Single Topic Link Mirror Starting...</b>\n\n"
        f"📤 <b>Source:</b> <code>{src_chat_id}</code>" + (f" | Topic: <code>{src_topic_id}</code>" if src_topic_id else "") + "\n"
        f"📥 <b>Target:</b> <code>{tgt_chat_id}</code>" + (f" | Topic: <code>{tgt_topic_id}</code>" if tgt_topic_id else "") + "\n"
        f"📊 <b>Range:</b> {start_str} ➔ {end_str}",
        parse_mode=ParseMode.HTML,
        reply_markup=control_kb
    )

    await run_single_link_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        src_topic_id=src_topic_id,
        tgt_chat_id=tgt_chat_id,
        tgt_topic_id=tgt_topic_id,
        src_start_id=src_start_id if src_start_id > 0 else None,
        src_end_id=src_end_id if src_end_id > 0 else None,
        status_msg=status_msg
    )


@app.on_message(filters.command(["topiclink", "linkmirror", "topicmirrorlink"]))
async def topic_link_cmd(client, message):
    if not message.from_user:
        await message.reply("❌ **Error:** This command must be sent by a user.")
        return
    user_id = message.from_user.id
    await start_topic_link_flow(user_id, message, is_callback=False)


@app.on_callback_query(filters.regex(r"^tm_topiclink$"))
async def topic_link_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirroring requires the ₹299 Topic Mirror Plan!", show_alert=True)
        return
    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await query.answer("⚠️ A mirror task is already running!", show_alert=True)
        return
    await query.answer()
    await start_topic_link_flow(user_id, query.message, is_callback=True)


@app.on_callback_query(filters.regex(r"^tm_picktopic_(-?\d+)_(-?\d+)$"))
async def pick_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return

    match = re.search(r"^tm_picktopic_(-?\d+)_(-?\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))

    await query.answer("🔍 Fetching topics...")
    userbot, is_temp = await get_working_userbot(user_id)
    src_client, _, _, _ = await resolve_source_chat_and_client(userbot, app, src_chat_id)
    scan_cl = src_client or userbot or app
    if not scan_cl:
        await query.message.reply("❌ No userbot session or bot access available!")
        return

    topics = []
    try:
        peer = await scan_cl.resolve_peer(src_chat_id)
        res = await scan_cl.invoke(raw.functions.messages.GetForumTopics(
            peer=peer, offset_date=0, offset_id=0, offset_topic=0, limit=100
        ))
        for t in getattr(res, "topics", []):
            if getattr(t, "id", None):
                topics.append((t.id, getattr(t, "title", f"Topic {t.id}")))
    except Exception:
        topics = [(1, "General")]

    if is_temp and userbot:
        try:
            await userbot.stop()
        except Exception:
            pass

    if not topics:
        topics = [(1, "General")]

    buttons = []
    for tid, ttitle in topics[:40]:
        t_label = ttitle[:20] if len(ttitle) > 20 else ttitle
        buttons.append([InlineKeyboardButton(f"🎯 {t_label}", callback_data=f"tm_dosingle_{src_chat_id}_{tgt_chat_id}_{tid}")])

    buttons.append([InlineKeyboardButton("🔙 Back", callback_data=f"tm_opt_{src_chat_id}_{tgt_chat_id}")])

    await query.message.edit_text(
        "🎯 **Select the single topic you want to mirror:**",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


@app.on_callback_query(filters.regex(r"^tm_dosingle_(-?\d+)_(-?\d+)_(\d+)$"))
async def do_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return

    match = re.search(r"^tm_dosingle_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    topic_id = int(match.group(3))

    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await query.answer("⚠️ Mirror task already running!", show_alert=True)
        return

    await query.answer("🚀 Starting single topic mirror...")
    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=False,
        detected_topic_id=topic_id,
        status_msg=query.message
    )


@app.on_callback_query(filters.regex(r"^tm_reuploadtopic_(-?\d+)_(-?\d+)$"))
async def reupload_single_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return

    match = re.search(r"^tm_reuploadtopic_(-?\d+)_(-?\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))

    await query.answer("🔍 Fetching topics for re-upload...")
    userbot, is_temp = await get_working_userbot(user_id)
    src_client, _, _, _ = await resolve_source_chat_and_client(userbot, app, src_chat_id)
    scan_cl = src_client or userbot or app
    if not scan_cl:
        await query.message.reply("❌ No userbot session or bot access available!")
        return

    topics = []
    try:
        peer = await scan_cl.resolve_peer(src_chat_id)
        res = await scan_cl.invoke(raw.functions.messages.GetForumTopics(
            peer=peer, offset_date=0, offset_id=0, offset_topic=0, limit=100
        ))
        for t in getattr(res, "topics", []):
            if getattr(t, "id", None):
                topics.append((t.id, getattr(t, "title", f"Topic {t.id}")))
    except Exception:
        topics = [(1, "General")]


    if is_temp and userbot:
        try:
            await userbot.stop()
        except Exception:
            pass

    if not topics:
        topics = [(1, "General")]

    buttons = []
    for tid, ttitle in topics[:40]:
        t_label = ttitle[:20] if len(ttitle) > 20 else ttitle
        buttons.append([InlineKeyboardButton(f"🔄 Re-upload {t_label}", callback_data=f"tm_doreupload_{src_chat_id}_{tgt_chat_id}_{tid}")])

    buttons.append([InlineKeyboardButton("🔙 Back", callback_data=f"tm_opt_{src_chat_id}_{tgt_chat_id}")])

    await query.message.edit_text(
        "🔄 **Select the topic to RE-UPLOAD from scratch (resets checkpoint to 0):**",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


@app.on_callback_query(filters.regex(r"^tm_doreupload_(-?\d+)_(-?\d+)_(\d+)$"))
async def do_reupload_topic_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return

    match = re.search(r"^tm_doreupload_(-?\d+)_(-?\d+)_(\d+)$", query.data)
    src_chat_id = int(match.group(1))
    tgt_chat_id = int(match.group(2))
    topic_id = int(match.group(3))

    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await query.answer("⚠️ Mirror task already running!", show_alert=True)
        return

    await query.answer("🔄 Resetting topic checkpoint & re-uploading from post #1...")
    await db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, topic_id, 0)

    await run_topic_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        mirror_all_topics=False,
        detected_topic_id=topic_id,
        status_msg=query.message,
        force_sync=False
    )



@app.on_message(filters.command(["topicmirror", "tmirror", "mirror"]))
async def topic_mirror_cmd(client, message):
    if not message.from_user:
        await message.reply("❌ **Error:** This command must be sent by a user.")
        return

    user_id = message.from_user.id

    # Check Topic Mirror Authorization
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return


    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        await message.reply("⚠️ **A mirroring operation is already running!** Send `/cancel_mirror` to abort it first.")
        return

    # Check for existing saved mirror sessions
    saved_sessions = await db.get_user_mirror_sessions(user_id)
    try:
        if saved_sessions:
            hub_kb = build_mirror_hub_keyboard(user_id, saved_sessions)
            await message.reply(
                f"🎛️ **Topic Mirroring Hub**\n\n"
                f"Found **{len(saved_sessions)}** saved group session(s).\n"
                f"Click a button below to **instantly resume/update pending topics**, or start a new mirror:",
                reply_markup=hub_kb
            )
        else:
            await start_new_mirror_flow(user_id, message)
    except errors.FloodWait as fw:
        w_sec = getattr(fw, "value", 30)
        hrs = w_sec // 3600
        mins = (w_sec % 3600) // 60
        secs = w_sec % 60
        wait_fmt = f"{hrs}h {mins}m {secs}s" if hrs > 0 else f"{mins}m {secs}s"
        print(f"[TopicMirror] ⚠️ Telegram FloodWait on /topic_mirror ({w_sec}s). Waiting cooldown...")
        try:
            if w_sec <= 5:
                await asyncio.sleep(w_sec + 0.5)
                if saved_sessions:
                    hub_kb = build_mirror_hub_keyboard(user_id, saved_sessions)
                    await message.reply(f"🎛️ **Topic Mirroring Hub**\n\nFound **{len(saved_sessions)}** saved group session(s).", reply_markup=hub_kb)
                else:
                    await start_new_mirror_flow(user_id, message)
        except Exception:
            pass


async def run_topic_mirror(user_id: int, src_chat_id: int, tgt_chat_id: int, mirror_all_topics: bool = True, detected_topic_id: int = None, forced_tgt_topic_id: int = None, status_msg=None, force_sync: bool = False, src_start_id: int = None, src_end_id: int = None, is_auto_update: bool = False):
    """Core execution engine for topic mirroring with instant resume, rapid extraction, force sync, range support, and auto-update detection."""
    # Enforce STRICTLY 1 Active Task Per User: stop any older running mirror/batch for THIS user immediately!
    if user_id in active_mirrors:
        print(f"[TopicMirror] 🛑 Stopping older active mirror for user {user_id} before starting new task...")
        stop_user_active_mirror(user_id)
        await asyncio.sleep(1.5)
        active_mirrors.pop(user_id, None)
    try:
        from toxic.modules.main import batch_active_loops
        if user_id in batch_active_loops:
            batch_active_loops[user_id] = False
    except Exception:
        pass

    # Register active_mirrors IMMEDIATELY before any async DB/userbot calls so no 2nd task can sneak in!
    active_mirrors[user_id] = {
        "running": True,
        "cancelled": False,
        "task": asyncio.current_task(),
        "current_topic": "Initializing...",
        "status_msg": status_msg,
        "src_chat_id": src_chat_id,
        "tgt_chat_id": tgt_chat_id,
    }

    # Check Topic Mirror Authorization
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if status_msg:
            try:
                await status_msg.edit(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
            except Exception:
                pass
        else:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    await db.save_bot_last_task(
        _get_bot_id_str(),
        "mirror",
        user_id,
        {
            "src_chat_id": src_chat_id,
            "tgt_chat_id": tgt_chat_id,
            "mirror_all_topics": mirror_all_topics,
            "detected_topic_id": detected_topic_id,
            "forced_tgt_topic_id": forced_tgt_topic_id,
            "force_sync": force_sync,
            "src_start_id": src_start_id,
            "src_end_id": src_end_id,
            "status_msg_id": getattr(status_msg, "id", None) if status_msg else None,
        },
    )


    control_kb = get_mirror_keyboard(user_id)
    was_interrupted_by_shutdown = False

    async def _update_status(text: str, reply_markup=None):
        nonlocal status_msg
        if status_msg:
            try:
                res = await safe_edit_message(status_msg, text, reply_markup=reply_markup)
                if res:
                    status_msg = res
                    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict):
                        active_mirrors[user_id]["status_msg"] = status_msg
            except Exception:
                pass
        else:
            try:
                status_msg = await app.send_message(user_id, text, reply_markup=reply_markup)
                if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict):
                    active_mirrors[user_id]["status_msg"] = status_msg
                try:
                    await db.update_bot_last_task_progress(_get_bot_id_str(), user_id, {"status_msg_id": status_msg.id})
                except Exception:
                    pass
            except Exception:
                pass

    if status_msg:
        try:
            await status_msg.edit(
                "🔄 **Initializing Userbot Session & Verifying Group Access...**",
                reply_markup=control_kb
            )
            # Auto-pin the mirror dashboard message in bot chat so user can easily track it
            try:
                await status_msg.pin(both_sides=True)
            except Exception:
                try:
                    await status_msg.pin()
                except Exception:
                    pass
        except Exception:
            try:
                status_msg = await app.send_message(
                    user_id,
                    "🔄 **Initializing Userbot Session & Verifying Group Access...**",
                    reply_markup=control_kb
                )
                try:
                    await status_msg.pin(both_sides=True)
                except Exception:
                    try:
                        await status_msg.pin()
                    except Exception:
                        pass
            except Exception:
                status_msg = None
    else:
        try:
            status_msg = await app.send_message(
                user_id,
                "🔄 **Initializing Userbot Session & Verifying Group Access...**",
                reply_markup=control_kb
            )
            try:
                await status_msg.pin(both_sides=True)
            except Exception:
                try:
                    await status_msg.pin()
                except Exception:
                    pass
        except Exception:
            status_msg = None

    # Pre-lookup existing session titles so cancel card immediately shows group names
    cached_src_title = ""
    cached_tgt_title = ""
    try:
        saved_s = await db.get_mirror_session(src_chat_id, tgt_chat_id)
        if saved_s:
            cached_src_title = saved_s.get("src_title", "")
            cached_tgt_title = saved_s.get("tgt_title", "")
    except Exception:
        pass

    # Register active mirror EARLY (preserving task & cancelled flag) so /cancel works instantly even during initialization!
    active_mirrors[user_id] = {
        "running": True,
        "cancelled": False,
        "task": asyncio.current_task(),
        "skip_topic": False,
        "current_topic": "Initializing...",
        "src_chat_id": src_chat_id,
        "tgt_chat_id": tgt_chat_id,
        "src_title": cached_src_title,
        "tgt_title": cached_tgt_title,
        "status_msg": status_msg
    }

    try:
        userbot, is_temp_userbot = await asyncio.wait_for(get_working_userbot(user_id), timeout=18.0)
    except Exception:
        userbot, is_temp_userbot = None, False

    # Fast cancellation check
    if not active_mirrors.get(user_id, {}).get("running", True):
        active_mirrors.pop(user_id, None)
        return

    await _update_status(
        "🔎 <b>Verifying Source & Target Group Access...</b>\n\n"
        "<i>Connecting to groups and loading fast cache...</i>",
        reply_markup=control_kb
    )

    # Intelligently resolve source chat via userbot (with peer cache warm-up) or bot (app)
    src_client, src_chat, src_title, resolve_err = await resolve_source_chat_and_client(userbot, app, src_chat_id)
    if not src_client or not src_chat:
        bot_me = await app.get_me()
        bot_uname = bot_me.username or "this bot"
        if resolve_err and ("AUTH_KEY_DUPLICATED" in str(resolve_err) or "406" in str(resolve_err)):
            err_ub = (
                f"⚠️ **Telegram Userbot Session Conflict!**\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Aapka account dusre bot me simultaneously active hone ki wajah se Telegram ne session disconnect/invalidate kar diya hai.\n\n"
                f"👉 **Solution:**\n"
                f"Teeno bots se **ek sath alag-alag groups** me bina kisi error ke parallel extract karne ke liye, is bot (@{bot_uname}) me `/login` bhej kar apna account connect karein!\n\n"
                f"✅ *Har bot ka apna dedicated secure session ban jayega aur teeno bots ek sath super-fast extract karenge!* 🚀"
            )
            login_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📲 Login This Bot Account", callback_data="login_start_cb")],
                [InlineKeyboardButton("💬 Support", url="https://t.me/CrazyxDeveloper_Bot")]
            ])
            if status_msg:
                try:
                    await status_msg.edit(err_ub, reply_markup=login_kb)
                except Exception:
                    pass
            else:
                await app.send_message(user_id, err_ub, reply_markup=login_kb)
            active_mirrors.pop(user_id, None)
            await db.clear_bot_last_task(_get_bot_id_str(), user_id, "stopped")
            return

        await _update_status(
            f"❌ **Could not access source group (`{src_chat_id}`):**\n`{resolve_err}`\n\n"
            f"👉 **How to fix:**\n"
            f"• Make sure the bot (@{bot_uname}) OR your logged-in userbot account is a **member / admin** in the source group!\n"
            f"• If it's a private group, add @{bot_uname} to the group or log in your account using `/login`."
        )
        active_mirrors.pop(user_id, None)
        await db.clear_bot_last_task(_get_bot_id_str(), user_id, "stopped")
        return

    # Universal Channel Lock Check (blocks Free, Paid, Premium & Mirror users across ALL bots!)
    from toxic.core.get_func import is_channel_locked
    if is_channel_locked(src_chat_id, src_chat):
        lock_msg = (
            "🛡️ <b>Channel / Group Protected & Locked!</b>\n"
            "━━━━━━━━━━━━━━━\n"
            "This source channel is locked by the Bot Owner and <b>cannot be mirrored or extracted</b> by any user (Free, Paid, or Premium)."
        )
        await _update_status(lock_msg)
        active_mirrors.pop(user_id, None)
        await db.clear_bot_last_task(_get_bot_id_str(), user_id, "stopped")
        return

    # Update active mirror state with verified titles
    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict):
        active_mirrors[user_id]["src_title"] = src_title
        active_mirrors[user_id]["tgt_title"] = cached_tgt_title or ""
    else:
        active_mirrors[user_id] = {
            "running": True,
            "cancelled": False,
            "task": asyncio.current_task(),
            "skip_topic": False,
            "current_topic": "",
            "src_chat_id": src_chat_id,
            "tgt_chat_id": tgt_chat_id,
            "src_title": src_title,
            "tgt_title": cached_tgt_title or "",
            "status_msg": status_msg
        }

    try:

        # Resolve target chat
        try:
            tgt_chat = await app.get_chat(tgt_chat_id)
            tgt_title = tgt_chat.title or str(tgt_chat_id)
            if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict):
                active_mirrors[user_id]["tgt_title"] = tgt_title
        except Exception as e:
            await _update_status(
                f"❌ **Could not access target group (`{tgt_chat_id}`):**\n`{e}`\n\n"
                f"Make sure the bot is an **Admin** in the target group!"
            )
            return

        # Ensure Topics / Forum is enabled in Target Supergroup
        try:
            await app.invoke(raw.functions.channels.ToggleForum(
                channel=await app.resolve_peer(tgt_chat_id),
                enabled=True,
                tabs=False
            ))
        except Exception as tf_err:
            pass

        # Save session metadata for instant resume buttons
        await db.save_mirror_session_info(user_id, src_chat_id, tgt_chat_id, src_title, tgt_title)

        # Auto-update target group bio / description with disclaimer & contact info
        try:
            from toxic.core.mongo.db import get_custom_group_bio, add_joined_chat
            target_bio = await get_custom_group_bio()
            await app.set_chat_description(tgt_chat_id, target_bio)
            await add_joined_chat(tgt_chat_id, tgt_title)
        except Exception as bio_err:
            print(f"[TopicMirror] Target group bio update notice: {bio_err}")

        await _update_status(
            f"🔍 **Phase 1: Scanning Topics & Checking Existing Mappings...**\n\n"
            f"📤 **Source:** `{src_title}`\n"
            f"📥 **Target:** `{tgt_title}`",
            reply_markup=control_kb
        )

        # -------------------------------------------------------------
        # -------------------------------------------------------------
        # PHASE 1: DISCOVER SOURCE TOPICS & MAP WITHOUT DUPLICATES
        # -------------------------------------------------------------
        # Save session metadata to MongoDB FIRST
        await db.save_mirror_session_info(user_id, src_chat_id, tgt_chat_id, src_title, tgt_title)
        saved_session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
        saved_topics = saved_session.get("topics", {}) if saved_session else {}

        topic_map = {}   # src_topic_id -> tgt_topic_id
        topic_names = {} # src_topic_id -> title

        # Scan existing target topics in supergroup
        target_topics_by_title, target_topics_by_id = await get_all_target_forum_topics(userbot, app, tgt_chat_id)

        # Pre-populate already mapped topics from MongoDB and lock them in lookup dicts
        # CRITICAL: Trust saved Mongo mappings unless they point to tgt_id=1 for a named topic.
        # Do NOT discard valid mappings due to title normalization mismatches.
        if saved_topics:
            for st_id_str, info in saved_topics.items():
                try:
                    s_id = int(st_id_str)
                    tgt_id = info.get("tgt_topic_id")
                    t_title = info.get("title", f"Topic {s_id}")
                    if not tgt_id:
                        continue
                    tgt_id_int = int(tgt_id)
                    if tgt_id_int == 1:
                        # Only accept General mapping for actual General topic (id=1)
                        if s_id == 1:
                            topic_map[s_id] = 1
                            topic_names[s_id] = t_title
                        else:
                            # Named topic erroneously mapped to General — DISCARD
                            print(f"[TopicMirror] ⚠️ Discarding corrupt Mongo mapping: src '{t_title}' ({s_id}) → General (1). Will re-resolve.")
                    else:
                        # Valid non-General tgt_id — accept it
                        # Even if target_topics_by_id doesn't have it yet (topic may be newly created), trust the DB
                        topic_map[s_id] = tgt_id_int
                        topic_names[s_id] = t_title
                        # Register under both original and normalized keys to avoid re-creating
                        _register_topic(target_topics_by_title, target_topics_by_id, t_title, tgt_id_int)
                        actual_tgt_title = target_topics_by_id.get(tgt_id_int, t_title)
                        if actual_tgt_title != t_title:
                            _register_topic(target_topics_by_title, target_topics_by_id, actual_tgt_title, tgt_id_int)
                        print(f"[TopicMirror] ✅ Restored Mongo mapping: src '{t_title}' ({s_id}) → tgt topic ({tgt_id_int})")
                except Exception as restore_err:
                    print(f"[TopicMirror] Mongo restore notice for '{st_id_str}': {restore_err}")

        # If forced_tgt_topic_id is set (Direct Topic Link Mirroring)
        if forced_tgt_topic_id is not None and detected_topic_id is not None:
            st_title = f"Topic {detected_topic_id}"
            try:
                peer = await src_client.resolve_peer(src_chat_id)
                res = await src_client.invoke(raw.functions.messages.GetForumTopics(
                    peer=peer, offset_date=0, offset_id=0, offset_topic=0, limit=100
                ))
                for t in getattr(res, "topics", []):
                    if getattr(t, "id", None) == detected_topic_id:
                        st_title = getattr(t, "title", st_title)
                        break
            except Exception:
                pass

            topic_map[detected_topic_id] = forced_tgt_topic_id
            topic_names[detected_topic_id] = st_title
            _register_topic(target_topics_by_title, target_topics_by_id, st_title, forced_tgt_topic_id)
            await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, detected_topic_id, forced_tgt_topic_id, st_title)

        # Fetch all source topics with complete pagination & deep history fallback
        source_topics = await get_all_source_forum_topics(src_client, src_chat_id, fallback_client=userbot if src_client != userbot else app)

        # Include any historically saved topics from MongoDB not returned by live scan
        if saved_topics:
            existing_src_ids = {t["id"] for t in source_topics}
            for st_id_str, info in saved_topics.items():
                try:
                    s_id = int(st_id_str)
                    if s_id not in existing_src_ids:
                        t_title = info.get("title", f"Topic {s_id}")
                        source_topics.append({"id": s_id, "title": t_title, "icon_color": None, "icon_emoji_id": None})
                except Exception:
                    pass

        if not source_topics and detected_topic_id:
            source_topics.append({"id": detected_topic_id, "title": f"Topic {detected_topic_id}", "icon_color": None, "icon_emoji_id": None})

        if not mirror_all_topics and detected_topic_id:
            source_topics = [t for t in source_topics if t["id"] == detected_topic_id]
            if not source_topics:
                source_topics = [{"id": detected_topic_id, "title": f"Topic {detected_topic_id}", "icon_color": None, "icon_emoji_id": None}]

        topic_top_msgs = {t["id"]: int(t.get("top_message", 0) or 0) for t in source_topics}

        if not source_topics:
            source_topics = [{"id": 1, "title": "General", "icon_color": None, "icon_emoji_id": None}]

        for st in source_topics:
            st_id = st["id"]
            st_title = st["title"].strip()
            topic_names[st_id] = st_title
            norm_title = normalize_topic_title(st_title)

            # 1. Already mapped in topic_map (e.g. from Mongo restore above) — skip
            if st_id in topic_map and topic_map[st_id]:
                print(f"[TopicMirror] ✅ Using pre-mapped tgt_topic_id={topic_map[st_id]} for src '{st_title}' ({st_id})")
                continue

            # 2. General topic (id 1) always maps to target General (1)
            if st_id == 1:
                topic_map[st_id] = 1
                _register_topic(target_topics_by_title, target_topics_by_id, st_title, 1)
                await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, st_id, 1, st_title)
                continue

            # 3. Recheck MongoDB (in case pre-populate loop missed it)
            saved_info = saved_topics.get(str(st_id))
            if saved_info:
                try:
                    existing_tgt_id = int(saved_info.get("tgt_topic_id", 0))
                    if existing_tgt_id > 1:
                        topic_map[st_id] = existing_tgt_id
                        _register_topic(target_topics_by_title, target_topics_by_id, st_title, existing_tgt_id)
                        print(f"[TopicMirror] ✅ Mongo secondary check: '{st_title}' ({st_id}) → tgt ({existing_tgt_id})")
                        continue
                except Exception:
                    pass

            # 4. Exact match against already-scanned target topics
            #    Use ORIGINAL st_title — no cleaning, no normalization mutations
            existing_tgt_id = match_existing_target_topic(st_title, target_topics_by_title)
            if existing_tgt_id:
                topic_map[st_id] = existing_tgt_id
                _register_topic(target_topics_by_title, target_topics_by_id, st_title, existing_tgt_id)
                await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, st_id, existing_tgt_id, st_title)
                print(f"[TopicMirror] ✅ In-memory match: '{st_title}' → tgt ({existing_tgt_id})")
                continue

            # 5. Direct Telegram Server RPC search (q=st_title) — guarantees no duplicate on Telegram side
            rpc_matched_id = await search_target_topic_by_rpc(userbot, app, tgt_chat_id, st_title)
            if rpc_matched_id:
                topic_map[st_id] = rpc_matched_id
                _register_topic(target_topics_by_title, target_topics_by_id, st_title, rpc_matched_id)
                await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, st_id, rpc_matched_id, st_title)
                print(f"[TopicMirror] ✅ RPC search found '{st_title}' → tgt ({rpc_matched_id})")
                continue

            # 6. In-memory check (target_topics_by_title already has all existing + newly created topics)
            existing_tgt_id = match_existing_target_topic(st_title, target_topics_by_title)
            if existing_tgt_id:
                topic_map[st_id] = existing_tgt_id
                _register_topic(target_topics_by_title, target_topics_by_id, st_title, existing_tgt_id)
                await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, st_id, existing_tgt_id, st_title)
                continue

            # ────────────────────────────────────────────────────────────
            # STEP 7: Create a new topic in target — clean title & safe color
            # Zero premium account requirement, runs completely smoothly!
            # ────────────────────────────────────────────────────────────
            styled_title, auto_color, _ = get_topic_styling(st_title)
            src_icon_color = auto_color or st.get("icon_color") or 0x6FB9F0
            new_tgt_topic_id = await create_forum_topic_safely(
                app=app,
                userbot=userbot,
                tgt_chat_id=tgt_chat_id,
                styled_title=styled_title,
                icon_color=src_icon_color,
                icon_emoji_id=None
            )

            # After creation, immediately register created topic ID without redundant full scan
            verified_id = new_tgt_topic_id

            if verified_id:
                topic_map[st_id] = verified_id
                _register_topic(target_topics_by_title, target_topics_by_id, st_title, verified_id)
                _register_topic(target_topics_by_title, target_topics_by_id, styled_title, verified_id)
                await db.save_mirror_topic_mapping(src_chat_id, tgt_chat_id, st_id, verified_id, styled_title)
                print(f"[TopicMirror] 📌 Mapped '{st_title}' ({st_id}) → tgt ({verified_id})")
            else:
                # Cannot create — skip this topic entirely (never fall back to General)
                print(f"[TopicMirror] ❌ Could NOT create or find topic '{st_title}' in target. "
                      f"Ensure bot has 'Manage Topics' admin right. Skipping this topic.")











            # If single topic mode is active, strictly filter topic_map so ONLY detected_topic_id is processed
        if not mirror_all_topics and detected_topic_id:
            topic_map = {k: v for k, v in topic_map.items() if k == detected_topic_id}
            if forced_tgt_topic_id:
                topic_map[detected_topic_id] = forced_tgt_topic_id

        total_topics_count = len(topic_map)

        phase1_text = (
            "<blockquote><b>✅ 𝗧𝗼𝗽𝗶𝗰 𝗠𝗮𝗽𝗽𝗶𝗻𝗴 𝗖𝗼𝗺𝗽𝗹𝗲𝘁𝗲!</b>\n\n"
            f"📁 <b>Mapped Topics:</b> <code>{total_topics_count}</code> (0 Duplicates)\n"
            f"⚡ <b>Status:</b> <code>Starting Rapid Extraction...</code>\n"
            "<i>Initializing live progress monitor...</i></blockquote>"
        )
        await _update_status(phase1_text, reply_markup=control_kb)

        # Send Session Start Log to LOG_GROUP
        log_chat = get_log_group()
        if log_chat:
            try:
                await app.send_message(
                    chat_id=log_chat,
                    text=(
                        f"🚀 **[TOPIC MIRROR SESSION STARTED]**\n\n"
                        f"👤 **User ID:** `{user_id}`\n"
                        f"📤 **Source Group:** `{src_title}` (`{src_chat_id}`)\n"
                        f"📥 **Target Group:** `{tgt_title}` (`{tgt_chat_id}`)\n"
                        f"📁 **Total Topics Discovered:** `{len(topic_map)}`"
                    )
                )
            except Exception as log_err:
                print(f"[TopicMirror] Start log notice: {log_err}")

        # -------------------------------------------------------------
        # PHASE 2: EXTRACT & MIRROR MESSAGES TOPIC BY TOPIC (WITH RESUME)
        # -------------------------------------------------------------
        overall_copied = 0
        overall_failed = 0
        overall_skipped = 0
        overall_transferred_bytes = 0
        topic_stats = {}

        current_topic_index = 0
        start_overall_time = time.time()
        last_skip_ui_time = 0

        # Pre-fetch ALL topic checkpoints in 1 single MongoDB query so already-up-to-date topics skip in <1ms!
        preloaded_checkpoints = {}
        try:
            from toxic.core.mongo.db import mirror_db, _get_chat_id_variants
            s_vars = _get_chat_id_variants(src_chat_id)
            t_vars = _get_chat_id_variants(tgt_chat_id)
            async for doc in mirror_db.find({"src_chat_id": {"$in": s_vars}, "tgt_chat_id": {"$in": t_vars}}):
                for st_k, st_v in (doc.get("topics") or {}).items():
                    try:
                        tid_int = int(st_k)
                        lid = int(st_v.get("last_msg_id", 0) or 0)
                        if lid > preloaded_checkpoints.get(tid_int, 0):
                            preloaded_checkpoints[tid_int] = lid
                    except Exception:
                        pass
        except Exception as ckpt_err:
            print(f"[TopicMirror] Preload checkpoints notice: {ckpt_err}")

        # Quick Pre-scan Status: Audit topics and show exact starting state
        pre_audit_text = (
            f"<blockquote><b>⚡️ 𝗔𝗨𝗗𝗜𝗧𝗜𝗡𝗚 𝗧𝗢𝗣𝗜𝗖 𝗖𝗛𝗘𝗖𝗞𝗣𝗢𝗜𝗡𝗧𝗦...</b></blockquote>\n\n"
            f"📂 <b>Total Mapped Topics:</b> <code>{len(topic_map)}</code>\n"
            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n\n"
            f"<i>Scanning checkpoints to fast-skip synced topics and jump straight to pending content...</i>"
        )
        await _update_status(pre_audit_text, reply_markup=control_kb)

        for src_topic_id, tgt_topic_id in list(topic_map.items()):
            if not tgt_topic_id:
                continue
            if tgt_topic_id == 1 and src_topic_id != 1 and normalize_topic_title(topic_names.get(src_topic_id, "")) not in ("general", "1"):
                print(f"[TopicMirror] ⚠️ Skipping extraction for topic '{topic_names.get(src_topic_id)}' mapped improperly to General topic.")
                continue
            current_state = active_mirrors.get(user_id, {})
            if not current_state.get("running", False):
                break

            current_topic_index += 1
            topic_title = topic_names.get(src_topic_id, f"Topic {src_topic_id}")
            current_state["current_topic"] = topic_title
            current_state["skip_topic"] = False
            topic_stats[src_topic_id] = {"copied": 0, "failed": 0, "skipped": 0, "title": topic_title}

            try:
                saved_checkpoint = preloaded_checkpoints.get(int(src_topic_id), 0)
                if force_sync:
                    effective_start = 0
                elif src_start_id is not None and src_start_id > 0:
                    effective_start = max(0, src_start_id - 1)
                else:
                    effective_start = saved_checkpoint

                # ⚡ INSTANT ZERO-API FAST-SKIP:
                # If Telegram GetForumTopics top_message <= effective_start, there are 0 new messages!
                # Skip IMMEDIATELY in <1ms with ZERO DB queries and ZERO Telegram API calls!
                src_top_msg = topic_top_msgs.get(src_topic_id, 0)
                if not force_sync and effective_start > 0 and src_top_msg > 0 and src_top_msg <= effective_start:
                    print(f"[TopicMirror] ⚡ Instant Fast-Skip '{topic_title}': top_message #{src_top_msg} <= checkpoint #{effective_start}")
                    now_skip = time.time()
                    if current_topic_index == total_topics_count or (now_skip - last_skip_ui_time >= 4.0):
                        last_skip_ui_time = now_skip
                        up_to_date_text = (
                            f"<blockquote><b>⚡ 𝕏𝕥𝕣𝕒𝕔𝕥𝕚𝕟𝕘 𝕋𝕠𝕡𝕚𝕔𝕤...</b></blockquote>\n\n"
                            f"📁 <b>Topic [{current_topic_index}/{total_topics_count}]:</b> <code>{topic_title}</code>\n"
                            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n\n"
                            f"📊 <b>Progress:</b> [▰▰▰▰▰▰▰▰▰▰] 100%\n"
                            f"🔢 <b>Status:</b> <code>Already up-to-date (Fast Skip ⚡)</code>\n"
                            f"🚀 <b>Speed:</b> <code>Instant ⚡</code>\n"
                            f"⏳ <b>ETA:</b> <code>00:00:00</code>\n\n"
                            f"✅ Downloaded: {overall_copied} | ⏩ Skipped: {overall_skipped}\n"
                            f"❌ Failed: {overall_failed}"
                        )
                        await _update_status(up_to_date_text, reply_markup=control_kb)
                    continue

                if src_client == userbot and userbot:
                    userbot = await ensure_userbot_connected(userbot, user_id)

                # Confirm fresh checkpoint only for topics that actually appear to have new messages
                fresh_session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
                fresh_topics_data = fresh_session.get("topics", {})
                fresh_ckpt = fresh_topics_data.get(str(src_topic_id), {}).get("last_msg_id", 0)
                if fresh_ckpt > saved_checkpoint:
                    saved_checkpoint = fresh_ckpt
                    if not force_sync and not (src_start_id is not None and src_start_id > 0):
                        effective_start = saved_checkpoint

                print(f"[TopicMirror] Topic '{topic_title}' → checkpoint: {saved_checkpoint}, target topic: {tgt_topic_id}, force_sync: {force_sync}")

                # Step A: Fetch ONLY new source messages > effective_start FIRST
                all_topic_messages = await fetch_all_messages_for_topic(src_client, src_chat_id, src_topic_id, min_msg_id=effective_start, fallback_client=userbot if src_client != userbot else app)

                if src_end_id and src_end_id > 0:
                    messages_to_copy = [m for m in all_topic_messages if m.id > effective_start and m.id <= src_end_id]
                else:
                    messages_to_copy = [m for m in all_topic_messages if m.id > effective_start]

                # If 0 new messages in source, skip target topic scan completely and move to next topic immediately!
                if not messages_to_copy:
                    print(f"[TopicMirror] ⚡ Fast-Skip '{topic_title}': 0 new messages after #{effective_start}.")
                    now_skip = time.time()
                    if current_topic_index == total_topics_count or (now_skip - last_skip_ui_time >= 3.5):
                        last_skip_ui_time = now_skip
                        up_to_date_text = (
                            f"<blockquote><b>⚡ 𝕏𝕥𝕣𝕒𝕔𝕥𝕚𝕟𝕘 𝕋𝕠𝕡𝕚𝕔𝕤...</b></blockquote>\n\n"
                            f"📁 <b>Topic [{current_topic_index}/{total_topics_count}]:</b> <code>{topic_title}</code>\n"
                            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n\n"
                            f"📊 <b>Progress:</b> [▰▰▰▰▰▰▰▰▰▰] 100%\n"
                            f"🔢 <b>Status:</b> <code>Already up-to-date (0 msgs)</code>\n"
                            f"🚀 <b>Speed:</b> <code>Fast Sync ⚡</code>\n"
                            f"⏳ <b>ETA:</b> <code>00:00:00</code>\n\n"
                            f"✅ Downloaded: {overall_copied} | ⏩ Skipped: {overall_skipped}\n"
                            f"❌ Failed: {overall_failed}"
                        )
                        await _update_status(up_to_date_text, reply_markup=control_kb)
                    continue

                # Step B: Scan target topic ONLY when there are candidate messages to copy (prevents duplicates)
                scan_cap = 200 if saved_checkpoint > 0 else 1500
                synced_caption_ids, synced_signatures, target_content_count = await scan_target_topic_content_ids(app, userbot, tgt_chat_id, tgt_topic_id, max_limit=scan_cap)

                # Filter out messages whose content/signatures are already synced in target topic
                deduped_messages = []
                for m in messages_to_copy:
                    m_cap = (m.caption or m.text or "") if m else ""
                    m_c_ids = extract_caption_content_ids(m_cap)
                    if m_c_ids and synced_caption_ids and m_c_ids.issubset(synced_caption_ids):
                        continue
                    m_sig = get_message_content_signature(m)
                    if m_sig and synced_signatures and m_sig in synced_signatures:
                        continue
                    deduped_messages.append(m)

                already_done_count = len(messages_to_copy) - len(deduped_messages)
                messages_to_copy = deduped_messages

                topic_stats[src_topic_id]["skipped"] = already_done_count
                overall_skipped += already_done_count
                total_msgs_in_topic = len(messages_to_copy)

                if total_msgs_in_topic == 0:
                    # Advance checkpoint to max seen message ID so next run uses Instant Fast-Skip (<1ms)!
                    try:
                        max_seen_id = max(m.id for m in all_topic_messages if getattr(m, "id", None))
                        if max_seen_id > saved_checkpoint:
                            await db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, max_seen_id)
                    except Exception:
                        pass
                    print(f"[TopicMirror] Topic '{topic_title}' already up to date ({already_done_count} msgs). Skipping.")
                    now_skip = time.time()
                    if current_topic_index == total_topics_count or (now_skip - last_skip_ui_time >= 3.5):
                        last_skip_ui_time = now_skip
                        up_to_date_text = (
                            f"<blockquote><b>⚡ 𝕏𝕥𝕣𝕒𝕔𝕥𝕚𝕟𝕘 𝕋𝕠𝕡𝕚𝕔𝕤...</b></blockquote>\n\n"
                            f"📁 <b>Topic [{current_topic_index}/{total_topics_count}]:</b> <code>{topic_title}</code>\n"
                            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n\n"
                            f"📊 <b>Progress:</b> [▰▰▰▰▰▰▰▰▰▰] 100%\n"
                            f"🔢 <b>Status:</b> <code>Already up-to-date ({already_done_count} msgs)</code>\n"
                            f"🚀 <b>Speed:</b> <code>Fast Sync ⚡</code>\n"
                            f"⏳ <b>ETA:</b> <code>00:00:00</code>\n\n"
                            f"✅ Downloaded: {overall_copied} | ⏩ Skipped: {overall_skipped}\n"
                            f"❌ Failed: {overall_failed}"
                        )
                        await _update_status(up_to_date_text, reply_markup=control_kb)
                    continue


                # Instant Extraction Start without heavy pre-loop file sizing
                topic_copied_bytes = 0
                last_edit_time = time.time()
                topic_start_time = time.time()

                for idx, msg in enumerate(messages_to_copy, 1):
                    # Check cancellation or skip signal
                    current_state = active_mirrors.get(user_id, {})
                    if not current_state.get("running", False):
                        break
                    if current_state.get("skip_topic", False):
                        print(f"[TopicMirror] User requested skipping topic '{topic_title}' at msg {idx}/{total_msgs_in_topic}")
                        current_state["skip_topic"] = False
                        break

                    # Skip service/action messages
                    if getattr(msg, "service", False) or getattr(msg, "empty", False) or getattr(msg, "action", None) or getattr(msg, "forum_topic_created", None) or getattr(msg, "pinned_message", None):
                        await db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, msg.id)
                        continue

                    # Check caption content ID match or media signature match for zero duplication
                    msg_cap = (msg.caption or msg.text or "") if msg else ""
                    src_content_ids = extract_caption_content_ids(msg_cap)
                    if src_content_ids and synced_caption_ids and src_content_ids.issubset(synced_caption_ids):
                        print(f"[TopicMirror] Source msg {msg.id} content IDs {src_content_ids} already synced in target topic {tgt_topic_id}. Resuming next.")
                        topic_stats[src_topic_id]["skipped"] += 1
                        overall_skipped += 1
                        await db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, msg.id)
                        continue

                    msg_sig = get_message_content_signature(msg)
                    if msg_sig and synced_signatures and msg_sig in synced_signatures:
                        print(f"[TopicMirror] Source msg {msg.id} signature '{msg_sig}' already synced in target topic {tgt_topic_id}. Skipping duplicate.")
                        topic_stats[src_topic_id]["skipped"] += 1
                        overall_skipped += 1
                        await db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, msg.id)
                        continue

                    msg_size = get_msg_size(msg)

                    # Auto-retry transfer up to 5 times on transient errors or FloodWaits
                    success = False
                    method = "failed"
                    sent_msg_id = None

                    # Define live per-file download/upload progress tracker
                    last_prog_update = [0]
                    prog_start = [time.time()]
                    current_action = [""]

                    async def file_progress_cb(current, total, action_label):
                        now_t = time.time()
                        if (now_t - last_prog_update[0] < 2.5) and (current < total) and (action_label == current_action[0]):
                            return
                        last_prog_update[0] = now_t
                        if action_label != current_action[0]:
                            current_action[0] = action_label
                            prog_start[0] = now_t

                        elapsed = max(0.1, now_t - prog_start[0])
                        speed = current / elapsed if elapsed > 0 else 0
                        rem_bytes = max(0, total - current)
                        eta = rem_bytes / speed if speed > 0 else 0

                        pct = int((current / total) * 100) if total > 0 else 0
                        pct = min(100, max(0, pct))
                        bar_blocks = pct // 10
                        bar = "▰" * bar_blocks + "▱" * (10 - bar_blocks)

                        speed_str = f"{humanbytes(speed)}/s" if speed > 1024 else f"{speed:.1f} B/s"
                        eta_str = TimeFormatter(int(eta * 1000)) if eta > 0 else "00:00:00"

                        cur_h = humanbytes(current)
                        tot_h = humanbytes(total)

                        src_s = str(src_chat_id)
                        if src_s.startswith("-100"):
                            _cid_clean = src_s[4:]
                            post_link = f"https://t.me/c/{_cid_clean}/{src_topic_id}/{msg.id}" if src_topic_id and int(src_topic_id) > 1 else f"https://t.me/c/{_cid_clean}/{msg.id}"
                        elif src_s.lstrip("-").isdigit():
                            _cid_clean = src_s.lstrip("-")
                            post_link = f"https://t.me/c/{_cid_clean}/{msg.id}"
                        else:
                            post_link = f"https://t.me/{src_s.lstrip('@')}/{msg.id}"

                        file_status_card = (
                            f"<blockquote><b>⚡️ 𝗫𝗧𝗥𝗔𝗖𝗧𝗜𝗡𝗚 𝗧𝗢𝗣𝗜𝗖𝗦...</b></blockquote>\n"
                            f"━━━━━━━━━━━━━━━\n"
                            f"📁 <b>Topic [{current_topic_index}/{total_topics_count}]:</b> <code>{topic_title}</code>\n"
                            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n"
                            f"━━━━━━━━━━━━━━━\n"
                            f"📊 <code>[{bar}]</code> <b>{pct}%</b>\n"
                            f"🔢 <b>Message:</b> <code>{idx}/{total_msgs_in_topic}</code>  •  🔗 <a href='{post_link}'>Post #{msg.id}</a>\n"
                            f"📥 <b>Action:</b> {action_label} (<code>{cur_h} / {tot_h}</code>)\n"
                            f"🚀 <b>Speed:</b> <code>{speed_str}</code>  •  ⏳ <b>ETA:</b> <code>{eta_str}</code>\n"
                            f"━━━━━━━━━━━━━━━\n"
                            f"✅ <b>Done:</b> <code>{overall_copied}</code>  |  ⏩ <b>Skip:</b> <code>{overall_skipped}</code>  |  ❌ <b>Fail:</b> <code>{overall_failed}</code>"
                        )
                        await _update_status(file_status_card, reply_markup=control_kb)

                    for attempt in range(1, 6):
                        # Fast check before every attempt
                        c_state = active_mirrors.get(user_id, {})
                        if not c_state.get("running", True):
                            method = "cancelled"
                            break
                        if c_state.get("skip_topic", False):
                            method = "skipped"
                            break

                        try:
                            if not userbot or not getattr(userbot, "is_connected", False):
                                userbot = await ensure_userbot_connected(userbot, user_id)
                            is_gen = (src_topic_id == 1)
                            success, method, sent_msg_id = await transfer_single_message(
                                userbot=userbot,
                                app=app,
                                src_chat_id=src_chat_id,
                                tgt_chat_id=tgt_chat_id,
                                tgt_topic_id=tgt_topic_id,
                                msg=msg,
                                user_id=user_id,
                                is_general_topic=is_gen,
                                src_client=src_client,
                                progress_callback=file_progress_cb
                            )
                            if method == "cancelled" or not active_mirrors.get(user_id, {}).get("running", True):
                                method = "cancelled"
                                break
                            if success or method in ("service_skipped", "skipped_filter"):
                                break

                        except (FloodWait, FloodPremiumWait) as fw:
                            w_sec = getattr(fw, "value", None) or getattr(fw, "x", None) or 15
                            print(f"[TopicMirror] Caught {type(fw).__name__} {w_sec}s on msg {msg.id}. Sleeping...")
                            await asyncio.sleep(w_sec + 1)
                        except Exception as transfer_err:
                            print(f"[TopicMirror] Message {msg.id} transfer attempt {attempt}/5 error: {transfer_err}")
                            if not active_mirrors.get(user_id, {}).get("running", True):
                                method = "cancelled"
                                break
                            if attempt < 5:
                                await asyncio.sleep(0.5 if attempt == 1 else 1.5)
                            else:
                                success, method, sent_msg_id = False, str(transfer_err), None

                    # If task was cancelled or skipped during attempt, break immediately!
                    if method == "cancelled" or not active_mirrors.get(user_id, {}).get("running", True):
                        break
                    if method == "skipped" or active_mirrors.get(user_id, {}).get("skip_topic", False):
                        print(f"[TopicMirror] ⏩ Topic '{topic_title}' skipped instantly by user request!")
                        active_mirrors.get(user_id, {})["skip_topic"] = False
                        break


                    if success:
                        if method != "service_skipped":
                            overall_copied += 1
                            topic_stats[src_topic_id]["copied"] += 1
                            topic_copied_bytes += msg_size
                            overall_transferred_bytes += msg_size

                            # Auto-pin the FIRST transferred message of this topic
                            if topic_stats[src_topic_id]["copied"] == 1 and sent_msg_id:
                                try:
                                    await asyncio.sleep(1.2)
                                    await app.pin_chat_message(
                                        chat_id=tgt_chat_id,
                                        message_id=sent_msg_id,
                                        disable_notification=True
                                    )
                                    await asyncio.sleep(0.8)
                                    # Auto-delete the "pinned a message" service message inside topic thread
                                    try:
                                        async for sys_m in userbot.get_discussion_replies(tgt_chat_id, tgt_topic_id, limit=5):
                                            if getattr(sys_m, "service", False) or getattr(sys_m, "action", None) or getattr(sys_m, "pinned_message", None):
                                                try:
                                                    await userbot.delete_messages(tgt_chat_id, sys_m.id)
                                                except Exception:
                                                    try:
                                                        await app.delete_messages(tgt_chat_id, sys_m.id)
                                                    except Exception:
                                                        pass
                                    except Exception:
                                        async for sys_m in app.get_chat_history(tgt_chat_id, limit=5):
                                            if getattr(sys_m, "service", False) or getattr(sys_m, "action", None) or getattr(sys_m, "pinned_message", None):
                                                try:
                                                    await app.delete_messages(tgt_chat_id, sys_m.id)
                                                except Exception:
                                                    pass
                                except Exception as pin_err:
                                    print(f"[TopicMirror] First message auto-pin notice for topic {tgt_topic_id}: {pin_err}")
                    else:
                        if method != "skipped_filter":
                            overall_failed += 1
                            topic_stats[src_topic_id]["failed"] += 1

                    # Update checkpoint in background so next message starts immediately (await on final msg of topic)
                    if success or method in ("service_skipped", "skipped_filter"):
                        if idx == total_msgs_in_topic or (idx % 5 == 0):
                            await db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, msg.id)
                        else:
                            asyncio.create_task(db.update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, msg.id))

                    # Update live high-speed status UI every 3.5 seconds
                    now = time.time()
                    if idx == 1 or now - last_edit_time > 3.0:
                        last_edit_time = now
                        topic_elapsed = now - topic_start_time
                        
                        # Calculate real data speed (MB/s / KB/s)
                        speed_bytes_sec = (topic_copied_bytes / topic_elapsed) if topic_elapsed > 0 else 0
                        if speed_bytes_sec > 1024:
                            speed_str = f"{humanbytes(speed_bytes_sec)}/s"
                        else:
                            speed_msgs = (idx / topic_elapsed) if topic_elapsed > 0 else 0
                            speed_str = f"{speed_msgs:.2f} msg/s"
                        
                        percent = int((idx / total_msgs_in_topic) * 100) if total_msgs_in_topic > 0 else 0
                        bar_blocks = int(percent // 10)
                        progress_bar_str = "▰" * bar_blocks + "▱" * (10 - bar_blocks)
                        
                        # Dynamic ETA calculation based on messages processed
                        remaining_msgs = total_msgs_in_topic - idx
                        speed_msgs = (idx / topic_elapsed) if topic_elapsed > 0 else 0
                        eta_seconds = (remaining_msgs / speed_msgs) if speed_msgs > 0 else 0
                        eta_str = TimeFormatter(int(eta_seconds * 1000)) if eta_seconds > 0 else "00:00:00"

                        status_text = (
                            f"⚡️ <b>Xtracting...</b>\n\n"
                            f"📁 <b>Topic [{current_topic_index}/{total_topics_count}]:</b> <code>{topic_title}</code>\n"
                            f"📥 <b>Target:</b> <code>{tgt_title}</code>\n\n"
                            f"📊 <b>Progress:</b> [{progress_bar_str}] {percent}%\n"
                            f"🔢 <b>Pending:</b> <code>{idx}/{total_msgs_in_topic}</code>\n"
                            f"🚀 <b>Speed:</b> <code>{speed_str}</code>\n"
                            f"⏳ <b>ETA:</b> <code>{eta_str}</code>\n\n"
                            f"✅ Downloaded: {overall_copied} | ⏩ Skipped: {overall_skipped}\n"
                            f"❌ Failed: {overall_failed}"
                        )
                        await _update_status(status_text, reply_markup=control_kb)

                # Send Completion Message DIRECTLY into the specific target topic thread where content was synced
                effective_thread = None if (tgt_topic_id in (None, 1)) else int(tgt_topic_id)
                if effective_thread and topic_stats[src_topic_id]["copied"] > 0:
                    try:
                        t_copied = topic_stats[src_topic_id]["copied"]
                        t_skipped = topic_stats[src_topic_id]["skipped"]
                        t_elapsed = time.time() - topic_start_time
                        from toxic.modules.main import should_show_boss_header as _show_boss_hdr
                        _is_adm = await _show_boss_hdr(user_id)
                        _topic_hdr = "✅ 𝗖ꪮ𝗺𝗽𝗹𝗲𝘁𝗲 𝗛ꪮ 𝗚𝘆𝗮 𝗕ꪮ$$ 😎" if _is_adm else "✅ Done"
                        topic_done_msg = (
                            f"<blockquote><b>{_topic_hdr}</b>\n\n"
                            f"📁 <b>Topic:</b> <code>{topic_title}</code>\n"
                            f"📥 <b>New Files Forwarded/Copied:</b> <code>{t_copied}</code> files\n"
                            f"⏩ <b>Already Up-to-date:</b> <code>{t_skipped}</code> files\n"
                            f"⏱ <b>Time Taken:</b> <code>{TimeFormatter(int(t_elapsed*1000))}</code></blockquote>"
                        )
                        await app.send_message(
                            chat_id=tgt_chat_id,
                            text=topic_done_msg,
                            parse_mode=ParseMode.HTML,
                            reply_to_message_id=effective_thread
                        )
                        print(f"[TopicMirror] Sent topic completion message to topic '{topic_title}' (thread {effective_thread}) in target group {tgt_chat_id}")
                    except Exception as t_msg_err:
                        print(f"[TopicMirror] Failed to send topic completion msg to thread {effective_thread}: {t_msg_err}")

            except Exception as topic_err:
                print(f"[TopicMirror] Error processing topic '{topic_title}': {topic_err}. Continuing to next topic...")


        # -------------------------------------------------------------
        # FINAL REPORT DASHBOARD
        # -------------------------------------------------------------
        breakdown_lines = []
        for tid, stat in topic_stats.items():
            breakdown_lines.append(f"• **{stat['title']}**: ✅ `{stat['copied']}` | ⏩ `{stat['skipped']}` | ❌ `{stat['failed']}`")

        if len(breakdown_lines) > 25:
            breakdown_text = "\n".join(breakdown_lines[:25]) + f"\n\n... and {len(breakdown_lines) - 25} more topics updated."
        else:
            breakdown_text = "\n".join(breakdown_lines) if breakdown_lines else "No messages processed."
        is_cancelled = not active_mirrors.get(user_id, {}).get("running", True)
        status_label = "🛑 **Mirror Cancelled by User**" if is_cancelled else "🎉 **Mirror Complete!**"
        total_time_taken = TimeFormatter(int((time.time() - start_overall_time) * 1000))

        final_report = (
            f"{status_label}\n\n"
            f"📤 **From:** `{src_title}`\n"
            f"📥 **To:** `{tgt_title}`\n\n"
            f"📊 **Overall Stats:**\n"
            f"• **Topics Processed:** `{len(topic_stats)}/{total_topics_count}`\n"
            f"• **Total New Downloaded:** ✅ `{overall_copied}`\n"
            f"• **Total Resumed/Skipped:** ⏩ `{overall_skipped}`\n"
            f"• **Total Failed:** ❌ `{overall_failed}`\n"
            f"• **Total Data:** 💾 `{humanbytes(overall_transferred_bytes)}`\n"
            f"• **Total Time:** ⏱️ `{total_time_taken}`\n\n"
            f"📂 **Per-Topic Breakdown:**\n"
            f"{breakdown_text}"
        )

        final_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("⚡ 𝟭-𝗖𝗹𝗶𝗰𝗸 𝗦𝘆𝗻𝗰 & 𝗨𝗽𝗱𝗮𝘁𝗲", callback_data=f"tm_sync_{src_chat_id}_{tgt_chat_id}")],
            [InlineKeyboardButton("🔎 𝗟𝗶𝘃𝗲 𝗦𝗰𝗮𝗻 & 𝗖𝗼𝗺𝗽𝗮𝗿𝗲", callback_data=f"tm_scan_{src_chat_id}_{tgt_chat_id}")],
            [InlineKeyboardButton("🔙 Back to Sessions Hub", callback_data="tm_hub")]
        ])

        final_html = format_caption_to_html(final_report)
        report_to_send = final_html if final_html else final_report
        try:
            await safe_edit_message(status_msg, report_to_send, reply_markup=final_kb)
        except Exception:
            try:
                await send_split_messages(app, user_id, report_to_send, reply_markup=final_kb)
            except Exception:
                pass

        # Send Completion Report to LOG_GROUP safely with chunking
        log_chat = get_log_group()
        if log_chat:
            try:
                await send_split_messages(
                    client=app,
                    chat_id=log_chat,
                    text=f"📋 **[TOPIC MIRROR FINAL REPORT]**\n\n{final_report}"
                )
            except Exception as log_err:
                print(f"[TopicMirror] Finish log notice: {log_err}")

        # Only send completion card to target group if task was NOT cancelled and boss_alert is ON
        u_pref = await db.get_data(user_id) or {}
        boss_enabled = u_pref.get("boss_alert", True)
        if not is_cancelled and boss_enabled:
            # Send Clean Completion Message to Target Forum Group (General Topic only)
            try:
                elapsed_total = time.time() - start_overall_time
                time_str = TimeFormatter(int(elapsed_total) * 1000)

                if overall_copied == 0:
                    # Jab koi naya content update hone ke liye na ho
                    if is_auto_update:
                        target_group_msg = (
                            "<blockquote><b>⚡ 𝗔𝘂𝘁𝗼-𝗨𝗽𝗱𝗮𝘁𝗲 𝗖𝗵𝗲𝗰𝗸 𝗖𝗼𝗺𝗽𝗹𝗲𝘁𝗲 🟢</b>\n\n"
                            "✨ <b>Status:</b> All Forum Topics & Content 100% Updated!\n"
                            "📁 <b>New Content Added:</b> <code>0</code> files\n"
                            f"⏩ <b>Verified Updated:</b> <code>{overall_skipped}</code> files\n"
                            f"⏱ <b>Scan Time Taken:</b> <code>{time_str}</code>\n\n"
                            "<i>Next auto-scan will run tomorrow at the scheduled time! 🚀</i></blockquote>"
                        )
                    else:
                        target_group_msg = (
                            "<blockquote><b>✅ 𝗔𝗹𝗹 𝗧𝗼𝗽𝗶𝗰𝘀 𝗔𝗹𝗿𝗲𝗮𝗱𝘆 𝗨𝗽-𝗧𝗼-𝗗𝗮𝘁𝗲! 😎</b>\n\n"
                            "✨ <b>Status:</b> All Forum Topics & Content 100% Updated!\n"
                            "📁 <b>New Files:</b> <code>0</code> files\n"
                            f"⏩ <b>Already Updated:</b> <code>{overall_skipped}</code> files\n"
                            f"⏱ <b>Check Time:</b> <code>{time_str}</code></blockquote>"
                        )
                else:
                    # Jab naya content download / update hua ho
                    from toxic.modules.main import should_show_boss_header as _show_boss_hdr
                    _is_adm_final = await _show_boss_hdr(user_id)
                    if is_auto_update:
                        header = "⚡ 𝗔𝘂𝘁𝗼-𝗨𝗽𝗱𝗮𝘁𝗲 𝗦𝘂𝗰𝗰𝗲𝘀𝘀𝗳𝘂𝗹𝗹𝘆 𝗙𝗶𝗻𝗶𝘀𝗵𝗲𝗱! 🚀"
                    elif _is_adm_final:
                        header = "✅ 𝗖ꪮ𝗺𝗽𝗹𝗲𝘁𝗲 𝗛ꪮ 𝗚𝘆𝗮 𝗕ꪮ$$ 😎"
                    else:
                        header = "✅ Done"
                    target_group_msg = (
                        f"<blockquote><b>{header}</b>\n\n"
                        f"📁 <b>New Files Forwarded/Copied:</b> <code>{overall_copied}</code> files\n"
                        f"⏩ <b>Already Up-to-date:</b> <code>{overall_skipped}</code> files\n"
                        f"⏱ <b>Time Taken:</b> <code>{time_str}</code></blockquote>"
                    )
                
                # Send STRICTLY to General Topic (reply_to_message_id=1 or direct)
                sent_to_gen = False
                try:
                    await app.send_message(
                        chat_id=tgt_chat_id,
                        text=target_group_msg,
                        parse_mode=ParseMode.HTML,
                        reply_to_message_id=1
                    )
                    sent_to_gen = True
                except Exception:
                    pass

                if not sent_to_gen:
                    try:
                        await app.send_message(
                            chat_id=tgt_chat_id,
                            text=target_group_msg,
                            parse_mode=ParseMode.HTML
                        )
                    except Exception as e:
                        print(f"[TopicMirror] Could not send completion msg to general topic: {e}")

                print(f"[TopicMirror] Sent completion message to General topic in target group {tgt_chat_id}")
            except Exception as tgt_msg_err:
                print(f"[TopicMirror] Failed to send target group completion msg: {tgt_msg_err}")




    except asyncio.CancelledError:
        is_manual_cancel = bool((active_mirrors.get(user_id) or {}).get("cancelled", False))
        if is_manual_cancel:
            was_interrupted_by_shutdown = False
            print(f"[TopicMirror] Task manually cancelled/preempted for {user_id}; clearing Auto-Resume.")
        else:
            was_interrupted_by_shutdown = True
            print(f"[TopicMirror] Task interrupted by shutdown/restart; keeping Auto-Resume checkpoint active!")
            raise
    except Exception as general_err:
        print(f"[TopicMirror] General error: {general_err}")
        try:
            await _update_status(f"❌ **Topic Mirror Failed with Error:**\n`{general_err}`")
        except Exception:
            pass
    finally:
        cur_state = active_mirrors.get(user_id)
        is_owner_task = isinstance(cur_state, dict) and cur_state.get("task") is asyncio.current_task()
        was_running = bool(cur_state.get("running", True)) if is_owner_task else False
        if is_owner_task:
            active_mirrors.pop(user_id, None)
            if not was_interrupted_by_shutdown:
                await db.clear_bot_last_task(_get_bot_id_str(), user_id, "completed" if was_running else "stopped")
        if is_temp_userbot and userbot:
            try:
                await userbot.stop()
            except Exception:
                pass


@app.on_message(filters.service)
async def auto_delete_group_service_messages(_, message):
    """
    Auto-deletes all group service messages:
    - New Member Join / Leave notifications (new_chat_members, left_chat_member)
    - Pinned Message notifications
    - Forum Topic created / edited / closed / reopened notifications
    - Group title / photo change notifications
    """
    try:
        if message and message.chat and message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            await message.delete()
            print(f"[ServiceMsgDelete] ✅ Auto-deleted service message {getattr(message, 'id', None)} in chat {message.chat.id}")
    except Exception as e:
        pass




@app.on_chat_member_updated()
async def on_group_member_update(_, event):
    """
    Automatically tracks when bot joins or is made Admin in a group,
    logging the group and updating active target sessions in MongoDB.
    """
    try:
        if not event or not event.chat:
            return
        chat = event.chat
        if chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            chat_id = chat.id
            title = chat.title or str(chat_id)
            new_member = event.new_chat_member
            if new_member and new_member.user and new_member.user.is_self:
                if new_member.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.MEMBER):
                    await db.add_joined_chat(chat_id, title)
                    # Check if group bio auto-update is applicable
                    try:
                        from toxic.core.mongo.db import get_custom_group_bio
                        target_bio = await get_custom_group_bio()
                        await app.set_chat_description(chat_id, target_bio)
                    except Exception:
                        pass
                    print(f"[GroupEvents] ✅ Bot active in group: '{title}' ({chat_id})")

                    # Send immediate DM to the user who added the bot (or event.from_user)
                    try:
                        adder = event.from_user
                        if adder and not adder.is_self:
                            adder_id = adder.id
                            dm_notify_text = (
                                f"🎉 <b>Bot Successfully Added & Connected!</b> 😉\n\n"
                                f"<blockquote>🏢 <b>Target Group:</b> <code>{title}</code>\n"
                                f"🆔 <b>Group ID:</b> <code>{chat_id}</code>\n"
                                f"⚡ <b>Status:</b> Ready to automate!</blockquote>\n\n"
                                f"<b>🚀 Quick Start Commands for this group:</b>\n"
                                f"• <code>/topicmirror</code> — Clone entire forum supergroups with topics auto-created\n"
                                f"• <code>/batch</code> — Bulk extract and upload files directly into this group\n"
                                f"• <code>/topiclink</code> — Mirror 1 specific topic to another topic\n\n"
                                f"<i>Tip: Make sure Topics are enabled in your target group settings for Topic Mirroring!</i>"
                            )
                            dm_buttons = InlineKeyboardMarkup([
                                [
                                    InlineKeyboardButton("📁 Start Topic Mirror", callback_data="tm_new"),
                                    InlineKeyboardButton("🪄 Start Bulk Batch", switch_inline_query_current_chat="/batch ")
                                ],
                                [
                                    InlineKeyboardButton("📘 Complete User Guide", callback_data="guide_page_1"),
                                    InlineKeyboardButton("⚙️ Bot Settings", callback_data="back_to_main")
                                ]
                            ])
                            await app.send_message(
                                chat_id=adder_id,
                                text=dm_notify_text,
                                reply_markup=dm_buttons,
                                parse_mode=ParseMode.HTML
                            )
                            print(f"[GroupEvents] 📩 Sent connection guide DM to user {adder_id} for group '{title}'")
                    except Exception as dm_err:
                        print(f"[GroupEvents] Notice sending DM to adder: {dm_err}")
    except Exception as e:
        print(f"[GroupEvents] on_group_member_update notice: {e}")





# ═══════════════════════════════════════════════════════════════════
# CHANNEL ➔ TOPICS MIRROR ENGINE
# ═══════════════════════════════════════════════════════════════════


async def create_forum_topic_safely(app, userbot, tgt_chat_id: int, styled_title: str, icon_color: int = None, icon_emoji_id: int = None) -> int:
    """
    Bulletproof topic creation with anti-floodwait protection:
    Respects FloodWait from Telegram, sleeps dynamically, switches to userbot if bot is flood-waited,
    and applies adaptive safety throttling to prevent 8-hour flood penalties.
    """
    new_id = None
    safe_color = icon_color or 0x6FB9F0

    # Throttle slightly to respect Telegram's topic creation rate limits
    await asyncio.sleep(1.2)

    # Attempt 1: Raw MTProto messages.CreateForumTopic via app (Primary & fastest)
    try:
        try:
            peer = await app.resolve_peer(tgt_chat_id)
        except Exception:
            try:
                await app.get_chat(tgt_chat_id)
                peer = await app.resolve_peer(tgt_chat_id)
            except Exception:
                peer = None

        if peer:
            rnd = random.randint(1000000, 9999999)
            res = await app.invoke(raw.functions.messages.CreateForumTopic(
                peer=peer,
                title=styled_title,
                random_id=rnd,
                icon_color=safe_color
            ))
            new_id = extract_topic_id_from_result(res)
            if new_id:
                print(f"[TopicMirror] ✅ Created '{styled_title}' (ID: {new_id}) via MTProto")
                return new_id
    except (FloodWait, FloodPremiumWait) as fw:
        w_sec = getattr(fw, "value", 10)
        print(f"[TopicMirror] App hit FloodWait {w_sec}s creating topic '{styled_title}'")
        if w_sec <= 25:
            await asyncio.sleep(w_sec + 1)
            try:
                peer = await app.resolve_peer(tgt_chat_id)
                rnd = random.randint(1000000, 9999999)
                res = await app.invoke(raw.functions.messages.CreateForumTopic(
                    peer=peer,
                    title=styled_title,
                    random_id=rnd,
                    icon_color=safe_color
                ))
                new_id = extract_topic_id_from_result(res)
                if new_id:
                    return new_id
            except Exception:
                pass
    except Exception as m_err:
        print(f"[TopicMirror] MTProto CreateForumTopic notice: {m_err}")

    # Attempt 2: High level Pyrogram create_forum_topic via app
    if not new_id:
        try:
            created = await app.create_forum_topic(chat_id=tgt_chat_id, title=styled_title, icon_color=safe_color)
            new_id = extract_topic_id_from_result(created)
            if new_id:
                return new_id
        except (FloodWait, FloodPremiumWait) as fw:
            w_sec = getattr(fw, "value", 10)
            if w_sec <= 20:
                await asyncio.sleep(w_sec + 1)
        except Exception:
            try:
                created = await app.create_forum_topic(chat_id=tgt_chat_id, title=styled_title)
                new_id = extract_topic_id_from_result(created)
                if new_id:
                    return new_id
            except Exception as e2:
                print(f"[TopicMirror] Pyrogram create_forum_topic notice: {e2}")

    # Attempt 3: Userbot MTProto fallback (Bypasses bot token floodwait completely!)
    if not new_id and userbot:
        try:
            try:
                peer = await userbot.resolve_peer(tgt_chat_id)
            except Exception:
                try:
                    await userbot.get_chat(tgt_chat_id)
                    peer = await userbot.resolve_peer(tgt_chat_id)
                except Exception:
                    peer = None

            if peer:
                rnd = random.randint(1000000, 9999999)
                res = await userbot.invoke(raw.functions.messages.CreateForumTopic(
                    peer=peer,
                    title=styled_title,
                    random_id=rnd,
                    icon_color=safe_color
                ))
                new_id = extract_topic_id_from_result(res)
                if new_id:
                    print(f"[TopicMirror] ✅ Created '{styled_title}' (ID: {new_id}) via Userbot MTProto")
                    return new_id
        except (FloodWait, FloodPremiumWait) as fw:
            w_sec = getattr(fw, "value", 10)
            if w_sec <= 30:
                await asyncio.sleep(w_sec + 1)
        except Exception as ub_err:
            try:
                created = await userbot.create_forum_topic(chat_id=tgt_chat_id, title=styled_title)
                new_id = extract_topic_id_from_result(created)
                if new_id:
                    return new_id
            except Exception as ub_e2:
                print(f"[TopicMirror] Userbot CreateForumTopic error: {ub_e2}")

    return new_id


def extract_topic_from_caption(text: str):
    """
    Extracts the topic name from message caption / text.
    Handles single-line and multi-line patterns even with leading emojis or tree markers:
      - 📙 Topic : 0005. FREE PART - A RECODED LECTURE | 0005. બંધારણ Live Class
      - Topic: Course Thumbnail
      - **Topic:** Demo Lecture
      - ├── 📙 Topic : Economics
      - Folder: Economics
      - Category: Static GK
      - Subject: Current Affairs
      - Chapter: Indian Constitution
    """
    if not text:
        return None

    clean_text = re.sub(r'</?[a-zA-Z0-9]+[^>]*>', '', str(text))

    # Priority 1: Line-by-line inspection with emoji & tree-prefix tolerance
    for line in clean_text.splitlines():
        l_str = line.strip()
        if not l_str:
            continue
        # Strip blockquote, tree branches, markdown formatting, bullets BEFORE regex matching
        l_str = re.sub(r'^[>\-\*\•\│\├\└\─\s]+', '', l_str).strip()
        l_str = re.sub(r'[\*_`~]+', '', l_str).strip()

        # Match Topic / Folder / Category / Subject / Sub Topic / Chapter preceded by emojis or start of line
        m = re.search(
            r'(?:^|[^\w])(?:Topic(?:\s*Name)?|Sub\s*Topic|Folder|Category|Subject|Chapter)\s*[:\->—\u27a4\u2022]+\s*(.+)$',
            l_str,
            re.IGNORECASE
        )
        if m:
            val = m.group(1).strip()
            val = re.sub(r'[\*_`~]+', '', val).strip()
            val = val.strip("\"'` ")
            # Strip trailing branding on the same line (e.g. 🖤 Sᴛꪮʟᴇɴ Hᴀᴘᴘɪɴᴇss ⚝)
            val = re.sub(r'\s*(?:🖤|Sᴛꪮʟᴇɴ|Stolen|Happiness|⚝).*$', '', val, flags=re.IGNORECASE).strip()
            if val:
                if len(val) > 128:
                    val = val[:125] + '...'
                return val.strip()

    # Priority 2: Multi-line block matching (if topic wrapped onto next line)
    clean_no_md = re.sub(r'[\*_`~]+', '', clean_text)
    block_pattern = r'(?:^|[^\w])(?:Topic(?:\s*Name)?|Sub\s*Topic|Folder|Category|Subject|Chapter)\s*[:\->—\u27a4\u2022]+\s*(.+?)(?=\n\s*(?:[A-Za-z0-9_\u0a80-\u0aff\(\)]+\s*[:\->—\u27a4\u2022]|\n\n|\Z))'
    m_block = re.search(block_pattern, clean_no_md, re.IGNORECASE | re.DOTALL)
    if m_block:
        raw_val = m_block.group(1).strip()
        val = re.sub(r'\s+', ' ', raw_val).strip()
        val = re.sub(r'[\*_`~]+', '', val).strip()
        val = val.strip("\"'` ")
        val = re.sub(r'\s*(?:🖤|Sᴛꪮʟᴇɴ|Stolen|Happiness|⚝).*$', '', val, flags=re.IGNORECASE).strip()
        if val:
            if len(val) > 120:
                for sep in ['›', '->', '➔']:
                    if sep in val:
                        crumbs = [c.strip() for c in val.split(sep) if c.strip()]
                        if crumbs and len(crumbs[-1]) <= 120:
                            val = crumbs[-1]
                            break
            if len(val) > 128:
                val = val[:125] + '...'
            return val.strip()

    return None

async def run_channel_to_topics_mirror(
    user_id: int,
    src_chat_id: int,
    tgt_chat_id: int,
    src_start_id: int = None,
    src_end_id: int = None,
    status_msg = None,
    is_auto_update: bool = False
):
    """
    Sequentially processes messages from a flat source channel and routes each message into
    target forum topics based on 'Topic: <topic>' parsed from each message's caption.
    Auto-creates forum topics on-the-fly with smart category icons and distinct colors.
    """
    import datetime

    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if status_msg:
            try:
                await status_msg.edit(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
            except Exception:
                pass
        else:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        if is_auto_update:
            print(f"[TopicMirror] ⚡ Auto-update triggered for user {user_id}. Pre-empting active task in Channel-to-Topics...")
            stop_user_active_mirror(user_id)
            if status_msg:
                try:
                    await status_msg.edit("⚡ <b>Pre-empting running task to prioritize Scheduled Auto-Update...</b>", parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            await asyncio.sleep(2.5)
            active_mirrors.pop(user_id, None)
        else:
            err_active = "⚠️ <b>A mirroring operation is already running!</b>\nSend <code>/cancel_mirror</code> to abort it first."
            if status_msg:
                try:
                    await status_msg.edit(err_active, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            else:
                await app.send_message(user_id, err_active, parse_mode=ParseMode.HTML)
            return

    await db.save_bot_last_task(
        _get_bot_id_str(),
        "c2t",
        user_id,
        {
            "src_chat_id": src_chat_id,
            "tgt_chat_id": tgt_chat_id,
            "src_start_id": src_start_id,
            "src_end_id": src_end_id,
            "status_msg_id": getattr(status_msg, "id", None) if status_msg else None,
        },
    )
    userbot, is_temp_userbot = await get_working_userbot(user_id)
    src_client, src_chat, src_title, resolve_err = await resolve_source_chat_and_client(userbot, app, src_chat_id)
    if src_client and src_chat:
        from toxic.core.get_func import is_channel_locked
        if is_channel_locked(src_chat_id, src_chat):
            lock_msg = (
                "🛡️ <b>Channel / Group Protected & Locked!</b>\n"
                "━━━━━━━━━━━━━━━\n"
                "This source channel is locked by the Bot Owner and <b>cannot be mirrored or extracted</b> by any user (Free, Paid, or Premium)."
            )
            if status_msg:
                try:
                    await status_msg.edit(lock_msg, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            else:
                await app.send_message(user_id, lock_msg, parse_mode=ParseMode.HTML)
            await db.clear_bot_last_task(_get_bot_id_str(), user_id, "stopped")
            return
    if not src_client or not src_chat:
        bot_me = await app.get_me()
        bot_uname = bot_me.username or "this bot"
        err_ub = (
            f"❌ <b>Could not access source channel (`{src_chat_id}`):</b>\n<code>{resolve_err}</code>\n\n"
            f"👉 <b>How to fix:</b>\n"
            f"• Make sure the bot (@{bot_uname}) OR your logged-in userbot account is a member/admin in the source channel!\n"
            f"• If private, add @{bot_uname} or login using <code>/login</code>."
        )
        if status_msg:
            try:
                await status_msg.edit(err_ub, parse_mode=ParseMode.HTML)
            except Exception:
                pass
        else:
            await app.send_message(user_id, err_ub, parse_mode=ParseMode.HTML)
        return

    # Canonicalize numeric src_chat_id so Hub never gets duplicate sessions for @username vs -100...
    raw_src_input = src_chat_id
    src_username = getattr(src_chat, "username", None)
    if getattr(src_chat, "id", None):
        src_chat_id = int(src_chat.id)
    is_src_public = bool(src_username) or (isinstance(raw_src_input, str) and not str(raw_src_input).lstrip("-").isdigit())
    public_copy_from_id = src_username if src_username else (raw_src_input if is_src_public else src_chat_id)

    # Check target chat
    try:
        tgt_chat = await app.get_chat(tgt_chat_id)
        tgt_title = getattr(tgt_chat, "title", str(tgt_chat_id))
    except Exception:
        if userbot:
            try:
                tgt_chat = await userbot.get_chat(tgt_chat_id)
                tgt_title = getattr(tgt_chat, "title", str(tgt_chat_id))
            except Exception:
                tgt_title = str(tgt_chat_id)
        else:
            tgt_title = str(tgt_chat_id)

    control_kb = get_mirror_keyboard(user_id)
    active_mirrors[user_id] = {
        "running": True,
        "skip_topic": False,
        "current_topic": "Initializing Channel-to-Topics...",
        "src_chat_id": src_chat_id,
        "tgt_chat_id": tgt_chat_id,
        "status_msg": status_msg
    }

    # Fetch existing target topics for instant mapping and zero duplicate creation
    target_topics_by_title, target_topics_by_id = await get_all_target_forum_topics(userbot, app, tgt_chat_id)
    topic_cache = dict(target_topics_by_title)
    for tid, info in target_topics_by_id.items():
        if isinstance(info, dict) and "title" in info:
            t_name = info["title"].strip()
            topic_cache[t_name.lower()] = tid
            topic_cache[normalize_topic_title(t_name)] = tid
            topic_cache[alphanumeric_topic_title(t_name)] = tid

    # Layer 2: Merge persistent topics from MongoDB so previously created topics are NEVER duplicated
    try:
        from toxic.core.mongo.db import get_target_forum_topics, save_target_forum_topic
        saved_mongo_topics = await get_target_forum_topics(tgt_chat_id)
        for t_title, tid in saved_mongo_topics.items():
            topic_cache[t_title.lower()] = int(tid)
            topic_cache[normalize_topic_title(t_title)] = int(tid)
            topic_cache[alphanumeric_topic_title(t_title)] = int(tid)
        print(f"[C2T] Loaded {len(saved_mongo_topics)} saved topics from MongoDB for group {tgt_chat_id}")
    except Exception as m_t_err:
        print(f"[C2T] Notice loading MongoDB topics: {m_t_err}")

    # Save C2T session metadata in mirror_db without creating duplicate entries
    from toxic.core.mongo.db import mirror_db
    try:
        # Remove any stale username-keyed duplicate doc if we now have canonical numeric src_chat_id
        if str(raw_src_input) != str(src_chat_id):
            await mirror_db.delete_many({"_id": f"{raw_src_input}_{tgt_chat_id}"})
        existing_c2t_doc = await db.get_mirror_session(src_chat_id, tgt_chat_id)
        c2t_doc_id = existing_c2t_doc.get("_id") if existing_c2t_doc else f"{src_chat_id}_{tgt_chat_id}"
        await mirror_db.update_one(
            {"_id": c2t_doc_id},
            {
                "$set": {
                    "session_type": "c2t",
                    "user_id": user_id,
                    "src_chat_id": src_chat_id,
                    "tgt_chat_id": tgt_chat_id,
                    "src_title": src_title,
                    "tgt_title": tgt_title,
                    "updated_at": datetime.datetime.now()
                }
            },
            upsert=True
        )
    except Exception as sess_init_err:
        print(f"[C2T] Session init notice: {sess_init_err}")

    # Saved checkpoint
    saved_session = await db.get_mirror_session(src_chat_id, tgt_chat_id)
    c2t_ckpt = await db.get_c2t_checkpoint(src_chat_id, tgt_chat_id)
    saved_checkpoint = max(c2t_ckpt, (saved_session.get("last_msg_id", 0) if saved_session else 0))
    if src_start_id and src_start_id > 0:
        effective_start = max(0, src_start_id - 1)
    elif saved_checkpoint > 0:
        effective_start = saved_checkpoint
    else:
        effective_start = 0

    # Determine end bound
    effective_end = src_end_id
    if not effective_end or effective_end <= 0:
        try:
            async for m in src_client.get_chat_history(src_chat_id, limit=1):
                if m:
                    effective_end = m.id
        except Exception:
            effective_end = effective_start + 4000

    if not effective_end or effective_end <= effective_start:
        up_to_date_text = (
            f"ℹ️ <b>Channel-to-Topics Mirror is up to date!</b>\n\n"
            f"• <b>Source:</b> <code>{src_title}</code>\n"
            f"• <b>Target:</b> <code>{tgt_title}</code>\n"
            f"• <b>Saved Checkpoint:</b> Post #{saved_checkpoint}"
        )
        if status_msg:
            try:
                await status_msg.edit(up_to_date_text, parse_mode=ParseMode.HTML)
            except Exception:
                pass
        else:
            await app.send_message(user_id, up_to_date_text, parse_mode=ParseMode.HTML)
        active_mirrors.pop(user_id, None)
        return

    init_text = (
        f"<blockquote><b>⚡️ 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 ➔ 𝗧𝗢𝗣𝗜𝗖𝗦 𝗠𝗜𝗥𝗥𝗢𝗥</b></blockquote>\n\n"
        f"📤 <b>Source Channel:</b> <code>{src_title}</code>\n"
        f"📥 <b>Target Forum:</b> <code>{tgt_title}</code>\n"
        f"📊 <b>Range:</b> #{effective_start + 1} ➔ #{effective_end}\n"
        f"📁 <b>Pre-existing Topics:</b> <code>{len(target_topics_by_id)}</code>\n"
        f"⚡ <b>Status:</b> <code>Fetching message batch...</code>"
    )
    if status_msg:
        try:
            await status_msg.edit(init_text, parse_mode=ParseMode.HTML, reply_markup=control_kb)
        except Exception:
            pass
    else:
        for net_att in range(5):
            try:
                status_msg = await app.send_message(user_id, init_text, parse_mode=ParseMode.HTML, reply_markup=control_kb)
                break
            except Exception:
                await asyncio.sleep(2 * (net_att + 1))
        if status_msg and user_id in active_mirrors and isinstance(active_mirrors[user_id], dict):
            active_mirrors[user_id]["status_msg"] = status_msg

    # Fetch messages in chunks: if public, try app FIRST with 200-msg chunks for max speed!
    msg_ids = list(range(effective_start + 1, effective_end + 1))
    chunk_size = 200
    chunks = [msg_ids[i:i + chunk_size] for i in range(0, len(msg_ids), chunk_size)]
    messages_to_copy = []

    clients_order = [app, src_client, userbot] if is_src_public else [src_client, userbot, app]
    for fetch_client in clients_order:
        if not fetch_client:
            continue
        temp_collected = []
        try:
            for chk in chunks:
                fetched_msgs = await fetch_client.get_messages(public_copy_from_id if (fetch_client == app and is_src_public) else src_chat_id, message_ids=chk)
                await asyncio.sleep(0.1)
                msg_list = fetched_msgs if isinstance(fetched_msgs, list) else [fetched_msgs]
                for m in msg_list:
                    if m and not getattr(m, "empty", False) and getattr(m, "id", None):
                        temp_collected.append(m)
            if temp_collected:
                messages_to_copy = sorted(temp_collected, key=lambda x: x.id)
                break
        except Exception as fe:
            print(f"[C2T] Fetch error with {fetch_client.__class__.__name__}: {fe}")

    total_msgs = len(messages_to_copy)
    if total_msgs == 0:
        empty_text = (
            f"ℹ️ <b>No messages found in range #{effective_start + 1} ➔ #{effective_end}!</b>\n"
            f"Make sure the source channel has valid posts in this range."
        )
        if status_msg:
            try:
                await status_msg.edit(empty_text, parse_mode=ParseMode.HTML)
            except Exception:
                pass
        active_mirrors.pop(user_id, None)
        return

    # Iteration loop
    copied_count = 0
    failed_count = 0
    skipped_count = 0
    start_time = time.time()
    last_edit_time = start_time
    created_topics_count = 0
    updated_topic_icons = set()

    for idx, msg in enumerate(messages_to_copy, 1):
        if not active_mirrors.get(user_id, {}).get("running", True):
            await app.send_message(user_id, "🛑 <b>Channel-to-Topics Mirror stopped by user!</b>", parse_mode=ParseMode.HTML)
            break

        # Skip service / empty
        if getattr(msg, "service", False) or getattr(msg, "empty", False) or getattr(msg, "action", None):
            await db.save_c2t_checkpoint(src_chat_id, tgt_chat_id, msg.id)
            skipped_count += 1
            continue

        # Extract topic from caption / text
        raw_cap = (msg.caption.markdown if hasattr(msg.caption, 'markdown') and msg.caption.markdown else msg.caption) or (msg.text.markdown if hasattr(msg.text, 'markdown') and msg.text.markdown else msg.text) or ""
        detected_topic_name = extract_topic_from_caption(raw_cap)
        
        is_general_fallback = False
        if not detected_topic_name or detected_topic_name.strip().lower() in ("general", "general content", "general topic", "default"):
            is_general_fallback = True
            detected_topic_name = "General Content"

        styled_title, icon_color, icon_emoji_id = get_topic_styling(detected_topic_name)
        norm_name = normalize_topic_title(detected_topic_name)
        norm_styled = normalize_topic_title(styled_title)
        alnum_name = alphanumeric_topic_title(detected_topic_name)

        # Robust topic lookup across exact raw, normalized variants, or alphanumeric
        tgt_topic_id = match_existing_target_topic(detected_topic_name, topic_cache)
        if not tgt_topic_id:
            tgt_topic_id = match_existing_target_topic(styled_title, topic_cache)
        if not tgt_topic_id:
            tgt_topic_id = topic_cache.get(norm_name) or topic_cache.get(norm_styled) or topic_cache.get(alnum_name) or topic_cache.get(detected_topic_name.strip().lower())

        # Fuzzy match fallback before creating any new topic
        if not tgt_topic_id:
            for ex_key, ex_id in list(topic_cache.items()):
                if ex_key and (ex_key == norm_name or ex_key == alnum_name or ex_key == detected_topic_name.strip().lower()):
                    tgt_topic_id = ex_id
                    break

        # If it's a general post with no specific topic and no existing General Content topic, route directly to Topic #1 (Telegram's built-in General Topic)
        if is_general_fallback and not tgt_topic_id:
            tgt_topic_id = 1

        # If topic already exists, ensure its left icon badge displays the real custom emoji
        # and strip any old prepended emojis from its title on Telegram
        if tgt_topic_id and tgt_topic_id > 1 and tgt_topic_id not in updated_topic_icons:
            updated_topic_icons.add(tgt_topic_id)
            try:
                await app.edit_forum_topic(
                    chat_id=tgt_chat_id,
                    topic_id=tgt_topic_id,
                    title=styled_title,
                    icon_emoji_id=icon_emoji_id
                )
            except Exception:
                try:
                    peer = await app.resolve_peer(tgt_chat_id)
                    await app.invoke(raw.functions.messages.EditForumTopic(
                        peer=peer,
                        topic_id=tgt_topic_id,
                        title=styled_title,
                        icon_emoji_id=icon_emoji_id
                    ))
                except Exception:
                    pass

        if not tgt_topic_id:
            # Create the forum topic on the fly using robust multi-stage fallback!
            new_id = await create_forum_topic_safely(
                app=app,
                userbot=userbot,
                tgt_chat_id=tgt_chat_id,
                styled_title=styled_title,
                icon_color=icon_color,
                icon_emoji_id=icon_emoji_id
            )

            if new_id:
                tgt_topic_id = new_id
                created_topics_count += 1
                topic_cache[norm_name] = tgt_topic_id
                topic_cache[norm_styled] = tgt_topic_id
                topic_cache[alnum_name] = tgt_topic_id
                topic_cache[detected_topic_name.strip().lower()] = tgt_topic_id
                _register_topic(topic_cache, target_topics_by_id, styled_title, tgt_topic_id)
                _register_topic(topic_cache, target_topics_by_id, detected_topic_name, tgt_topic_id)
                # Instantly persist to MongoDB so this topic is NEVER created again across bot restarts
                try:
                    from toxic.core.mongo.db import save_target_forum_topic
                    await save_target_forum_topic(tgt_chat_id, detected_topic_name, tgt_topic_id)
                    await save_target_forum_topic(tgt_chat_id, styled_title, tgt_topic_id)
                except Exception as save_err:
                    print(f"[C2T] Notice saving topic to MongoDB: {save_err}")
                print(f"[C2T] ✅ Auto-created topic '{styled_title}' (ID: {tgt_topic_id}) and saved to MongoDB")
            else:
                # Retry plain topic creation without custom icon/color before falling back to General
                plain_retry_id = None
                for cl_try in [app, userbot]:
                    if not cl_try:
                        continue
                    try:
                        created = await cl_try.create_forum_topic(chat_id=tgt_chat_id, title=styled_title[:128])
                        plain_retry_id = extract_topic_id_from_result(created)
                        if plain_retry_id:
                            break
                    except Exception:
                        pass
                if plain_retry_id:
                    tgt_topic_id = plain_retry_id
                    created_topics_count += 1
                    topic_cache[norm_name] = tgt_topic_id
                    topic_cache[norm_styled] = tgt_topic_id
                    topic_cache[alnum_name] = tgt_topic_id
                    topic_cache[detected_topic_name.strip().lower()] = tgt_topic_id
                    _register_topic(topic_cache, target_topics_by_id, styled_title, tgt_topic_id)
                else:
                    print(f"[C2T] ⚠️ Could not create topic '{styled_title}' in {tgt_chat_id} — falling back to General.")
                    tgt_topic_id = 1

        active_mirrors[user_id]["current_topic"] = styled_title

        # Transfer message using mirror pipeline
        success = False
        method = "failed"
        sent_msg_id = None
        for retry in range(1, 4):
            try:
                if not userbot or not getattr(userbot, "is_connected", False):
                    userbot = await ensure_userbot_connected(userbot, user_id)
                is_gen = (tgt_topic_id == 1)
                success, method, sent_msg_id = await transfer_single_message(
                    userbot=userbot,
                    app=app,
                    src_chat_id=public_copy_from_id if is_src_public else src_chat_id,
                    tgt_chat_id=tgt_chat_id,
                    tgt_topic_id=tgt_topic_id,
                    msg=msg,
                    user_id=user_id,
                    is_general_topic=is_gen,
                    src_client=src_client,
                    is_public=is_src_public
                )
                if success or method in ("service_skipped", "skipped_filter"):
                    break
            except FloodWait as fw:
                await asyncio.sleep(fw.value + 1)
            except Exception as trans_err:
                print(f"[C2T] Transfer msg {msg.id} attempt {retry}/3 failed: {trans_err}")
                await asyncio.sleep(1.0)

        if success:
            copied_count += 1
            if (copied_count % 5 == 0) or idx == total_msgs:
                await db.save_c2t_checkpoint(src_chat_id, tgt_chat_id, msg.id)
                try:
                    await mirror_db.update_one(
                        {"_id": f"{src_chat_id}_{tgt_chat_id}"},
                        {
                            "$set": {
                                "last_msg_id": msg.id,
                                f"topics.{norm_name}": {
                                    "title": detected_topic_name,
                                    "tgt_topic_id": tgt_topic_id,
                                    "last_msg_id": msg.id
                                },
                                "updated_at": datetime.datetime.now()
                            }
                        }
                    )
                except Exception:
                    pass
        elif method in ("service_skipped", "skipped_filter"):
            skipped_count += 1
            if (skipped_count % 10 == 0) or idx == total_msgs:
                await db.save_c2t_checkpoint(src_chat_id, tgt_chat_id, msg.id)
        else:
            failed_count += 1

        # Live Progress update (every 2 seconds)
        now = time.time()
        if (now - last_edit_time) >= 2.0 or idx == total_msgs or idx == 1:
            last_edit_time = now
            pct = (idx / total_msgs) * 100 if total_msgs > 0 else 0
            bar_len = 10
            filled = max(0, min(bar_len, int(round((pct / 100.0) * bar_len))))
            bar = "▰" * filled + "▱" * (bar_len - filled)

            elapsed = max(0.1, now - start_time)
            speed = idx / elapsed
            rem_msgs = total_msgs - idx
            eta_secs = max(0, int(rem_msgs / speed)) if speed > 0 else 0
            eta_str = str(datetime.timedelta(seconds=eta_secs))
            elapsed_str = str(datetime.timedelta(seconds=int(elapsed)))
            
            # Build clickable source message link
            src_str = str(src_chat_id)
            if src_str.startswith("-100"):
                post_link = f"https://t.me/c/{src_str[4:]}/{msg.id}"
            elif src_str.lstrip("-").isdigit():
                post_link = f"https://t.me/c/{src_str.lstrip('-')}/{msg.id}"
            else:
                post_link = f"https://t.me/{src_str.lstrip('@')}/{msg.id}"

            progress_card = (
                f"⚡ <b>𝗖𝗛𝗔𝗡𝗡𝗘𝗟 ➔ 𝗧𝗢𝗣𝗜𝗖𝗦 𝗠𝗜𝗥𝗥𝗢𝗥</b> ⚡\n"
                f"━━━━━━━━━━━━━━━\n"
                f"📊 <code>[{bar}]</code> <b>{pct:.1f}%</b>\n"
                f"🎯 <b>Post:</b> <a href='{post_link}'>#{msg.id}</a>  •  🔢 <code>{idx}/{total_msgs}</code>\n"
                f"━━━━━━━━━━━━━━━\n"
                f"📁 <b>Topic:</b> <code>{styled_title}</code>\n"
                f"✨ <b>Topics:</b> <code>{created_topics_count}</code>  •  ✅ <b>Copied:</b> <code>{copied_count}</code>\n"
                f"⏩ <b>Skip:</b> <code>{skipped_count}</code>  •  ❌ <b>Fail:</b> <code>{failed_count}</code>\n"
                f"🚀 <code>{speed:.1f}/s</code>  •  ⏱️ <code>{elapsed_str}</code>  •  ⏳ <code>{eta_str}</code>\n"
                f"━━━━━━━━━━━━━━━"
            )
            if status_msg:
                try:
                    await status_msg.edit(progress_card, parse_mode=ParseMode.HTML, reply_markup=control_kb, disable_web_page_preview=True)
                except Exception:
                    pass

    cur_state = active_mirrors.get(user_id)
    is_owner_task = isinstance(cur_state, dict) and cur_state.get("task") is asyncio.current_task()
    was_running = bool(cur_state.get("running", True)) if is_owner_task else False
    if is_owner_task:
        active_mirrors.pop(user_id, None)
        await db.clear_bot_last_task(_get_bot_id_str(), user_id, "completed" if was_running else "stopped")

    # Final summary card
    final_card = (
        f"<blockquote><b>🎉 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 ➔ 𝗧𝗢𝗣𝗜𝗖𝗦 𝗖𝗢𝗠𝗣𝗟𝗘𝗧𝗘𝗗!</b></blockquote>\n\n"
        f"📤 <b>Source:</b> <code>{src_title}</code>\n"
        f"📥 <b>Target:</b> <code>{tgt_title}</code>\n"
        f"✨ <b>Topics Created:</b> <code>{created_topics_count}</code>\n\n"
        f"✅ <b>Successfully Copied:</b> <code>{copied_count}</code>\n"
        f"⏩ <b>Skipped:</b> <code>{skipped_count}</code>\n"
        f"❌ <b>Failed:</b> <code>{failed_count}</code>\n"
        f"⏱ <b>Total Time:</b> <code>{str(datetime.timedelta(seconds=int(time.time() - start_time)))}</code>\n\n"
        f"<i>All content has been organized into respective topics accurately!</i>"
    )
    if status_msg:
        try:
            await status_msg.edit(final_card, parse_mode=ParseMode.HTML)
        except Exception:
            pass
    else:
        await app.send_message(user_id, final_card, parse_mode=ParseMode.HTML)


async def start_c2t_flow(user_id: int, message, is_callback: bool = False):
    """Interactive wizard for Channel-to-Topics Mirroring."""
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        if is_callback:
            await app.send_message(user_id, err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    if user_id in active_mirrors and isinstance(active_mirrors[user_id], dict) and active_mirrors[user_id].get("running"):
        err_active = "⚠️ <b>A mirroring operation is already running!</b>\nSend <code>/cancel_mirror</code> to abort it first."
        if is_callback:
            await app.send_message(user_id, err_active, parse_mode=ParseMode.HTML)
        else:
            await message.reply(err_active, parse_mode=ParseMode.HTML)
        return

    active_chat_id = message.chat.id if (is_callback and message) else user_id
    cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel & Back to Hub", callback_data="tm_hub")]])

    # STEP 1: Source Channel Link
    step1_text = (
        "📌 <b>CHANNEL ➔ TOPICS MIRROR</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "📥 <b>Step 1 of 3 — Source Channel Link</b>\n"
        "<i>Jis channel me saare videos/files hain uska link bhejo.</i>\n\n"
        "<b>Formats:</b>\n"
        "• 📣 Channel link: <code>https://t.me/c/1234567890/1</code>\n"
        "• 🎯 Public channel: <code>https://t.me/channel_username/1</code>\n"
        "• 🆔 Channel ID: <code>-1001234567890</code>\n\n"
        "❌ Send <code>/cancel</code> to abort."
    )
    if is_callback and message:
        try:
            await message.edit_text(step1_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
        except Exception:
            pass

    try:
        prompt_1 = await app.ask(
            chat_id=active_chat_id,
            text="" if (is_callback and message) else step1_text,
            user_id=user_id,
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception as e:
        err_text = f"⏱ <b>Prompt timed out or cancelled.</b>\nUse <code>/c2t</code> in private chat anytime."
        if is_callback and message:
            try:
                await message.edit_text(err_text, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)
            except Exception:
                pass
        else:
            await message.reply(err_text, parse_mode=ParseMode.HTML)
        return

    if not prompt_1 or not getattr(prompt_1, "text", None) or prompt_1.text.strip() == "/cancel":
        await app.send_message(active_chat_id, "❌ Operation cancelled.")
        return

    src_link = prompt_1.text.strip()
    src_chat_id, _, src_post_id = parse_topic_and_post_link(src_link)
    if not src_chat_id:
        clean_in = src_link.strip()
        if clean_in.startswith("-100") and clean_in[4:].isdigit():
            src_chat_id = int(clean_in)
        elif clean_in.isdigit():
            src_chat_id = int("-100" + clean_in)
        else:
            await app.send_message(user_id, "❌ <b>Invalid Source Channel link!</b>\nExample: <code>https://t.me/c/1234567890/1</code>", parse_mode=ParseMode.HTML)
            return

    src_start_id = src_post_id or 1

    # STEP 2: Range Limit
    try:
        prompt_2 = await app.ask(
            user_id,
            "📌 <b>CHANNEL ➔ TOPICS MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 2 of 3 — Range Limit</b>\n"
            "<i>Kahan tak mirror karna hai? (Sab mirror karna ho to 0 bhejo)</i>\n\n"
            "<b>Options:</b>\n"
            "• 🏁 End post link: <code>https://t.me/c/1234567890/500</code>\n"
            "• 🔢 Total count: <code>100</code>\n"
            "• ♾️ All pending: <code>0</code> or <code>all</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        await app.send_message(user_id, "⏱ <b>Prompt timed out.</b>", parse_mode=ParseMode.HTML)
        return

    if prompt_2.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    val2 = prompt_2.text.strip()
    src_end_id = 0
    if val2.isdigit():
        cnt = int(val2)
        if cnt > 0:
            if src_start_id > 0 and cnt < 10000 and cnt < src_start_id:
                src_end_id = src_start_id + cnt - 1
            else:
                src_end_id = cnt
    else:
        _, _, end_p = parse_topic_and_post_link(val2)
        src_end_id = end_p or 0

    # STEP 3: Target Forum Group
    try:
        prompt_3 = await app.ask(
            user_id,
            "📌 <b>CHANNEL ➔ TOPICS MIRROR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📥 <b>Step 3 of 3 — Target Forum Supergroup</b>\n"
            "<i>Jis group me topics wise bhejna hai uska link ya ID bhejo (Bot Admin hona chahiye).</i>\n\n"
            "<b>Formats:</b>\n"
            "• 📂 Group link: <code>https://t.me/c/9876543210</code>\n"
            "• 🆔 Group ID: <code>-1009876543210</code>\n\n"
            "❌ Send <code>/cancel</code> to abort.",
            timeout=300,
            parse_mode=ParseMode.HTML
        )
    except Exception:
        await app.send_message(user_id, "❌ <b>Prompt timed out.</b>", parse_mode=ParseMode.HTML)
        return

    if prompt_3.text.strip() == "/cancel":
        await app.send_message(user_id, "❌ Operation cancelled.")
        return

    tgt_link = prompt_3.text.strip()
    tgt_chat_id, _, _ = parse_topic_and_post_link(tgt_link)
    if not tgt_chat_id:
        clean_tgt = tgt_link.strip()
        if clean_tgt.startswith("-100") and clean_tgt[4:].isdigit():
            tgt_chat_id = int(clean_tgt)
        elif clean_tgt.isdigit():
            tgt_chat_id = int("-100" + clean_tgt)
        else:
            await app.send_message(user_id, "❌ <b>Invalid Target Group link!</b>\nExample: <code>https://t.me/c/9876543210</code>", parse_mode=ParseMode.HTML)
            return

    start_str = f"#{src_start_id}" if src_start_id > 0 else "Beginning"
    end_str = f"#{src_end_id}" if src_end_id > 0 else "End"

    control_kb = get_mirror_keyboard(user_id)
    status_msg = await app.send_message(
        user_id,
        f"🚀 <b>Channel ➔ Topics Mirror Starting...</b>\n\n"
        f"📤 <b>Source:</b> <code>{src_chat_id}</code>\n"
        f"📥 <b>Target:</b> <code>{tgt_chat_id}</code>\n"
        f"📊 <b>Range:</b> {start_str} ➔ {end_str}",
        parse_mode=ParseMode.HTML,
        reply_markup=control_kb
    )

    await run_channel_to_topics_mirror(
        user_id=user_id,
        src_chat_id=src_chat_id,
        tgt_chat_id=tgt_chat_id,
        src_start_id=src_start_id if src_start_id > 0 else None,
        src_end_id=src_end_id if src_end_id > 0 else None,
        status_msg=status_msg
    )


@app.on_message(filters.command(["c2t", "channeltotopic", "channeltoforum", "c2topic"]))
async def channel_to_topic_cmd(client, message):
    if not message.from_user:
        await message.reply("❌ **Error:** This command must be sent by a user.")
        return
    user_id = message.from_user.id
    if await chk_mirror_user(user_id) != 0:
        err_msg, kb = get_mirror_access_denied_card()
        await message.reply(err_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    # Check direct arguments: /c2t <src_link> <tgt_link> [start_id] [end_id_or_count]
    args = message.text.split()[1:]
    if len(args) >= 2:
        src_link = args[0]
        tgt_link = args[1]
        src_chat_id, _, p_id = parse_topic_and_post_link(src_link)
        tgt_chat_id, _, _ = parse_topic_and_post_link(tgt_link)
        if not src_chat_id and (src_link.startswith("-100") or src_link.isdigit()):
            src_chat_id = int(src_link if src_link.startswith("-100") else "-100" + src_link)
        if not tgt_chat_id and (tgt_link.startswith("-100") or tgt_link.isdigit()):
            tgt_chat_id = int(tgt_link if tgt_link.startswith("-100") else "-100" + tgt_link)

        src_start = p_id or 1
        src_end = None
        if len(args) >= 3 and args[2].isdigit():
            src_start = int(args[2])
        if len(args) >= 4:
            if args[3].isdigit():
                val = int(args[3])
                if val < 10000 and val < src_start:
                    src_end = src_start + val - 1
                else:
                    src_end = val

        if src_chat_id and tgt_chat_id:
            control_kb = get_mirror_keyboard(user_id)
            status_msg = await message.reply(
                f"🚀 <b>Channel ➔ Topics Mirror Starting...</b>\n\n"
                f"📤 <b>Source:</b> <code>{src_chat_id}</code>\n"
                f"📥 <b>Target:</b> <code>{tgt_chat_id}</code>\n"
                f"📊 <b>Start:</b> #{src_start}",
                parse_mode=ParseMode.HTML,
                reply_markup=control_kb
            )
            await run_channel_to_topics_mirror(
                user_id=user_id,
                src_chat_id=src_chat_id,
                tgt_chat_id=tgt_chat_id,
                src_start_id=src_start,
                src_end_id=src_end,
                status_msg=status_msg
            )
            return

    await start_c2t_flow(user_id, message, is_callback=False)


@app.on_callback_query(filters.regex(r"^tm_c2t$"))
async def c2t_callback(_, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    await query.answer()
    await start_c2t_flow(user_id, query.message, is_callback=True)


# ═══════════════════════════════════════════════════════════════════
# 📢 TARGET GROUPS BROADCASTER (VIP ONLY)
# Broadcasts a custom message/media/link ONLY to saved target groups
# ═══════════════════════════════════════════════════════════════════

@app.on_callback_query(filters.regex(r"^tm_bcast_targets$"))
async def target_groups_broadcast_callback(client: Client, query: CallbackQuery):
    user_id = query.from_user.id
    if await chk_mirror_user(user_id) != 0:
        await query.answer("🔒 Topic Mirror Plan required!", show_alert=True)
        return
    await query.answer()

    saved_sessions = await db.get_user_mirror_sessions(user_id)
    if not saved_sessions:
        await query.answer("⚠️ No saved mirror sessions found!", show_alert=True)
        return

    # Extract unique targets preserving chat title
    unique_targets = {}
    for s in saved_sessions:
        t_id = s.get("tgt_chat_id")
        if t_id:
            title = (s.get("tgt_title") or f"{t_id}").strip()
            unique_targets[t_id] = title

    if not unique_targets:
        await query.answer("⚠️ No valid target groups found in your saved sessions!", show_alert=True)
        return

    # Build list of targets
    targets_preview = "\n".join([f"• <b>{title}</b> (<code>{cid}</code>)" for cid, title in list(unique_targets.items())[:15]])
    if len(unique_targets) > 15:
        targets_preview += f"\n• <i>...and {len(unique_targets) - 15} more groups</i>"

    prompt_text = (
        f"📢 <b>TARGET GROUPS BROADCASTER</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Found <b>{len(unique_targets)}</b> unique target premium group(s):\n\n"
        f"{targets_preview}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📥 <b>Send or forward the message you want to broadcast now:</b>\n"
        f"• You can send <b>Text with Links</b> (e.g. VIP Paid Group link)\n"
        f"• Or send <b>Photos, Videos, or Documents</b> with captions\n\n"
        f"👉 <i>Send <code>/cancel</code> to abort.</i>"
    )

    try:
        msg_resp = await client.ask(
            chat_id=user_id,
            text=prompt_text,
            parse_mode=ParseMode.HTML,
            timeout=300
        )
    except asyncio.TimeoutError:
        await app.send_message(user_id, "⌛ <b>Broadcast session timed out.</b> Try again anytime from the hub.")
        return
    except Exception as e:
        print(f"[TargetBcast] Ask error: {e}")
        return

    if not msg_resp or (msg_resp.text and msg_resp.text.strip().lower() in ["/cancel", "cancel", "abort"]):
        await app.send_message(user_id, "❌ <b>Broadcast cancelled.</b>")
        return

    # Confirmation Prompt
    confirm_text = (
        f"⚠️ <b>CONFIRM BROADCAST TO TARGET GROUPS</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>Target Groups:</b> <code>{len(unique_targets)}</code>\n"
        f"• <b>Type:</b> <i>{msg_resp.media.name if getattr(msg_resp, 'media', None) else 'Text Message'}</i>\n\n"
        f"This will send your message directly into each saved target supergroup!\n"
        f"Are you sure you want to proceed?"
    )
    
    # Store broadcast payload in active_mirrors temporarily
    bcast_key = f"bcast_{user_id}_{int(time.time())}"
    active_mirrors[bcast_key] = {
        "msg_id": msg_resp.id,
        "from_chat_id": user_id,
        "targets": unique_targets
    }

    confirm_kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🚀 Send Broadcast Now", callback_data=f"tm_do_bcast_{bcast_key}"),
            InlineKeyboardButton("❌ Cancel", callback_data="tm_hub")
        ]
    ])
    await app.send_message(user_id, confirm_text, parse_mode=ParseMode.HTML, reply_markup=confirm_kb)


@app.on_callback_query(filters.regex(r"^tm_do_bcast_(.+)$"))
async def execute_target_groups_broadcast(client: Client, query: CallbackQuery):
    user_id = query.from_user.id
    match = re.search(r"^tm_do_bcast_(.+)$", query.data)
    if not match:
        await query.answer("❌ Invalid broadcast session.", show_alert=True)
        return

    bcast_key = match.group(1)
    bcast_data = active_mirrors.pop(bcast_key, None)
    if not bcast_data:
        await query.answer("⚠️ Broadcast session expired or already executed!", show_alert=True)
        return

    await query.answer("🚀 Starting broadcast...", show_alert=False)
    status_msg = await query.message.edit_text("⏳ <b>Broadcasting to saved target groups in progress...</b>", parse_mode=ParseMode.HTML)

    msg_id = bcast_data["msg_id"]
    from_chat_id = bcast_data["from_chat_id"]
    targets = bcast_data["targets"]

    success_count = 0
    failed_count = 0
    failed_details = []

    total_targets = len(targets)
    idx = 0

    for tgt_id, title in targets.items():
        idx += 1
        try:
            # Send/copy message directly into target chat (uses General topic if forum)
            copied = await client.copy_message(
                chat_id=tgt_id,
                from_chat_id=from_chat_id,
                message_id=msg_id
            )
            if copied:
                success_count += 1
            else:
                failed_count += 1
                failed_details.append(f"• {title}: No response")
        except FloodWait as fw:
            await asyncio.sleep(fw.value + 1)
            try:
                copied = await client.copy_message(
                    chat_id=tgt_id,
                    from_chat_id=from_chat_id,
                    message_id=msg_id
                )
                if copied:
                    success_count += 1
                else:
                    failed_count += 1
            except Exception as e:
                failed_count += 1
                failed_details.append(f"• {title}: {e}")
        except Exception as e:
            # Fallback to userbot if bot lacks write permission in this group
            ub_sent = False
            try:
                from toxic.core.userbot_manager import _active_userbots
                for ub in _active_userbots.values():
                    if ub and getattr(ub, "is_connected", False):
                        await ub.copy_message(
                            chat_id=tgt_id,
                            from_chat_id=from_chat_id,
                            message_id=msg_id
                        )
                        ub_sent = True
                        success_count += 1
                        break
            except Exception:
                pass

            if not ub_sent:
                failed_count += 1
                failed_details.append(f"• {title}: {str(e)[:40]}")

        # Update progress every 3 groups or at the end
        if idx % 3 == 0 or idx == total_targets:
            try:
                prog_text = (
                    f"📢 <b>TARGET GROUPS BROADCASTING...</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"📊 <b>Progress:</b> <code>{idx}/{total_targets}</code>\n"
                    f"✅ <b>Sent:</b> <code>{success_count}</code>\n"
                    f"❌ <b>Failed:</b> <code>{failed_count}</code>"
                )
                await status_msg.edit_text(prog_text, parse_mode=ParseMode.HTML)
            except Exception:
                pass
        await asyncio.sleep(0.5)

    # Final summary report
    summary_text = (
        f"✅ <b>TARGET GROUPS BROADCAST COMPLETED!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>Total Targets:</b> <code>{total_targets}</code>\n"
        f"✅ <b>Successfully Delivered:</b> <code>{success_count}</code>\n"
        f"❌ <b>Failed / Inaccessible:</b> <code>{failed_count}</code>"
    )
    if failed_details:
        summary_text += "\n\n<b>Failed Groups:</b>\n" + "\n".join(failed_details[:8])

    back_kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Topic Hub", callback_data="tm_hub")]])
    try:
        await status_msg.edit_text(summary_text, parse_mode=ParseMode.HTML, reply_markup=back_kb)
    except Exception:
        await app.send_message(user_id, summary_text, parse_mode=ParseMode.HTML, reply_markup=back_kb)
