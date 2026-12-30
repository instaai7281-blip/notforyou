# ---------------------------------------------------
# File Name: stats.py
# Description: A Pyrogram bot for downloading files from Telegram channels or groups 
#              and uploading them back to Telegram.
# Author: Gagan



# Created: 2025-01-11
# Last Modified: 2025-01-11
# Version: 2.0.5
# License: MIT License
# ---------------------------------------------------


import os
import time
import sys
import motor
from toxic import app
from pyrogram import filters
from config import OWNER_ID
from toxic.core.mongo.db import admin_filter
from toxic.core.mongo.users_db import get_users, add_user, get_user, get_all_registered_users
from toxic.core.mongo.plans_db import premium_users
from pyrogram.types import Message
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from pyrogram.enums import ChatType


@app.on_message(filters.command("id"))
async def id_command(client, message: Message):
    reply = message.reply_to_message

    user = reply.from_user if reply else message.from_user
    
    if user:
        user_id = user.id
        first_name = user.first_name or ""
        last_name = user.last_name or ""
        full_name = f"{first_name} {last_name}".strip() or "N/A"
        username = f"@{user.username}" if user.username else "N/A"
    else:
        user_id = "N/A"
        full_name = "N/A"
        username = "N/A"
        
    chat_id = message.chat.id
    chat_title = message.chat.title or message.chat.first_name or "Private Chat"
    chat_type = str(message.chat.type).split('.')[-1].replace('_', ' ').title()
    msg_id = message.id
    reply_id = reply.message_id if reply else "N/A"

    text = (
        f"👤 **User Details:**\n"
        f"• **Name:** {full_name}\n"
        f"• **Username:** {username}\n"
        f"• **User ID:** `{user_id}`\n\n"
        f"💬 **Chat Details:**\n"
        f"• **Title:** {chat_title}\n"
        f"• **Type:** {chat_type}\n"
        f"• **Chat ID:** `{chat_id}`\n\n"
        f"📎 **Message ID:** `{msg_id}`\n"
        f"🔁 **Reply to Msg ID:** `{reply_id}`"
    )

    await message.reply_text(text, quote=True)


start_time = time.time()

@app.on_message(group=10)
async def chat_watcher_func(_, message):
    try:
        if message.from_user:
            us_in_db = await get_user(message.from_user.id)
            if not us_in_db:
                await add_user(message.from_user.id)
    except:
        pass



def time_formatter():
    minutes, seconds = divmod(int(time.time() - start_time), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    weeks, days = divmod(days, 7)
    tmp = (
        ((str(weeks) + "w:") if weeks else "")
        + ((str(days) + "d:") if days else "")
        + ((str(hours) + "h:") if hours else "")
        + ((str(minutes) + "m:") if minutes else "")
        + ((str(seconds) + "s") if seconds else "")
    )
    if tmp != "":
        if tmp.endswith(":"):
            return tmp[:-1]
        else:
            return tmp
    else:
        return "0 s"


@app.on_message(filters.command("stats") & admin_filter)
async def stats(client, message):
    start = time.time()
    users = len(await get_all_registered_users())
    premium = await premium_users()
    ping = round((time.time() - start) * 1000)
    await message.reply_text(f"""
**Stats of** {(await client.get_me()).mention} :

🏓 **Ping Pong**: {ping}ms

📊 **Total Users** : `{users}`
📈 **Premium Users** : `{len(premium)}`
⚙️ **Bot Uptime** : `{time_formatter()}`
    
🎨 **Python Version**: `{sys.version.split()[0]}`
📑 **Mongo Version**: `{motor.version}`
""")

from pyrogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    Message,
    CallbackQuery
)

import datetime
import pytz
from toxic.core.mongo.plans_db import check_premium, add_premium, remove_premium
from pyrogram.enums import ParseMode

# PAGINATION CONFIG
PREMIUM_USERS_PER_PAGE = 8

# /getusers command — Admin/OWNER only, private chat
@app.on_message(filters.command("getusers") & admin_filter & filters.private)
async def getusers_paginated(client, message: Message):
    await show_premium_users_page(client, message.chat.id, page=0)


# Helper: Show paginated list of premium users
async def show_premium_users_page(client, chat_id, page=0, message_to_edit=None):
    p_users = await premium_users()
    if not p_users:
        text = "👑 **Active Premium Users**:\n\nNo active premium users found."
        if message_to_edit:
            await message_to_edit.edit_text(text)
        else:
            await client.send_message(chat_id, text)
        return

    total_users = len(p_users)
    start_idx = page * PREMIUM_USERS_PER_PAGE
    end_idx = start_idx + PREMIUM_USERS_PER_PAGE
    chunk = p_users[start_idx:end_idx]

    text = f"👑 **Active Premium Users** (Page {page + 1} of {((total_users - 1) // PREMIUM_USERS_PER_PAGE) + 1}):\n"
    text += f"Total Premium Members: `{total_users}`\n\n"

    buttons_row = []
    # Build list text and buttons
    for idx, uid in enumerate(chunk):
        num = start_idx + idx + 1
        try:
            user = await client.get_users(uid)
            name = f"{user.first_name or ''}".strip() or str(uid)
            name = name.replace('[', '').replace(']', '')
            mention = f"[{name}](tg://user?id={uid})"
        except:
            mention = f"User (`{uid}`)"
        
        # Expiry details
        data = await check_premium(uid)
        expiry_str = "N/A"
        if data and data.get("expire_date"):
            expiry = data.get("expire_date")
            expiry_ist = expiry.astimezone(pytz.timezone("Asia/Kolkata"))
            expiry_str = expiry_ist.strftime("%d-%m-%Y %I:%M %p")
            
        text += f"{num}. 👤 {mention}\n   ├ Expiry: `{expiry_str}`\n   └ ID: `{uid}`\n\n"
        # Add a management button for this specific user
        buttons_row.append(InlineKeyboardButton(f"{num}", callback_data=f"manage_p_{uid}_{page}"))

    # Layout management buttons (max 4 per row)
    keyboard = []
    chunked_buttons = [buttons_row[i:i + 4] for i in range(0, len(buttons_row), 4)]
    keyboard.extend(chunked_buttons)

    # Page navigation buttons
    nav_buttons = []
    if start_idx > 0:
        nav_buttons.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"p_page_{page - 1}"))
    if end_idx < total_users:
        nav_buttons.append(InlineKeyboardButton("Next ➡️", callback_data=f"p_page_{page + 1}"))
    
    if nav_buttons:
        keyboard.append(nav_buttons)

    keyboard.append([InlineKeyboardButton("🔄 Refresh List", callback_data=f"p_page_{page}")])

    markup = InlineKeyboardMarkup(keyboard)

    if message_to_edit:
        await message_to_edit.edit_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)
    else:
        await client.send_message(chat_id, text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)


# Callback Query Handler for Premium Users Page
@app.on_callback_query(filters.regex(r"^p_page_(\d+)$") & admin_filter)
async def handle_p_page_callback(client, query: CallbackQuery):
    page = int(query.matches[0].group(1))
    await show_premium_users_page(client, query.message.chat.id, page, query.message)
    await query.answer()


# Callback Query Handler to Manage a Specific Premium User
@app.on_callback_query(filters.regex(r"^manage_p_(\d+)_(\d+)$") & admin_filter)
async def manage_p_user_callback(client, query: CallbackQuery):
    user_id = int(query.matches[0].group(1))
    page = int(query.matches[0].group(2))
    
    try:
        user = await client.get_users(user_id)
        mention = user.mention
    except:
        mention = f"User (`{user_id}`)"

    data = await check_premium(user_id)
    if not data or not data.get("expire_date"):
        await query.answer("❌ User is no longer premium or not found.", show_alert=True)
        await show_premium_users_page(client, query.message.chat.id, page, query.message)
        return

    expiry = data.get("expire_date")
    expiry_ist = expiry.astimezone(pytz.timezone("Asia/Kolkata"))
    expiry_str_in_ist = expiry_ist.strftime("%d-%m-%Y %I:%M:%S %p")            
    
    current_time = datetime.datetime.now(pytz.timezone("Asia/Kolkata"))
    time_left = expiry_ist - current_time
    
    if time_left.total_seconds() > 0:
        days = time_left.days
        hours, remainder = divmod(time_left.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        time_left_str = f"{days}d, {hours}h, {minutes}m"
    else:
        time_left_str = "Expired"

    text = (
        f"👑 **Manage Premium User**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **User:** {mention}\n"
        f"🆔 **ID:** `{user_id}`\n"
        f"⏰ **Time Left:** `{time_left_str}`\n"
        f"⌛ **Expiry:** `{expiry_str_in_ist}` (IST)\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )

    buttons = [
        [
            InlineKeyboardButton("➕ Extend 1 Day", callback_data=f"extend_p_{user_id}_1_{page}"),
            InlineKeyboardButton("➕ Extend 7 Days", callback_data=f"extend_p_{user_id}_7_{page}")
        ],
        [
            InlineKeyboardButton("➕ Extend 30 Days", callback_data=f"extend_p_{user_id}_30_{page}")
        ],
        [
            InlineKeyboardButton("🗑️ Revoke Premium", callback_data=f"revoke_p_{user_id}_{page}")
        ],
        [
            InlineKeyboardButton("◀️ Back to List", callback_data=f"p_page_{page}")
        ]
    ]

    await query.message.edit_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.MARKDOWN)
    await query.answer()


# Callback Query Handler to Extend Premium
@app.on_callback_query(filters.regex(r"^extend_p_(\d+)_(\d+)_(\d+)$") & admin_filter)
async def extend_p_user_callback(client, query: CallbackQuery):
    user_id = int(query.matches[0].group(1))
    days_to_add = int(query.matches[0].group(2))
    page = int(query.matches[0].group(3))

    data = await check_premium(user_id)
    current_expiry = None
    if data and data.get("expire_date"):
        current_expiry = data.get("expire_date")

    now = datetime.datetime.now()
    if current_expiry and current_expiry > now:
        new_expiry = current_expiry + datetime.timedelta(days=days_to_add)
    else:
        new_expiry = now + datetime.timedelta(days=days_to_add)

    await add_premium(user_id, new_expiry)
    await query.answer(f"✅ Extended by {days_to_add} days!", show_alert=True)
    
    # Re-trigger management menu to show updated expiry
    class DummyQuery:
        def __init__(self, q):
            self.message = q.message
            self.from_user = q.from_user
            self.data = q.data
            self.matches = q.matches
        async def answer(self, *args, **kwargs):
            pass

    class Match:
        def __init__(self, u, p):
            self.u = str(u)
            self.p = str(p)
        def group(self, idx):
            return self.u if idx == 1 else self.p

    dummy = DummyQuery(query)
    dummy.matches = [Match(user_id, page)]
    await manage_p_user_callback(client, dummy)


# Callback Query Handler to Revoke Premium
@app.on_callback_query(filters.regex(r"^revoke_p_(\d+)_(\d+)$") & admin_filter)
async def revoke_p_user_callback(client, query: CallbackQuery):
    user_id = int(query.matches[0].group(1))
    page = int(query.matches[0].group(2))

    await remove_premium(user_id)
    
    # Terminate active token session if exists
    try:
        from motor.motor_asyncio import AsyncIOMotorClient
        from config import MONGO_DB
        tclient = AsyncIOMotorClient(MONGO_DB)
        tdb = tclient["telegram_bot"]
        await tdb["tokens"].delete_one({"user_id": user_id})
    except Exception:
        pass

    try:
        await client.send_message(
            chat_id=user_id,
            text=(
                f"⚠️ **NOTICE: PREMIUM EXPIRED/TERMINATED** ⚠️\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Hello, your premium subscription or token session for \n"
                f"🖤 **Sᴛꪮʟᴇɴ Hᴀᴘᴘɪɴᴇss ⚝** has been terminated or expired.\n\n"
                f"💬 If you think this is a mistake or wish to renew, please contact @CrazyxDeveloper_Bot.\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            )
        )
    except Exception:
        pass

    await query.answer("🗑️ Premium revoked!", show_alert=True)
    await show_premium_users_page(client, query.message.chat.id, page, query.message)


# ─── Total Community & Channel Member Counter Command (/community) ───
_COMMUNITY_CACHE = {}  # user_id -> {"data": ..., "filter": "admin"|"all", "page": 0}
_COMMUNITY_PER_PAGE = 12


async def _fetch_live_community_data(client):
    """Concurrently gathers and refreshes live data across all bot chats, checking admin status and links."""
    import asyncio
    from pyrogram.enums import ChatMemberStatus
    from pyrogram.errors import FloodWait
    from toxic.core.mongo.db import (
        get_all_broadcast_chats,
        get_auth_channels,
        get_log_channel,
        mirror_db,
        add_joined_chat,
    )
    from toxic.core.mongo.users_db import get_all_registered_users

    seen_chat_ids = set()
    chat_candidates = []  # list of (chat_id, fallback_title, fallback_type)

    def _add_candidate(raw_cid, title="", c_type=None):
        try:
            cid = int(raw_cid)
        except Exception:
            return
        if cid >= 0 or cid in seen_chat_ids:
            return
        seen_chat_ids.add(cid)
        chat_candidates.append((cid, title or f"Chat {cid}", c_type))

    # 1. From broadcast / joined chats collections
    try:
        for c in (await get_all_broadcast_chats() or []):
            _add_candidate(c.get("chat_id"), c.get("title", ""), c.get("chat_type"))
    except Exception as e:
        print(f"[Community] broadcast DB error: {e}")

    # 2. From Smart Broadcast destinations collection
    try:
        from toxic.modules.smart_broadcast import _dest_col
        async for d in _dest_col.find({"chat_id": {"$lt": 0}}):
            _add_candidate(d.get("chat_id"), d.get("title", ""), d.get("chat_type"))
    except Exception as e:
        print(f"[Community] smart_broadcast DB error: {e}")

    # 3. From Topic Mirror target groups
    try:
        async for doc in mirror_db.find({}, {"tgt_chat_id": 1, "tgt_title": 1}):
            _add_candidate(doc.get("tgt_chat_id"), doc.get("tgt_title", ""), "supergroup")
    except Exception as e:
        print(f"[Community] mirror_db error: {e}")

    # 4. From Auth & Log channels
    try:
        for ac in (await get_auth_channels() or []):
            _add_candidate(ac, f"Auth Channel {ac}", "channel")
        log_ch = await get_log_channel()
        if log_ch:
            _add_candidate(log_ch, f"Log Channel {log_ch}", "channel")
    except Exception as e:
        print(f"[Community] auth/log DB error: {e}")

    # 5. From active dialogs (if supported)
    try:
        async for dialog in client.get_dialogs():
            ch = dialog.chat
            if ch and ch.id < 0:
                ct = "channel" if ch.type == ChatType.CHANNEL else "supergroup"
                _add_candidate(ch.id, ch.title or str(ch.id), ct)
    except Exception:
        pass

    me = getattr(client, "me", None) or await client.get_me()
    bot_id = me.id

    sem = asyncio.Semaphore(8)
    results = []
    unreachable_count = 0

    async def _inspect_chat(cid, fallback_title, fallback_type):
        nonlocal unreachable_count
        async with sem:
            chat_obj = None
            for attempt in range(2):
                try:
                    chat_obj = await asyncio.wait_for(client.get_chat(cid), timeout=10.0)
                    break
                except FloodWait as fw:
                    await asyncio.sleep(int(getattr(fw, "value", 3)) + 1)
                except Exception:
                    break

            if not chat_obj:
                unreachable_count += 1
                return None

            members = getattr(chat_obj, "members_count", None)
            if not members:
                try:
                    members = await asyncio.wait_for(client.get_chat_members_count(cid), timeout=6.0)
                except Exception:
                    members = 0
            members = int(members or 0)

            is_ch = chat_obj.type == ChatType.CHANNEL or fallback_type == "channel"
            title = (chat_obj.title or fallback_title or str(cid)).strip()

            # Check live bot admin/member status
            is_admin = False
            bot_status = "member"
            try:
                cm = await asyncio.wait_for(client.get_chat_member(cid, bot_id), timeout=6.0)
                st = getattr(cm, "status", None)
                if st in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
                    is_admin = True
                    bot_status = "admin"
                elif st in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
                    unreachable_count += 1
                    return None
                elif st == ChatMemberStatus.RESTRICTED:
                    bot_status = "restricted"
            except Exception:
                # If we could fetch chat_obj but get_chat_member failed, keep as unknown/member
                bot_status = "member"

            # Resolve best clickable link (private admin chats get a 1-day expiring invite link)
            link = None
            uname = getattr(chat_obj, "username", None)
            if uname:
                link = f"https://t.me/{uname}"
            elif is_admin:
                try:
                    expire_dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)
                    inv = await asyncio.wait_for(
                        client.create_chat_invite_link(cid, expire_date=expire_dt, name="Community 24h"),
                        timeout=6.0,
                    )
                    link = getattr(inv, "invite_link", None)
                except Exception:
                    link = getattr(chat_obj, "invite_link", None)
            elif getattr(chat_obj, "invite_link", None):
                link = chat_obj.invite_link

            if not link and str(cid).startswith("-100"):
                link = f"https://t.me/c/{str(cid)[4:]}/1"

            # Keep joined_chats DB fresh in background
            try:
                asyncio.create_task(add_joined_chat(cid, title, chat_type="channel" if is_ch else "supergroup"))
            except Exception:
                pass

            return {
                "id": cid,
                "title": title,
                "is_channel": is_ch,
                "is_admin": is_admin,
                "bot_status": bot_status,
                "members": members,
                "link": link,
                "has_public_or_invite": bool(uname or (link and "/c/" not in link)),
            }

    tasks = [asyncio.create_task(_inspect_chat(cid, t, ct)) for cid, t, ct in chat_candidates]
    if tasks:
        raw_results = await asyncio.gather(*tasks, return_exceptions=True)
        for item in raw_results:
            if isinstance(item, dict):
                results.append(item)

    results.sort(key=lambda x: (not x["is_admin"], -x["members"], x["title"].lower()))

    total_bot_users = 0
    try:
        total_bot_users = len(await get_all_registered_users())
    except Exception:
        pass

    ist_now = datetime.datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%d-%m-%Y %I:%M %p IST")

    total_channels = sum(1 for r in results if r["is_channel"])
    total_groups = sum(1 for r in results if not r["is_channel"])
    total_channel_members = sum(r["members"] for r in results if r["is_channel"])
    total_group_members = sum(r["members"] for r in results if not r["is_channel"])
    admin_chats = [r for r in results if r["is_admin"]]

    return {
        "chats": results,
        "admin_count": len(admin_chats),
        "member_only_count": len(results) - len(admin_chats),
        "total_channels": total_channels,
        "total_groups": total_groups,
        "total_channel_members": total_channel_members,
        "total_group_members": total_group_members,
        "grand_total": total_channel_members + total_group_members,
        "total_bot_users": total_bot_users,
        "unreachable": unreachable_count,
        "scanned_candidates": len(chat_candidates),
        "refreshed_at": ist_now,
    }


def _render_community_page(data: dict, view_filter: str = "admin", page: int = 0):
    import html as _html
    import math

    all_chats = data.get("chats", [])
    if view_filter == "admin":
        filtered = [c for c in all_chats if c.get("is_admin")]
        view_label = "👑 Admin Chats Only"
    else:
        filtered = all_chats
        view_label = "🌐 All Accessible Chats"

    total_items = len(filtered)
    total_pages = max(1, math.ceil(total_items / _COMMUNITY_PER_PAGE))
    page = max(0, min(page, total_pages - 1))
    start = page * _COMMUNITY_PER_PAGE
    page_items = filtered[start:start + _COMMUNITY_PER_PAGE]

    lines = []
    for idx, c in enumerate(page_items, start + 1):
        safe_title = _html.escape(c["title"])
        type_icon = "📢" if c["is_channel"] else "👥"
        role_icon = "👑" if c["is_admin"] else "👤"
        if c.get("link"):
            title_part = f"<a href='{_html.escape(c['link'], quote=True)}'><b>{safe_title}</b></a>"
        else:
            title_part = f"<b>{safe_title}</b>"
        lines.append(
            f"{idx}. {type_icon}{role_icon} {title_part} — <code>{c['members']:,}</code>"
        )

    list_block = "\n".join(lines) if lines else (
        "<i>No admin chats found. Tap '🌐 All Chats' to view all accessible chats.</i>"
        if view_filter == "admin"
        else "<i>No accessible channels or groups found.</i>"
    )

    text = (
        f"<blockquote>🌐 <b>COMMUNITY & ADMIN NETWORK STATS</b> 🌐</blockquote>\n\n"
        f"👑 <b>Total Reach:</b> <code>{data['grand_total']:,}</code> members\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📢 <b>Channels:</b> <code>{data['total_channels']}</code> (<code>{data['total_channel_members']:,}</code> members)\n"
        f"🏢 <b>Groups:</b> <code>{data['total_groups']}</code> (<code>{data['total_group_members']:,}</code> members)\n"
        f"🛡️ <b>Bot Admin In:</b> <code>{data['admin_count']}</code> | <b>Member Only:</b> <code>{data['member_only_count']}</code>\n"
        f"🤖 <b>Bot DM Users:</b> <code>{data['total_bot_users']:,}</code> | <b>Removed/Inaccessible:</b> <code>{data['unreachable']}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📋 <b>{view_label}</b> (Page <code>{page + 1}/{total_pages}</code> • <code>{total_items}</code> chats)\n"
        f"{list_block}\n\n"
        f"<i>🕒 Refreshed Live: {data['refreshed_at']}</i>"
    )

    buttons = []
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("◀️ Prev", callback_data=f"comm_pg_{view_filter}_{page - 1}"))
        nav_row.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="comm_noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton("Next ▶️", callback_data=f"comm_pg_{view_filter}_{page + 1}"))
        buttons.append(nav_row)

    toggle_row = [
        InlineKeyboardButton(
            f"{'✅ ' if view_filter == 'admin' else ''}👑 Admin ({data['admin_count']})",
            callback_data="comm_flt_admin"
        ),
        InlineKeyboardButton(
            f"{'✅ ' if view_filter == 'all' else ''}🌐 All ({len(all_chats)})",
            callback_data="comm_flt_all"
        ),
    ]
    buttons.append(toggle_row)
    buttons.append([
        InlineKeyboardButton("🔄 Refresh Live Data", callback_data=f"comm_refresh_{view_filter}"),
        InlineKeyboardButton("❌ Close", callback_data="comm_close"),
    ])

    return text, InlineKeyboardMarkup(buttons)


@app.on_message(filters.command(["community", "totalmembers", "channelsmembers", "allmembers", "membercount"]) & admin_filter)
async def community_count_command(client, message: Message):
    """
    Fetches fresh live member counts, bot admin status, and clickable links across
    all channels & groups where the bot is present.
    Admin/Owner only.
    """
    user_id = message.from_user.id if message.from_user else message.chat.id
    status_msg = await message.reply_text(
        "🔍 <b>Refreshing live community data, admin chats & invite links...</b>\n"
        "<i>Checking all saved channels, groups & target forums...</i>",
        parse_mode=ParseMode.HTML,
    )

    data = await _fetch_live_community_data(client)
    default_filter = "admin" if data["admin_count"] > 0 else "all"
    _COMMUNITY_CACHE[user_id] = {"data": data, "filter": default_filter, "page": 0}
    text, kb = _render_community_page(data, view_filter=default_filter, page=0)

    try:
        await status_msg.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
            disable_web_page_preview=True,
        )
    except Exception:
        await message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
            disable_web_page_preview=True,
        )


@app.on_callback_query(filters.regex(r"^comm_") & admin_filter)
async def community_callback_handler(client, query: CallbackQuery):
    user_id = query.from_user.id
    action = query.data

    if action == "comm_noop":
        await query.answer()
        return

    if action == "comm_close":
        await query.answer()
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    if action.startswith("comm_refresh_"):
        view_filter = action.split("_")[-1]
        if view_filter not in ("admin", "all"):
            view_filter = "admin"
        await query.answer("🔄 Refreshing live data from Telegram...")
        try:
            await query.message.edit_text(
                "🔄 <b>Refreshing live community stats, admin list & links...</b>\n"
                "<i>Please wait a few seconds...</i>",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        data = await _fetch_live_community_data(client)
        _COMMUNITY_CACHE[user_id] = {"data": data, "filter": view_filter, "page": 0}
        text, kb = _render_community_page(data, view_filter=view_filter, page=0)
        try:
            await query.message.edit_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except Exception:
            pass
        return

    cached = _COMMUNITY_CACHE.get(user_id)
    if not cached:
        await query.answer("🔄 Cache expired, refreshing live data...")
        data = await _fetch_live_community_data(client)
        cached = {"data": data, "filter": "admin" if data["admin_count"] > 0 else "all", "page": 0}
        _COMMUNITY_CACHE[user_id] = cached

    if action.startswith("comm_flt_"):
        view_filter = action.split("_")[-1]
        if view_filter not in ("admin", "all"):
            view_filter = "admin"
        cached["filter"] = view_filter
        cached["page"] = 0
        await query.answer(f"Showing: {'Admin Chats' if view_filter == 'admin' else 'All Chats'}")
    elif action.startswith("comm_pg_"):
        parts = action.split("_")
        view_filter = parts[2] if len(parts) >= 4 and parts[2] in ("admin", "all") else cached["filter"]
        page = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else 0
        cached["filter"] = view_filter
        cached["page"] = page
        await query.answer()

    text, kb = _render_community_page(cached["data"], view_filter=cached["filter"], page=cached["page"])
    try:
        await query.message.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
            disable_web_page_preview=True,
        )
    except Exception:
        pass

