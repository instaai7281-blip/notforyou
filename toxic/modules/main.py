# ---------------------------------------------------
# File Name: main.py
# Description: A Pyrogram bot for downloading files from Telegram channels or groups 
#              and uploading them back to Telegram.
# Author: Gagan



# Created: 2025-01-11
# Last Modified: 2025-01-11
# Version: 2.0.5
# License: MIT License
# More readable 
# ---------------------------------------------------

import time
import random
import string
import asyncio
from pyrogram import filters, Client
from toxic import app, task_semaphore
from config import API_ID, API_HASH, FREEMIUM_LIMIT, PREMIUM_LIMIT, OWNER_ID
from toxic.core.get_func import get_msg, save_user_data, load_user_data, get_target_chat_id
from toxic.core.func import *
from toxic.core.mongo import db
from pyrogram.errors import FloodWait
from datetime import datetime, timedelta
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
import subprocess
from pyrogram.enums import ParseMode
from pyrogram.types import Message
from toxic.modules.shrink import is_user_verified
async def generate_random_name(length=8):
    return ''.join(random.choices(string.ascii_lowercase, k=length))




users_loop = {}
batch_active_loops = {}
batch_active_tasks = {}
interval_set = {}
batch_mode = {}

def stop_user_active_batch(user_id: int) -> bool:
    """Immediately stops a user's active batch loop and cancels its running asyncio.Task."""
    stopped = False
    if user_id in users_loop and users_loop[user_id]:
        users_loop[user_id] = False
        stopped = True
    if user_id in batch_active_loops:
        if batch_active_loops[user_id]:
            stopped = True
        batch_active_loops[user_id] = False
    t = batch_active_tasks.get(user_id)
    if t and isinstance(t, asyncio.Task) and not t.done() and t is not asyncio.current_task():
        t.cancel()
        stopped = True
    return stopped

async def process_and_upload_link(userbot, user_id, msg_id, link, retry_count, message):
    try:
        await get_msg(userbot, user_id, msg_id, link, retry_count, message)
    finally:
        pass

# Function to check if the user can proceed
async def check_interval(user_id, freecheck):
    if freecheck != 1 or await is_user_verified(user_id):  # Premium or owner users can always proceed
        return True, None

    now = datetime.now()

    # Check if the user is on cooldown
    if user_id in interval_set:
        cooldown_end = interval_set[user_id]
        if now < cooldown_end:
            remaining_time = (cooldown_end - now).seconds
            return False, f"Please wait {remaining_time} seconds(s) before sending another link. Alternatively, purchase premium for instant access.\n\n> Hey 👋 You can use /token to use the bot free for 3 hours without any time limit."
        else:
            del interval_set[user_id]  # Cooldown expired, remove user from interval set

    return True, None

async def set_interval(user_id, interval_minutes=45):
    now = datetime.now()
    # Set the cooldown interval for the user (converted minutes to seconds for timedelta)
    interval_set[user_id] = now + timedelta(minutes=interval_minutes)
    

import re

@app.on_message(filters.private & (filters.forwarded | ~filters.text))
async def handle_forwarded_or_media(client, message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    from toxic.core.func import chk_user
    if await chk_user(message, user_id) == 1:
        return

    if message.text and re.search(r'https?://(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)', message.text):
        return

    from toxic.core.get_func import get_target_chat_id, extract_message_topic_id
    target_chat_id = get_target_chat_id(user_id)
    if target_chat_id == user_id:
        await message.reply_text("📢 **Please set a destination Chat ID first in /settings or via button!**")
        return

    topic_id = None
    if '/' in str(target_chat_id):
        try:
            target_chat_id, topic_id = map(int, str(target_chat_id).split('/', 1))
        except ValueError:
            pass
    else:
        topic_id = extract_message_topic_id(message)

    msg = await message.reply_text("🔄 **Forwarding/Copying message...**")
    try:
        await message.copy(
            chat_id=target_chat_id,
            message_thread_id=topic_id
        )
        await msg.edit("✅ **Message successfully forwarded/copied to destination!**")
    except Exception as e:
        await msg.edit(f"❌ **Failed to forward:** `{e}`")


@app.on_message(
    filters.regex(r'https?://(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/[^\s]+|tg://openmessage\?(?:user_id|chat_id)=-?\d+&message_id=\d+')
    & filters.private
)
async def single_link(_, message):
    user_id = message.chat.id

    # Check subscription and batch mode
    if await subscribe(_, message) == 1 or user_id in batch_mode:
        return

    # Check if user is already in a loop
    if batch_active_loops.get(user_id, False):
        await message.reply(
            "You already have an ongoing process. Please wait for it to finish or cancel it with /cancel."
        )
        return

    # Check freemium limits
    if await chk_user(message, user_id) == 1 and FREEMIUM_LIMIT == 0 and user_id not in OWNER_ID:
        from toxic.core.func import get_upgrade_premium_card
        text, kb = get_upgrade_premium_card(message.from_user)
        photo_url = "https://freeimage.host/i/n04TxVa"
        try:
            await message.reply_photo(photo=photo_url, caption=text, reply_markup=kb, parse_mode=ParseMode.HTML)
        except Exception:
            await message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
        return

    # Check cooldown
    can_proceed, response_message = await check_interval(user_id, await chk_user(message, user_id))
    if not can_proceed:
        await message.reply(response_message)
        return

    # Add user to the loop
    batch_active_loops[user_id] = True

    link = message.text if "tg://openmessage" in message.text else get_link(message.text)
    msg = await message.reply("Processing...")

    userbot = await initialize_userbot(user_id)
    try:
        if await is_normal_tg_link(link):
            # Pass userbot if available; handle normal Telegram links
            await process_and_upload_link(userbot, user_id, msg.id, link, 0, message)
            await set_interval(user_id, interval_minutes=45)
        else:
            # Handle special Telegram links
            await process_special_links(userbot, user_id, msg, link)
    except FloodWait as fw:
        await msg.edit_text(f'Try again after {fw.x} seconds due to floodwait from Telegram.')
    except Exception as e:
        await msg.edit_text(f"Link: `{link}`\n\n**Error:** {str(e)}")
    finally:
        users_loop[user_id] = False
        batch_active_loops[user_id] = False
        # Userbot is globally managed by userbot_manager; keep alive
        try:
            await msg.delete()
        except Exception:
            pass


async def initialize_userbot(user_id):
    """Returns the shared unified userbot session for the given user."""
    try:
        from toxic.core.userbot_manager import get_or_create_userbot
        return await get_or_create_userbot(user_id)
    except Exception as e:
        print(f"[Main] initialize_userbot error for {user_id}: {e}")
        return None


async def is_normal_tg_link(link: str) -> bool:
    """Check if the link is a standard Telegram link."""
    # Updated to handle more domains and topic links robustly
    special_identifiers = ['t.me/+', 't.me/c/', 't.me/b/', 'tg://openmessage', 'telegram.me/+', 'telegram.me/c/', 'telegram.dog/+', 'telegram.dog/c/']
    return any(domain in link for domain in ['t.me/', 'telegram.me/', 'telegram.dog/']) and not any(x in link for x in special_identifiers)
    
async def process_special_links(userbot, user_id, msg, link):
    """Handle special Telegram links."""
    if 't.me/+' in link:
        result = await userbot_join(userbot, link)
        await msg.edit_text(result)
    elif any(sub in link for sub in ['t.me/c/', 't.me/b/', '/s/', 'tg://openmessage', 'telegram.me/c/', 'telegram.dog/c/', 'telegram.me/s/', 'telegram.dog/s/']):
        await process_and_upload_link(userbot, user_id, msg.id, link, 0, msg)
        await set_interval(user_id, interval_minutes=45)
    else:
        await msg.edit_text("Invalid link format.")


def parse_batch_link_endpoint(link_str: str):
    """
    Parses any Telegram link format (public post, private channel, forum topic post, openmessage URI)
    and returns (base_url, msg_id, is_tg_openmessage)
    """
    if not link_str:
        return None, None, False

    clean_link = link_str.strip()
    if 'tg://' not in clean_link:
        clean_link = clean_link.split('?')[0].rstrip('/')

    # Format 1: tg://openmessage
    if 'tg://openmessage' in clean_link:
        import urllib.parse
        parsed_url = urllib.parse.urlparse(clean_link)
        params = urllib.parse.parse_qs(parsed_url.query)
        msg_id_val = params.get("message_id", [None])[0] or params.get("msg_id", [None])[0]
        if msg_id_val and msg_id_val.isdigit():
            cs = int(msg_id_val)
            remaining_params = "&".join([f"{k}={v[0]}" for k, v in params.items() if k not in ('message_id', 'msg_id')])
            base_url = f"tg://openmessage?{remaining_params}" if remaining_params else "tg://openmessage"
            return base_url, cs, True
        return None, None, True

    # Format 2: Web Links (t.me/c/..., t.me/..., telegram.me/...)
    parts = clean_link.split('/')
    if parts and parts[-1].isdigit():
        cs = int(parts[-1])
        base_url = '/'.join(parts[:-1])
        return base_url, cs, False

    return None, None, False


@app.on_message(filters.command("batch") & filters.private)
async def batch_link(_, message):
    join = await subscribe(_, message)
    if join == 1:
        return
    from toxic.core.func import is_free_user, get_upgrade_premium_card, chk_user
    from config import FREEMIUM_LIMIT
    from toxic.modules.shrink import is_user_verified

    user_id = message.chat.id
    freecheck = await chk_user(message, user_id)
    if freecheck == 1 and FREEMIUM_LIMIT == 0 and user_id not in OWNER_ID:
        text, kb = get_upgrade_premium_card(message.from_user)
        photo_url = "https://freeimage.host/i/n04TxVa"
        try:
            await message.reply_photo(photo=photo_url, caption=text, reply_markup=kb, parse_mode=ParseMode.HTML)
        except Exception:
            await message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
        return

    # Check if a batch process is already running
    if batch_active_loops.get(user_id, False):
        await app.send_message(
            message.chat.id,
            "⚠️ You already have a batch process running. Please wait for it to complete or use /stop."
        )
        return

    # Check if command has inline arguments: /batch <start_link> <end_link_or_count>
    args = message.text.split(maxsplit=2)[1:]
    if len(args) >= 2:
        start_arg = args[0].strip()
        end_or_count_arg = args[1].strip()
        base_url, cs, is_tg_openmessage = parse_batch_link_endpoint(start_arg)
        if base_url and cs:
            max_batch_size = FREEMIUM_LIMIT if freecheck == 1 else PREMIUM_LIMIT
            cl = None
            if end_or_count_arg.isdigit():
                cl = int(end_or_count_arg)
            else:
                _, end_id, _ = parse_batch_link_endpoint(end_or_count_arg)
                if end_id:
                    if end_id < cs:
                        cs, end_id = end_id, cs
                    cl = (end_id - cs) + 1

            if cl and 1 <= cl <= max_batch_size:
                await execute_batch(user_id, base_url, cs, cl, is_tg_openmessage, freecheck)
                return

    # Check if they have saved progress
    last_url = load_user_data(user_id, "last_batch_url")
    if last_url:
        buttons = [
            [InlineKeyboardButton("▶️ Continue Last Batch", callback_data="resume_batch")],
            [InlineKeyboardButton("🆕 Start New Batch", callback_data="new_batch")]
        ]
        await app.send_message(
            user_id,
            f"Found previous batch progress! 📂\n\n🔗 **Last URL:** `{last_url}`\n\nWould you like to continue from this point or start a new batch?",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return

    await prompt_new_batch(user_id, message)


async def prompt_new_batch(user_id, message):
    freecheck = await chk_user(message, user_id)
    if freecheck == 1 and FREEMIUM_LIMIT == 0 and user_id not in OWNER_ID:
        from toxic.core.func import get_upgrade_premium_card
        text, kb = get_upgrade_premium_card(message.from_user if hasattr(message, "from_user") else None)
        await app.send_message(user_id, text, reply_markup=kb, parse_mode=ParseMode.HTML)
        return

    max_batch_size = FREEMIUM_LIMIT if freecheck == 1 else PREMIUM_LIMIT

    # Start link input
    base_url = None
    cs = None
    is_tg_openmessage = False
    for attempt in range(3):
        await app.send_photo(
            user_id,
            photo="https://freeimage.host/i/n7cbXDX",
            caption="Just Copy Post Link And Send it To Me.\n\nजहाँ से शुरू करना है उस पोस्ट का लिंक भेजो\n\nMake sure the link is correct!"
        )
        start = await app.ask(user_id, "🎯 Send The Link For Where I Need To Start Process From \n\n> You Have Only 3 Tries")
        if not start or not start.text:
            continue
        start_id = start.text.strip()
        base_url, cs, is_tg_openmessage = parse_batch_link_endpoint(start_id)
        if base_url and cs:
            break
        await app.send_message(user_id, "❌ Invalid link format. Please send a valid Telegram post link...")
    else:
        await app.send_message(user_id, "Maximum attempts exceeded. Try later.")
        return

    # End link or Number of messages input
    cl = None
    for attempt in range(3):
        prompt_txt = (
            f"🎯 **Send End Post Link OR Total Count:** 🌝\n\n"
            f"• **Option 1:** Send the number of messages (e.g. `50`)\n"
            f"• **Option 2:** Send the End Post Link (e.g. `https://t.me/c/1234567890/150`)\n\n"
            f"> Max limit: `{max_batch_size}` messages"
        )
        end_input = await app.ask(user_id, prompt_txt)
        if not end_input or not end_input.text:
            continue
        text_val = end_input.text.strip()
        if text_val.isdigit():
            val = int(text_val)
            if 1 <= val <= max_batch_size:
                cl = val
                break
        else:
            _, end_id, _ = parse_batch_link_endpoint(text_val)
            if end_id:
                if end_id < cs:
                    cs, end_id = end_id, cs
                val = (end_id - cs) + 1
                if 1 <= val <= max_batch_size:
                    cl = val
                    break
        await app.send_message(
            user_id, 
            f"❌ Invalid count or end link. Please enter a valid number (1 to {max_batch_size}) or an end post link."
        )
    else:
        await app.send_message(user_id, "Maximum attempts exceeded. Try later.")
        return

    await execute_batch(user_id, base_url, cs, cl, is_tg_openmessage, freecheck)


async def prompt_resume_batch(user_id, message):
    freecheck = await chk_user(message, user_id)
    if freecheck == 1 and FREEMIUM_LIMIT == 0 and user_id not in OWNER_ID:
        from toxic.core.func import get_upgrade_premium_card
        text, kb = get_upgrade_premium_card(message.from_user if hasattr(message, "from_user") else None)
        await app.send_message(user_id, text, reply_markup=kb, parse_mode=ParseMode.HTML)
        return

    max_batch_size = FREEMIUM_LIMIT if freecheck == 1 else PREMIUM_LIMIT
    last_url = load_user_data(user_id, "last_batch_url")
    if not last_url:
        await app.send_message(user_id, "No saved batch progress found.")
        return

    base_url, cs, is_tg_openmessage = parse_batch_link_endpoint(last_url)
    if not base_url or not cs:
        await app.send_message(user_id, "Failed to parse saved batch link.")
        return

    # End link or Number of messages input
    cl = None
    for attempt in range(3):
        prompt_txt = (
            f"🎯 Resuming from message ID `{cs}`!\n\n"
            f"• **Option 1:** Send count (e.g. `50`)\n"
            f"• **Option 2:** Send End Post Link (e.g. `https://t.me/c/1234567890/150`)\n\n"
            f"> Max limit: `{max_batch_size}` messages"
        )
        end_input = await app.ask(user_id, prompt_txt)
        if not end_input or not end_input.text:
            continue
        text_val = end_input.text.strip()
        if text_val.isdigit():
            val = int(text_val)
            if 1 <= val <= max_batch_size:
                cl = val
                break
        else:
            _, end_id, _ = parse_batch_link_endpoint(text_val)
            if end_id:
                if end_id < cs:
                    cs, end_id = end_id, cs
                val = (end_id - cs) + 1
                if 1 <= val <= max_batch_size:
                    cl = val
                    break
        await app.send_message(
            user_id, 
            f"❌ Invalid count or end link. Please enter a valid number (1 to {max_batch_size}) or an end post link."
        )
    else:
        await app.send_message(user_id, "Maximum attempts exceeded. Try later.")
        return

    await execute_batch(user_id, base_url, cs, cl, is_tg_openmessage, freecheck)


def _format_batch_bar(pct: float, length: int = 10) -> str:
    filled = int(round((pct / 100.0) * length))
    filled = max(0, min(length, filled))
    return "▰" * filled + "▱" * (length - filled)


async def execute_batch(user_id, base_url, cs, cl, is_tg_openmessage, freecheck):
    can_proceed, response_message = await check_interval(user_id, freecheck)
    if not can_proceed:
        await app.send_message(user_id, response_message)
        return

    join_button = InlineKeyboardButton("📢 Updates Channel", url="https://t.me/+7R-7p7jVoz9mM2M1")
    stop_button = InlineKeyboardButton("🛑 Stop / Cancel Batch", callback_data=f"stop_batch_{user_id}")
    keyboard = InlineKeyboardMarkup([[stop_button], [join_button]])
    
    init_bar = "▱" * 10
    pin_msg = await app.send_message(
        user_id,
        f"⚡ **𝖡𝖠𝖳𝖢𝖧 𝖲𝖳𝖠𝖱𝖳𝖤𝖣** ⚡\n"
        f"━━━━━━━━━━━━━━━\n"
        f"📊 `[{init_bar}]` **0.0%**\n"
        f"🎯 **ID:** `{cs}` / `{cs + cl - 1}`\n"
        f"━━━━━━━━━━━━━━━\n"
        f"✨ **Extracted:** `0 / {cl}`\n"
        f"⏩ **Skipped:** `0`  •  ❌ **Failed:** `0`\n"
        f"🚀 **Speed:** `Starting...`\n"
        f"⏱️ `00:00:00`  •  ⏳ `Calculating...`\n"
        f"━━━━━━━━━━━━━━━",
        reply_markup=keyboard
    )
    try:
        await pin_msg.pin(both_sides=True)
    except Exception:
        pass

    batch_active_loops[user_id] = True
    batch_active_tasks[user_id] = asyncio.current_task()
    import toxic
    from toxic.core.mongo.db import save_bot_last_task, update_bot_last_task_progress, clear_bot_last_task
    bot_key = str(getattr(toxic, "BOT_ID", None) or "default")
    await save_bot_last_task(bot_key, "batch", user_id, {
        "base_url": base_url,
        "cs": cs,
        "cl": cl,
        "current_i": cs,
        "is_tg_openmessage": is_tg_openmessage,
        "freecheck": freecheck,
        "status_msg_id": getattr(pin_msg, "id", None),
    })
    userbot = None
    success_count = 0
    fail_count = 0
    skipped_count = 0
    last_processed_i = cs
    start_time_batch = time.time()
    last_ui_update = 0

    try:
        # Initialize userbot with strict 12s timeout so public batches never freeze at 0.0%
        _first_link = f"{base_url}/{cs}" if not is_tg_openmessage else f"{base_url}&message_id={cs}"
        _is_private_batch = any(x in _first_link for x in ['t.me/b/', 't.me/c/', 'tg://openmessage', 'telegram.me/c/', 'telegram.dog/c/'])
        try:
            userbot = await asyncio.wait_for(initialize_userbot(user_id), timeout=12.0)
        except Exception as ub_init_err:
            print(f"[Batch] Userbot init notice (private={_is_private_batch}): {ub_init_err}")
            userbot = None
        
        for i in range(cs, cs + cl):
            if user_id not in batch_active_loops or not batch_active_loops[user_id]:
                break
            last_processed_i = i
            
            if is_tg_openmessage:
                url = f"{base_url}&message_id={i}"
            else:
                url = f"{base_url}/{i}"
            link = url
            
            # Check link type and guarantee userbot connectivity (only block if private link!)
            is_special = any(x in link for x in ['t.me/b/', 't.me/c/', 'tg://openmessage', 'telegram.me/c/', 'telegram.dog/c/'])
            if is_special and (not userbot or not getattr(userbot, "is_connected", False)):
                try:
                    userbot = await asyncio.wait_for(initialize_userbot(user_id), timeout=12.0)
                except Exception:
                    userbot = None
                if not userbot:
                    fail_count += 1
                    continue
            
            # Save batch progress to MongoDB before processing so user can resume exactly here
            save_user_data(user_id, "last_batch_url", url)
            if (i - cs) % 5 == 0:
                await update_bot_last_task_progress(bot_key, user_id, {"current_i": i})
            
            try:
                # Process the message with silent turbo batch mode (zero spam status messages)
                res = await get_msg(userbot, user_id, None, link, 0, pin_msg, is_batch=True)
                if res is True:
                    success_count += 1
                elif res == "skipped":
                    skipped_count += 1
                else:
                    fail_count += 1
                # Micro yield to keep asyncio event loop responsive without delay
                await asyncio.sleep(0.01)
            except FloodWait as e:
                wait_time = int(getattr(e, 'value', getattr(e, 'seconds', 5))) + 1
                await asyncio.sleep(wait_time)
                try:
                    res = await get_msg(userbot, user_id, None, link, 0, pin_msg, is_batch=True)
                    if res is True:
                        success_count += 1
                    elif res == "skipped":
                        skipped_count += 1
                    else:
                        fail_count += 1
                except Exception:
                    fail_count += 1
            except Exception as e:
                print(f"Error at {i}: {e}")
                reconnected = False
                if is_special:
                    try:
                        userbot = await initialize_userbot(user_id)
                        if userbot and getattr(userbot, "is_connected", False):
                            await asyncio.sleep(0.5)
                            res = await get_msg(userbot, user_id, None, link, 0, pin_msg, is_batch=True)
                            if res is True:
                                success_count += 1
                                reconnected = True
                            elif res == "skipped":
                                skipped_count += 1
                                reconnected = True
                    except Exception as retry_err:
                        print(f"Batch retry error at {i}: {retry_err}")
                if not reconnected:
                    fail_count += 1
            
            # Live progress UI update every 1.5 seconds (or immediately on first/last items)
            now = time.time()
            done = success_count + fail_count + skipped_count
            if (now - last_ui_update >= 1.5) or done == cl or done == 1:
                last_ui_update = now
                elapsed_time = max(0.1, now - start_time_batch)
                speed = done / elapsed_time
                remaining_msgs = cl - done
                eta_seconds = max(0, int(remaining_msgs / speed)) if speed > 0 else 0
                eta_str = str(timedelta(seconds=eta_seconds))
                elapsed_str = str(timedelta(seconds=int(elapsed_time)))
                pct = (done / cl) * 100 if cl > 0 else 0
                bar = _format_batch_bar(pct, 10)
                clickable_url = url if url.startswith(('http://', 'https://', 'tg://')) else f"https://{url}"
                
                try:
                    await pin_msg.edit_text(
                        f"⚡ **𝖡𝖠𝖳𝖢𝖧 𝖨𝖭 𝖯𝖱𝖮𝖦𝖱𝖤𝖲𝖲** ⚡\n"
                        f"━━━━━━━━━━━━━━━\n"
                        f"📊 `[{bar}]` **{pct:.1f}%**\n"
                        f"🎯 **ID:** [{i}]({clickable_url}) / `{cs + cl - 1}`\n"
                        f"━━━━━━━━━━━━━━━\n"
                        f"✨ **Extracted:** `{success_count} / {cl}`\n"
                        f"⏩ **Skipped:** `{skipped_count}`  •  ❌ **Failed:** `{fail_count}`\n"
                        f"🚀 `{speed:.1f}/s`  •  ⏱️ `{elapsed_str}`  •  ⏳ `{eta_str}`\n"
                        f"━━━━━━━━━━━━━━━",
                        reply_markup=keyboard,
                        disable_web_page_preview=True
                    )
                except Exception:
                    pass

        final_status = "Completed" if batch_active_loops.get(user_id) else "Stopped"
        now = time.time()
        done = success_count + fail_count + skipped_count
        total_time_str = str(timedelta(seconds=int(now - start_time_batch)))
        avg_speed = done / max(0.1, now - start_time_batch)
        full_bar = "▰" * 10 if final_status == "Completed" else _format_batch_bar((done/cl)*100 if cl>0 else 0, 10)

        # If successfully completed, save the next URL index for subsequent batches
        if final_status == "Completed":
            if is_tg_openmessage:
                next_url = f"{base_url}&message_id={cs + cl}"
            else:
                next_url = f"{base_url}/{cs + cl}"
            save_user_data(user_id, "last_batch_url", next_url)
            
        await pin_msg.edit_text(
            f"🎉 **𝖡𝖠𝖳𝖢𝖧 {final_status.upper()}!** 🎉\n"
            f"━━━━━━━━━━━━━━━\n"
            f"📊 `[{full_bar}]` **{(done/cl)*100 if cl>0 else 100:.1f}%**\n"
            f"━━━━━━━━━━━━━━━\n"
            f"✨ **Extracted:** `{success_count}`\n"
            f"⏩ **Skipped:** `{skipped_count}`  •  ❌ **Failed:** `{fail_count}`\n"
            f"📦 **Scanned:** `{cl}`  •  ⏱️ `{total_time_str}`\n"
            f"⚡ **Avg Speed:** `{avg_speed:.1f} msgs/sec`\n"
            f"━━━━━━━━━━━━━━━",
            reply_markup=InlineKeyboardMarkup([[join_button]])
        )
        await app.send_message(user_id, f"🎉 Batch process {final_status.lower()}! ✨\nExtracted: {success_count} | Skipped: {skipped_count} | Failed: {fail_count}")
        if final_status.lower() == "completed" and freecheck == 1:
            upgrade_msg = (
                "⚡ **𝖴𝗉𝗀𝗋𝖺𝖽𝖾 𝗍𝗈 𝖯𝖱𝖮!** ⚡\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "✨ **𝖴𝗇𝗅𝗈𝖼𝗄 𝖯𝗋𝖾𝗆𝗂𝗎𝗆 𝖥𝖾𝖺𝗍𝗎𝗋𝖾𝗌:**\n"
                "• **𝖴𝗇𝗅𝗂𝗆𝗂𝗍𝖾𝖽 𝖡𝖺𝗍𝖼𝗁 𝖫𝗂𝗆𝗂𝗍𝗌** (5000+ files!)\n"
                "• **𝖲𝗎𝗉𝖾𝗋 𝖥𝖺𝗌𝗍 𝖯𝖺𝗋𝖺𝗅𝗅𝖾𝗅 𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝗂𝗀** 🚀\n"
                "• **𝖭𝗈 𝖠𝖽𝗌 & 𝖢𝗎𝗌𝗍𝗈𝗆 𝖡𝗋𝖺𝗇𝖽𝗂𝗇𝗀** 🏷️\n"
                "• **𝖣𝗂𝗋𝖾𝖼𝗍 𝖱𝖾𝗌𝖾𝗅𝗅𝖾𝗋 𝖲𝗎𝗉𝗉𝗈𝗋𝗍** 👑\n\n"
                "👉 Use `/plans` to view details & upgrade today!"
            )
            buttons = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📋 See Plans", callback_data="see_plan")],
                    [InlineKeyboardButton("💬 Contact Now", url="https://t.me/CrazyxDeveloper_Bot")],
                ]
            )
            await app.send_message(user_id, upgrade_msg, reply_markup=buttons)
        
        if final_status.lower() == "completed":
            target_chat_id = get_target_chat_id(user_id)
            user_data = await db.get_data(user_id) or {}
            boss_enabled = user_data.get("boss_alert", True)
            if boss_enabled and target_chat_id and target_chat_id != user_id:
                chat_id = target_chat_id
                topic_id = None
                if isinstance(chat_id, str) and '/' in chat_id:
                    try:
                        parts = chat_id.split('/', 1)
                        chat_id = int(parts[0])
                        topic_id = int(parts[1])
                    except Exception:
                        pass
                try:
                    if await should_show_boss_header(user_id):
                        _done_txt = f"> **✅ 𝗖ꪮ𝗺𝗽𝗹𝗲𝘁𝗲 𝗛ꪮ 𝗚𝘆𝗮 𝗕ꪮ$$ 😎**\n> **Forwarded/Copied:** `{success_count}` | **Skipped:** `{skipped_count}` | **Failed:** `{fail_count}`"
                    else:
                        _done_txt = f"> **✅ Done!**\n> **Forwarded/Copied:** `{success_count}` | **Skipped:** `{skipped_count}` | **Failed:** `{fail_count}`"
                    await app.send_message(chat_id, _done_txt, reply_to_message_id=topic_id)
                except Exception as e:
                    print(f"Failed to send complete message to target chat: {e}")

    except asyncio.CancelledError:
        # If batch_active_loops[user_id] is False, user manually cancelled -> stop cleanly & update card immediately!
        if not batch_active_loops.get(user_id, False):
            was_interrupted = False
            now_c = time.time()
            done_c = success_count + fail_count + skipped_count
            t_str = str(timedelta(seconds=int(now_c - start_time_batch)))
            try:
                await pin_msg.unpin()
            except Exception:
                pass
            try:
                await pin_msg.edit_text(
                    f"🛑 **𝖡𝖠𝖳𝖢𝖧 𝖲𝖳𝖮𝖯𝖯𝖤𝖣!** 🛑\n"
                    f"━━━━━━━━━━━━━━━\n"
                    f"⏹️ **Stopped At ID:** `{last_processed_i}`\n"
                    f"✨ **Extracted:** `{success_count}`\n"
                    f"⏩ **Skipped:** `{skipped_count}`  •  ❌ **Failed:** `{fail_count}`\n"
                    f"⏱️ **Time:** `{t_str}`\n"
                    f"💾 *Progress saved — use /batch to resume from here anytime.*",
                    reply_markup=InlineKeyboardMarkup([[join_button]])
                )
            except Exception:
                pass
        else:
            was_interrupted = True
            raise
    except Exception as e:
        await app.send_message(user_id, f"Critical Error: {e}")
    finally:
        batch_active_loops.pop(user_id, None)
        batch_active_tasks.pop(user_id, None)
        if not locals().get("was_interrupted", False):
            try:
                await clear_bot_last_task(bot_key, user_id, "completed" if locals().get("final_status") == "Completed" else "stopped")
            except Exception:
                pass


_BOSS_USERS_CACHE = {"val": False, "exp": 0.0}

async def should_show_boss_header(user_id: int) -> bool:
    """Returns True for Admins/Owners always; for other users follows owner's /bossusers toggle (default OFF)."""
    from toxic.core.mongo.db import is_admin_or_owner
    if is_admin_or_owner(user_id):
        return True
    now = time.time()
    if now < _BOSS_USERS_CACHE["exp"]:
        return _BOSS_USERS_CACHE["val"]
    try:
        doc = await db.db.find_one({"_id": "global_boss_alert_users"})
        val = bool(doc.get("enabled", False)) if doc else False
    except Exception:
        val = False
    _BOSS_USERS_CACHE["val"] = val
    _BOSS_USERS_CACHE["exp"] = now + 10.0
    return val


@app.on_message(filters.command(["bossusers", "bossglobal", "bossmode", "togglebossusers"]))
async def toggle_boss_users_owner_command(_, message: Message):
    """Owner-only toggle for 'Complete Ho Gya Boss' header on non-admin users (ON/OFF)."""
    from toxic.core.mongo.db import is_owner
    user_id = message.from_user.id if message.from_user else message.chat.id
    if not is_owner(user_id):
        await message.reply_text("⛔ Only Bot Owners can use `/bossusers`.")
        return

    doc = await db.db.find_one({"_id": "global_boss_alert_users"}) or {}
    current = bool(doc.get("enabled", False))

    arg = message.command[1].strip().lower() if len(message.command) >= 2 else ""
    if arg in ("on", "true", "1", "enable"):
        new_val = True
    elif arg in ("off", "false", "0", "disable"):
        new_val = False
    else:
        new_val = not current

    await db.db.update_one(
        {"_id": "global_boss_alert_users"},
        {"$set": {"enabled": new_val}},
        upsert=True,
    )
    _BOSS_USERS_CACHE["val"] = new_val
    _BOSS_USERS_CACHE["exp"] = time.time() + 10.0

    badge = "🟢 ON (All Users)" if new_val else "🔴 OFF (Admins/Owners Only)"
    detail = (
        "Sabhi users ko completion pe <i>Complete Ho Gya Boss 😎</i> jayega."
        if new_val
        else "Sirf <b>Admins/Owners</b> ko <i>Complete Ho Gya Boss 😎</i> jayega; baaki users ko normal <b>✅ Done</b> + stats jayega."
    )
    await message.reply_text(
        f"👑 <b>OWNER SETTING: BOSS COMPLETION HEADER</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ <b>Status:</b> <code>{badge}</code>\n\n"
        f"• {detail}\n\n"
        f"<i>Toggle: <code>/bossusers</code> | <code>/bossusers on</code> | <code>/bossusers off</code></i>",
        parse_mode=ParseMode.HTML,
    )


@app.on_message(filters.command(["boss", "toggleboss", "bossalert"]))
async def toggle_boss_alert_command(_, message: Message):
    """Allows user to toggle the 'Complete Ho Gya Boss' completion message ON/OFF."""
    user_id = message.from_user.id if message.from_user else message.chat.id
    user_data = await db.get_data(user_id) or {}
    current_status = user_data.get("boss_alert", True)
    new_status = not current_status
    await db.db.update_one({"_id": user_id}, {"$set": {"boss_alert": new_status}}, upsert=True)

    status_badge = "🟢 TURNED ON (Active)" if new_status else "🔴 TURNED OFF (Silent Mode)"
    info_text = (
        f"😎 <b>COMPLETION ALERT SETTING</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⚡ <b>Status:</b> <code>{status_badge}</code>\n\n"
        f"• <b>Notification:</b> {'Batch & Mirror complete hone par target chat me <i>Complete Ho Gya Boss</i> message bheja jayega ✅' if new_status else 'Target chat me koi bhi completion message nahi bheja jayega ❌ (Bilkul Silent)'}\n\n"
        f"👉 <i>Setting change karne ke liye dubara <code>/boss</code> send karein.</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    await message.reply_text(info_text, parse_mode=ParseMode.HTML)



@app.on_callback_query(filters.regex(r"^(resume_batch|new_batch)$"))
async def batch_choice_callback(_, query):
    user_id = query.from_user.id
    action = query.data
    await query.answer()
    try:
        await query.message.delete()
    except Exception:
        pass

    if action == "resume_batch":
        await prompt_resume_batch(user_id, query.message)
    elif action == "new_batch":
        await prompt_new_batch(user_id, query.message)

@app.on_callback_query(filters.regex(r"stop_batch_(\d+)"))
async def stop_batch_callback(_, query):
    user_id = int(query.matches[0].group(1))
    if query.from_user.id != user_id:
        return await query.answer("This is not your process!", show_alert=True)
    
    if user_id in batch_active_loops or user_id in batch_active_tasks:
        stop_user_active_batch(user_id)
        await query.answer("🛑 Batch stopped instantly!", show_alert=True)
        try:
            await query.message.edit_text(
                "🛑 **Batch Stopped Instantly!**\n"
                "━━━━━━━━━━━━━━━\n"
                "💾 Checkpoint safely saved up to last completed item.",
                reply_markup=None
            )
        except Exception:
            pass
    else:
        await query.answer("No active batch process found.", show_alert=True)

@app.on_message(filters.command(["cancel", "stop", "cancel_mirror", "stop_mirror"]))
async def stop_batch_command(_, message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    
    # 1. Stop ONLY this user's active batch processes IMMEDIATELY (cancels running task too!)
    stop_user_active_batch(user_id)

    # 2. Stop ONLY this user's topic mirror and extraction tasks
    stopped_mirrors = 0
    try:
        from toxic.modules.topic_mirror import stop_user_active_mirror
        if stop_user_active_mirror(user_id):
            stopped_mirrors = 1
    except Exception as e:
        print(f"Error stopping user mirror: {e}")

    # 3. Stop ONLY this user's range forwarder task
    try:
        from toxic.modules.range_forwarder import active_range_jobs
        if user_id in active_range_jobs and isinstance(active_range_jobs[user_id], dict):
            active_range_jobs[user_id]["running"] = False
    except Exception:
        pass

    stop_card = (
        "<blockquote>🛑 <b>Your Active Tasks Stopped Successfully!</b></blockquote>\n\n"
        "✨ <b>Status:</b> Your task (Topic Mirror, Batch, Downloads) has been aborted\n"
        "💾 <b>Checkpoints:</b> Safely preserved in database!\n\n"
        "<i>Aapke alawa dusre users ke tasks bilkul safe aur uninterrupted chalte rahenge.</i>"
    )
    await message.reply_text(stop_card, parse_mode=ParseMode.HTML)


@app.on_message(filters.command(["stopall", "cancelall"]))
async def stop_all_command(_, message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    from config import OWNER_ID
    owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
    if user_id not in owner_list and str(user_id) not in [str(o) for o in owner_list]:
        await message.reply("⛔ <b>Access Denied:</b> This command is restricted to Bot Owners only.", parse_mode=ParseMode.HTML)
        return

    # Emergency owner stop across all users
    for uid in list(users_loop.keys()):
        users_loop[uid] = False
    for uid in list(batch_active_loops.keys()):
        batch_active_loops[uid] = False

    try:
        from toxic.modules.topic_mirror import stop_all_active_mirrors
        stop_all_active_mirrors()
    except Exception as e:
        print(f"Error stopping all mirrors: {e}")

    try:
        from toxic.modules.range_forwarder import active_range_jobs
        for uid in list(active_range_jobs.keys()):
            active_range_jobs[uid]["running"] = False
    except Exception:
        pass

    await message.reply("🛑 <b>[OWNER ACTION] All active tasks across all users have been stopped.</b>", parse_mode=ParseMode.HTML)


def _parse_lock_target(raw_input: str):
    """Parses a channel ID, @username, or t.me link into normalized target string/int."""
    s = raw_input.strip().split("?")[0].rstrip("/")
    if "t.me/c/" in s:
        parts = [p for p in s.split("/") if p]
        idx = parts.index("c")
        if idx + 1 < len(parts) and parts[idx + 1].isdigit():
            return int("-100" + parts[idx + 1])
    elif "t.me/" in s or "telegram.me/" in s or "telegram.dog/" in s:
        dom = "t.me/" if "t.me/" in s else "telegram.me/" if "telegram.me/" in s else "telegram.dog/"
        parts = [p for p in s.split(dom)[1].split("/") if p]
        if parts:
            return parts[0].lstrip("@")
    if s.lstrip("-").isdigit():
        if s.startswith("-100"):
            return int(s)
        elif s.startswith("-"):
            return int(s)
        else:
            return int("-100" + s)
    return s.lstrip("@")


@app.on_message(filters.command(["lock", "unlock", "locked"]) & filters.private)
async def universal_channel_lock_cmd(client, message: Message):
    user_id = message.from_user.id if message.from_user else message.chat.id
    owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
    if user_id not in owner_list and str(user_id) not in [str(o) for o in owner_list]:
        return await message.reply("⛔ Only Bot Owners can use `/lock`, `/unlock`, or `/locked`.")

    cmd = (message.command[0] or "").lower()
    from toxic.core.get_func import collection as lock_col, _normalize_lock_keys

    if cmd == "locked":
        docs = list(lock_col.find({"channel_id": {"$exists": True}}))
        if not docs:
            return await message.reply("🔓 **No channels/groups are currently locked.**")
        lines = []
        for idx, d in enumerate(docs, 1):
            cid = d.get("channel_id")
            uname = f" (@{d['username']})" if d.get("username") else ""
            lines.append(f"{idx}. `{cid}`{uname}")
        return await message.reply("🛡️ **Locked Channels / Groups (Global Across All Bots):**\n\n" + "\n".join(lines))

    if len(message.command) < 2:
        return await message.reply(f"⚠️ Usage: `/{cmd} <channel_id | @username | post_link>`")

    target = _parse_lock_target(message.command[1])
    resolved_id = target
    resolved_uname = None
    try:
        chat_obj = await client.get_chat(target)
        resolved_id = chat_obj.id
        resolved_uname = getattr(chat_obj, "username", None)
    except Exception:
        pass

    if cmd == "lock":
        existing = lock_col.find_one({"channel_id": resolved_id})
        if existing:
            return await message.reply(f"🔒 `{resolved_id}` is **already locked** across all bots & users!")
        doc = {"channel_id": resolved_id}
        if resolved_uname:
            doc["username"] = resolved_uname
        lock_col.insert_one(doc)
        uname_str = f" (@{resolved_uname})" if resolved_uname else ""
        return await message.reply(
            f"🛡️ **Channel / Group Locked Globally!**\n"
            f"━━━━━━━━━━━━━━━\n"
            f"🆔 **Target:** `{resolved_id}`{uname_str}\n"
            f"🚫 Blocked for **ALL users** (Free, Paid, Premium, Mirror) across **ALL bots**!"
        )
    else:
        keys = _normalize_lock_keys(target) | _normalize_lock_keys(resolved_id)
        if resolved_uname:
            keys |= _normalize_lock_keys(resolved_uname)
        removed = 0
        for d in list(lock_col.find({"channel_id": {"$exists": True}})):
            d_keys = _normalize_lock_keys(d.get("channel_id")) | _normalize_lock_keys(d.get("username"))
            if keys & d_keys:
                lock_col.delete_one({"_id": d["_id"]})
                removed += 1
        if removed:
            return await message.reply(f"🔓 **Unlocked `{target}`** ({removed} entry removed across all bots).")
        return await message.reply(f"ℹ️ `{target}` was not in the locked list.")
