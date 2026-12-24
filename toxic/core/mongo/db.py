# ---------------------------------------------------
# File Name: db.py
# Description: A Pyrogram bot for downloading files from Telegram channels or groups 
#              and uploading them back to Telegram.
# Author: Gagan



# Created: 2025-01-11
# Last Modified: 2025-01-11
# Version: 2.0.5
# License: MIT License
# ---------------------------------------------------

import datetime
from config import MONGO_DB
from motor.motor_asyncio import AsyncIOMotorClient as MongoCli

mongo = MongoCli(MONGO_DB)
db = mongo.user_data
db = db.users_data_db

async def get_data(user_id):
    x = await db.find_one({"_id": user_id})
    return x

async def set_thumbnail(user_id, thumb):
    data = await get_data(user_id)
    if data and data.get("_id"):
        await db.update_one({"_id": user_id}, {"$set": {"thumb": thumb}})
    else:
        await db.insert_one({"_id": user_id, "thumb": thumb})

async def set_caption(user_id, caption):
    data = await get_data(user_id)
    if data and data.get("_id"):
        await db.update_one({"_id": user_id}, {"$set": {"caption": caption}})
    else:
        await db.insert_one({"_id": user_id, "caption": caption})

async def replace_caption(user_id, replace_txt, to_replace):
    data = await get_data(user_id)
    if data and data.get("_id"):
        await db.update_one({"_id": user_id}, {"$set": {"replace_txt": replace_txt, "to_replace": to_replace}})
    else:
        await db.insert_one({"_id": user_id, "replace_txt": replace_txt, "to_replace": to_replace})

def get_current_bot_name() -> str:
    try:
        from toxic import app
        if getattr(app, "me", None) and app.me.username:
            return app.me.username
    except Exception:
        pass
    return "default_bot"

async def get_user_session(user_id: int, bot_name: str = None, allow_fallback: bool = True):
    """Retrieves session string. Seamlessly shares session across all bots or fallbacks cleanly."""
    if not bot_name:
        bot_name = get_current_bot_name()
    data = await get_data(user_id)
    if not data:
        return None
    sessions = data.get("sessions")
    if isinstance(sessions, dict):
        if bot_name in sessions and sessions[bot_name]:
            return sessions[bot_name]
        if allow_fallback:
            # Fallback to any valid session saved by another bot
            for b_name, s_val in sessions.items():
                if s_val:
                    return s_val
    return data.get("session") if allow_fallback else None

async def set_session(user_id, session, bot_name: str = None):
    """Saves session with dedicated per-bot partition and shared fallback so all bots can access it."""
    if not bot_name:
        bot_name = get_current_bot_name()
    data = await get_data(user_id)
    update_doc = {
        "session": session,
        f"sessions.{bot_name}": session,
        "assigned_bot": bot_name
    }
    if data and data.get("_id"):
        await db.update_one({"_id": user_id}, {"$set": update_doc})
    else:
        init_doc = {"_id": user_id, "session": session, "sessions": {bot_name: session}, "assigned_bot": bot_name}
        await db.insert_one(init_doc)

async def remove_user_session(user_id, bot_name: str = None):
    """Removes user session for a specific bot without wiping the shared session for other bots."""
    if not bot_name:
        bot_name = get_current_bot_name()
    try:
        data = await get_data(user_id)
        if not data:
            return
        sessions = data.get("sessions", {})
        if isinstance(sessions, dict):
            remaining = {k: v for k, v in sessions.items() if k != bot_name and v}
        else:
            remaining = {}
        
        # If no other bot sessions remain, wipe session as well
        if not remaining:
            await db.update_one(
                {"_id": user_id},
                {"$unset": {f"sessions.{bot_name}": "", "session": ""}}
            )
        else:
            # Promote another remaining session to global session so other bots keep working
            next_session = next(iter(remaining.values()))
            await db.update_one(
                {"_id": user_id},
                {
                    "$unset": {f"sessions.{bot_name}": ""},
                    "$set": {"session": next_session}
                }
            )
    except Exception:
        pass

async def clean_words(user_id, new_clean_words):
    data = await get_data(user_id)
    if data and data.get("_id"):
        existing_words = data.get("clean_words", [])
        if existing_words is None:
            existing_words = []
        updated_words = list(set(existing_words + new_clean_words))
        await db.update_one({"_id": user_id}, {"$set": {"clean_words": updated_words}})
    else:
        await db.insert_one({"_id": user_id, "clean_words": new_clean_words})

async def remove_clean_words(user_id, words_to_remove):
    data = await get_data(user_id)
    if data and data.get("_id"):
        existing_words = data.get("clean_words", [])
        updated_words = [word for word in existing_words if word not in words_to_remove]
        await db.update_one({"_id": user_id}, {"$set": {"clean_words": updated_words}})
    else:
        await db.insert_one({"_id": user_id, "clean_words": []})

async def set_channel(user_id, chat_id):
    data = await get_data(user_id)
    if data and data.get("_id"):
        await db.update_one({"_id": user_id}, {"$set": {"chat_id": chat_id, "target_chat_id": chat_id}})
    else:
        await db.insert_one({"_id": user_id, "chat_id": chat_id, "target_chat_id": chat_id})

async def all_words_remove(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"clean_words": None}})

async def remove_thumbnail(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"thumb": None}})

async def remove_caption(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"caption": None}})

async def remove_replace(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"replace_txt": None, "to_replace": None}})
 
async def remove_session(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"session": None}})

async def remove_channel(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"chat_id": None, "target_chat_id": None}})

async def set_filter(user_id, media_type, status):
    data = await get_data(user_id)
    if data and data.get("_id"):
        filters = data.get("filters", {})
        filters[media_type] = status
        await db.update_one({"_id": user_id}, {"$set": {"filters": filters}})
    else:
        await db.insert_one({"_id": user_id, "filters": {media_type: status}})

async def delete_session(user_id):
    """Delete the session associated with the given user_id from the database."""
    await db.update_one({"_id": user_id}, {"$unset": {"session": ""}})

async def update_data(user_id, update_dict):
    data = await get_data(user_id)
    if data and data.get("_id"):
        await db.update_one({"_id": user_id}, {"$set": update_dict})
    else:
        update_dict["_id"] = user_id
        await db.insert_one(update_dict)

mappings_db = mongo.user_data.forward_mappings

async def add_forward_mapping(user_id, target_chat_id):
    await mappings_db.update_one(
        {"_id": user_id},
        {"$set": {"target_chat_id": target_chat_id}},
        upsert=True
    )

async def remove_forward_mapping(user_id):
    await mappings_db.delete_one({"_id": user_id})

async def get_forward_mapping(user_id):
    doc = await mappings_db.find_one({"_id": user_id})
    return doc.get("target_chat_id") if doc else None

async def get_all_forward_mappings():
    cursor = mappings_db.find({})
    results = []
    async for doc in cursor:
        results.append((doc["_id"], doc["target_chat_id"]))
    return results

async def load_all_thumbnails(thumbnail_dir):
    try:
        import os
        cursor = db.find({"thumb": {"$ne": None}})
        count = 0
        async for user_data in cursor:
            user_id = user_data.get("_id")
            thumb_data = user_data.get("thumb")
            if user_id and isinstance(thumb_data, (bytes, bytearray)):
                path = os.path.join(thumbnail_dir, f"{user_id}.jpg")
                with open(path, "wb") as f:
                    f.write(thumb_data)
                count += 1
        print(f"[INFO] Restored {count} custom thumbnails from MongoDB.")
    except Exception as e:
        print(f"[ERROR] Failed to restore custom thumbnails: {e}")

# Settings database helpers for global configs (e.g. auth channel)
settings_db = mongo.user_data.settings

async def get_auth_channels():
    doc = await settings_db.find_one({"_id": "auth_channels_list"})
    if doc:
        return doc.get("chat_ids", [])
    old = await settings_db.find_one({"_id": "auth_channel"})
    if old and old.get("chat_id"):
        return [old.get("chat_id")]
    return []

async def add_auth_channel(chat_id):
    channels = await get_auth_channels()
    if chat_id not in channels:
        channels.append(chat_id)
        await settings_db.update_one(
            {"_id": "auth_channels_list"},
            {"$set": {"chat_ids": channels}},
            upsert=True
        )

async def remove_auth_channel(chat_id):
    channels = await get_auth_channels()
    if chat_id in channels:
        channels.remove(chat_id)
        await settings_db.update_one(
            {"_id": "auth_channels_list"},
            {"$set": {"chat_ids": channels}},
            upsert=True
        )

async def clear_auth_channels():
    await settings_db.update_one(
        {"_id": "auth_channels_list"},
        {"$set": {"chat_ids": []}},
        upsert=True
    )
    await settings_db.delete_one({"_id": "auth_channel"})

async def set_bio_channel(chat_id):
    await settings_db.update_one(
        {"_id": "bio_channel"},
        {"$set": {"chat_id": chat_id}},
        upsert=True
    )

async def get_bio_channel():
    doc = await settings_db.find_one({"_id": "bio_channel"})
    return doc.get("chat_id") if doc else None

async def set_log_channel(chat_id):
    await settings_db.update_one(
        {"_id": "log_channel"},
        {"$set": {"chat_id": chat_id}},
        upsert=True
    )

async def get_log_channel():
    doc = await settings_db.find_one({"_id": "log_channel"})
    return doc.get("chat_id") if doc else None

# Ban / Unban helpers
async def ban_user(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"banned": True}}, upsert=True)

async def unban_user(user_id):
    await db.update_one({"_id": user_id}, {"$set": {"banned": False}}, upsert=True)

async def is_user_banned(user_id):
    x = await db.find_one({"_id": user_id})
    return x.get("banned", False) if x else False

# ─── Dynamic Bot Admins Collection & In-Memory Sync ───
admins_db = mongo.user_data.admins_collection
BOT_ADMINS = set()

async def load_all_admins():
    global BOT_ADMINS
    try:
        cursor = admins_db.find({})
        admins = set()
        async for doc in cursor:
            adm_id = doc.get("user_id") or doc.get("_id")
            if adm_id:
                try:
                    admins.add(int(adm_id))
                except ValueError:
                    pass
        BOT_ADMINS = admins
        return BOT_ADMINS
    except Exception as e:
        print(f"[ERROR] Failed to load admins from MongoDB: {e}")
        return BOT_ADMINS

async def add_admin_db(user_id: int):
    global BOT_ADMINS
    user_id = int(user_id)
    BOT_ADMINS.add(user_id)
    await admins_db.update_one(
        {"_id": user_id},
        {"$set": {"user_id": user_id, "added_at": datetime.datetime.utcnow()}},
        upsert=True
    )

async def remove_admin_db(user_id: int):
    global BOT_ADMINS
    user_id = int(user_id)
    BOT_ADMINS.discard(user_id)
    await admins_db.delete_one({"_id": user_id})
    await admins_db.delete_one({"user_id": user_id})

async def get_all_admins_db():
    global BOT_ADMINS
    if not BOT_ADMINS:
        await load_all_admins()
    return list(BOT_ADMINS)

def is_admin_or_owner(user_id) -> bool:
    if not user_id:
        return False
    from config import OWNER_ID
    owner_list = OWNER_ID if isinstance(OWNER_ID, (list, tuple, set)) else [OWNER_ID]
    uid_str = str(user_id).strip()
    try:
        uid_int = int(user_id)
    except Exception:
        uid_int = None

    for o in owner_list:
        if o is not None:
            if str(o).strip() == uid_str or (uid_int is not None and o == uid_int):
                return True

    for a in BOT_ADMINS:
        if a is not None:
            if str(a).strip() == uid_str or (uid_int is not None and a == uid_int):
                return True

    return False

def is_owner(user_id) -> bool:
    if not user_id:
        return False
    from config import OWNER_ID
    owner_list = OWNER_ID if isinstance(OWNER_ID, (list, tuple, set)) else [OWNER_ID]
    uid_str = str(user_id).strip()
    try:
        uid_int = int(user_id)
    except Exception:
        uid_int = None

    for o in owner_list:
        if o is not None:
            if str(o).strip() == uid_str or (uid_int is not None and o == uid_int):
                return True
    return False

from pyrogram import filters

async def _admin_filter_func(_, __, update):
    user = getattr(update, "from_user", None) or getattr(update, "sender_chat", None)
    if not user:
        return False
    global BOT_ADMINS
    if not BOT_ADMINS:
        try:
            await load_all_admins()
        except Exception:
            pass
    return is_admin_or_owner(user.id)

admin_filter = filters.create(_admin_filter_func)

async def _owner_filter_func(_, __, update):
    user = getattr(update, "from_user", None) or getattr(update, "sender_chat", None)
    if not user:
        return False
    return is_owner(user.id)

owner_filter = filters.create(_owner_filter_func)


# Collection for global broadcast configuration settings
config_db = mongo.user_data.global_config

async def get_broadcast_config():
    doc = await config_db.find_one({"_id": "scheduled_broadcast"})
    if not doc:
        default = {
            "_id": "scheduled_broadcast",
            "message": "Hello! This is a scheduled broadcast message.",
            "interval_mins": 60,
            "is_active": False,
            "last_run": None,
            "delete_after_mins": 0,
            "max_runs": 0,
            "run_count": 0
        }
        await config_db.insert_one(default)
        return default
    return doc

async def update_broadcast_config(update_dict):
    await config_db.update_one(
        {"_id": "scheduled_broadcast"},
        {"$set": update_dict},
        upsert=True
    )

# Collection for tracking auto-deletion of sent broadcast messages
deletions_db = mongo.user_data.scheduled_broadcast_deletions

async def add_broadcast_deletion(chat_id, message_id, delete_at):
    await deletions_db.insert_one({
        "chat_id": chat_id,
        "message_id": message_id,
        "delete_at": delete_at
    })

async def get_pending_deletions():
    cursor = deletions_db.find({})
    deletions = []
    async for doc in cursor:
        deletions.append(doc)
    return deletions

async def remove_broadcast_deletion(doc_id):
    await deletions_db.delete_one({"_id": doc_id})

# Collection for tracking chats (groups/channels) where the bot is active
joined_chats_db = mongo.user_data.joined_chats

async def add_joined_chat(chat_id, title, chat_type=None):
    update_data = {"title": title, "updated_at": datetime.datetime.now()}
    if chat_type:
        update_data["chat_type"] = chat_type
    await joined_chats_db.update_one(
        {"_id": chat_id},
        {"$set": update_data},
        upsert=True
    )

async def get_all_joined_chats():
    cursor = joined_chats_db.find({})
    chats = []
    async for doc in cursor:
        chats.append({
            "chat_id": doc["_id"],
            "title": doc.get("title", "Unknown"),
            "chat_type": doc.get("chat_type")
        })
    return chats

async def remove_joined_chat(chat_id):
    await joined_chats_db.delete_one({"_id": chat_id})

async def get_all_broadcast_chats():
    """
    Aggregates all unique known groups, supergroups, and channels where the bot is added
    (from joined_chats_db, mirror_db target groups, forward mappings, auth_channels, and log channel).
    Only includes actual groups/channels (cid < 0) and guarantees no duplicates.
    """
    chat_map = {}
    
    # 1. From joined_chats_db (strictly where bot presence/join was recorded)
    try:
        async for doc in joined_chats_db.find({}):
            cid = doc.get("_id") or doc.get("chat_id")
            try:
                cid = int(cid)
            except Exception:
                continue
            if cid < 0:
                title = doc.get("title", "Group/Channel")
                c_type = doc.get("chat_type")
                chat_map[cid] = {"chat_id": cid, "title": title, "chat_type": c_type}
    except Exception as e:
        print(f"[DB] Error loading joined_chats: {e}")

    # 2. From topic mirror target groups (where the bot is added as admin to mirror files)
    try:
        async for doc in mirror_db.find({}):
            tgt = doc.get("tgt_chat_id")
            if tgt:
                try:
                    tgt = int(tgt)
                except Exception:
                    continue
                if tgt < 0 and tgt not in chat_map:
                    title = doc.get("tgt_title", f"Mirror Target {tgt}")
                    chat_map[tgt] = {"chat_id": tgt, "title": title, "chat_type": "supergroup"}
    except Exception as e:
        pass

    # 3. From forward mappings target chats
    try:
        async for doc in mappings_db.find({}):
            tgt = doc.get("target_chat_id")
            if tgt:
                try:
                    tgt = int(tgt)
                except Exception:
                    continue
                if tgt < 0 and tgt not in chat_map:
                    chat_map[tgt] = {"chat_id": tgt, "title": f"Forward Target {tgt}", "chat_type": "supergroup"}
    except Exception as e:
        pass

    # 4. From auth channels & log channel (always categorized as channel)
    try:
        auth_list = await get_auth_channels()
        for ac in auth_list:
            try:
                ac = int(ac)
            except Exception:
                continue
            if ac < 0:
                if ac in chat_map:
                    chat_map[ac]["chat_type"] = "channel"
                else:
                    chat_map[ac] = {"chat_id": ac, "title": f"Auth Channel {ac}", "chat_type": "channel"}
        
        log_ch = await get_log_channel()
        if log_ch:
            try:
                log_ch = int(log_ch)
            except Exception:
                pass
            if isinstance(log_ch, int) and log_ch < 0:
                if log_ch in chat_map:
                    chat_map[log_ch]["chat_type"] = "channel"
                else:
                    chat_map[log_ch] = {"chat_id": log_ch, "title": f"Log Channel {log_ch}", "chat_type": "channel"}
    except Exception as e:
        pass

    return list(chat_map.values())



async def get_all_active_userbots():
    """
    Returns a list of active/usable userbot clients:
    1. Pre-configured pro_clients (from STRINGS in config)
    2. Owner's userbot session from MongoDB (fast startup with timeout)
    """
    from config import API_ID, API_HASH, OWNER_ID
    from pyrogram import Client

    clients = []
    
    # 1. Add started pro_clients
    try:
        from toxic import pro_clients
        for pc in pro_clients:
            if getattr(pc, "is_connected", False):
                clients.append(pc)
    except Exception:
        pass

    # 2. Add shared client
    try:
        from toxic.core.get_func import get_client
        sc = get_client()
        if sc and sc not in clients and getattr(sc, "is_connected", False):
            clients.append(sc)
    except Exception:
        pass

    # 3. Add owner userbot session from userbot_manager if active in this bot process
    try:
        from toxic.core.userbot_manager import get_active_userbot_sync
        owner_list = OWNER_ID if isinstance(OWNER_ID, list) else [OWNER_ID]
        for oid in owner_list:
            if not oid:
                continue
            try:
                oid_int = int(oid)
            except ValueError:
                continue
            active_ub = get_active_userbot_sync(oid_int)
            if active_ub and getattr(active_ub, "is_connected", False) and active_ub not in clients:
                clients.append(active_ub)
    except Exception as e:
        print(f"[DB] Error loading userbot pool: {e}")

    return clients



# Collection for persistent topic mirror mappings & checkpoints
mirror_db = mongo.user_data.topic_mirror_sessions

def _get_chat_id_variants(chat_id):
    """Generates all possible integer and string representations for Telegram chat/channel IDs to guarantee 100% cross-bot compatibility."""
    if not chat_id:
        return []
    s = str(chat_id).strip()
    raw = s.replace("-100", "").replace("-", "")
    variants = set()
    if raw.isdigit():
        r_int = int(raw)
        variants.add(r_int)
        variants.add(-r_int)
        variants.add(int(f"-100{raw}"))
        variants.add(raw)
        variants.add(f"-{raw}")
        variants.add(f"-100{raw}")
    else:
        variants.add(s)
    return list(variants)

def _canonical_tg_id(chat_id) -> int:
    """Returns canonical -100 integer ID for consistent indexing."""
    if not chat_id:
        return 0
    s = str(chat_id).strip()
    raw = s.replace("-100", "").replace("-", "")
    if raw.isdigit():
        return int(f"-100{raw}")
    try:
        return int(chat_id)
    except Exception:
        return chat_id

async def get_mirror_session(src_chat_id, tgt_chat_id):
    """Retrieves saved topic mappings and progress across ALL bots and chat ID representations."""
    try:
        s_vars = _get_chat_id_variants(src_chat_id)
        t_vars = _get_chat_id_variants(tgt_chat_id)
        id_list = [f"{s}_{t}" for s in s_vars for t in t_vars]

        doc = await mirror_db.find_one({
            "$or": [
                {"_id": {"$in": id_list}},
                {"src_chat_id": {"$in": s_vars}, "tgt_chat_id": {"$in": t_vars}}
            ]
        })
        return doc if doc else {}
    except Exception as e:
        print(f"[MongoDB] get_mirror_session error: {e}")
        return {}

async def save_mirror_topic_mapping(src_chat_id, tgt_chat_id, src_topic_id, tgt_topic_id, title):
    """Saves or updates a topic mapping between source and target, updating existing session if present."""
    try:
        s_canon = _canonical_tg_id(src_chat_id)
        t_canon = _canonical_tg_id(tgt_chat_id)
        st_id = int(src_topic_id)
        tt_id = int(tgt_topic_id)
        key = f"topics.{str(st_id)}"

        existing = await get_mirror_session(src_chat_id, tgt_chat_id)
        target_doc_id = existing.get("_id") if existing else f"{s_canon}_{t_canon}"

        await mirror_db.update_one(
            {"_id": target_doc_id},
            {
                "$set": {
                    "src_chat_id": s_canon,
                    "tgt_chat_id": t_canon,
                    f"{key}.src_topic_id": st_id,
                    f"{key}.tgt_topic_id": tt_id,
                    f"{key}.title": str(title),
                    "updated_at": datetime.datetime.now()
                }
            },
            upsert=True
        )
    except Exception as e:
        print(f"[MongoDB] save_mirror_topic_mapping error: {e}")

async def update_mirror_topic_checkpoint(src_chat_id, tgt_chat_id, src_topic_id, last_msg_id):
    """Updates the highest message ID copied for a topic across all variants."""
    try:
        s_canon = _canonical_tg_id(src_chat_id)
        t_canon = _canonical_tg_id(tgt_chat_id)
        st_id = int(src_topic_id)
        lm_id = int(last_msg_id)
        key = f"topics.{str(st_id)}.last_msg_id"

        existing = await get_mirror_session(src_chat_id, tgt_chat_id)
        target_doc_id = existing.get("_id") if existing else f"{s_canon}_{t_canon}"

        await mirror_db.update_one(
            {"_id": target_doc_id},
            {
                "$set": {
                    "src_chat_id": s_canon,
                    "tgt_chat_id": t_canon,
                    key: lm_id,
                    "updated_at": datetime.datetime.now()
                }
            },
            upsert=True
        )
    except Exception as e:
        print(f"[MongoDB] update_mirror_topic_checkpoint error: {e}")

async def reset_mirror_session(src_chat_id, tgt_chat_id):
    """Resets progress checkpoints for a source-target mirror session across all ID variants."""
    try:
        s_vars = _get_chat_id_variants(src_chat_id)
        t_vars = _get_chat_id_variants(tgt_chat_id)
        id_list = [f"{s}_{t}" for s in s_vars for t in t_vars]

        await mirror_db.delete_many({
            "$or": [
                {"_id": {"$in": id_list}},
                {"src_chat_id": {"$in": s_vars}, "tgt_chat_id": {"$in": t_vars}}
            ]
        })
    except Exception as e:
        print(f"[MongoDB] reset_mirror_session error: {e}")

async def save_mirror_session_info(user_id, src_chat_id, tgt_chat_id, src_title, tgt_title):
    """Saves session metadata for quick resume buttons."""
    try:
        s_canon = _canonical_tg_id(src_chat_id)
        t_canon = _canonical_tg_id(tgt_chat_id)
        u_id = int(user_id) if user_id else 0

        existing = await get_mirror_session(src_chat_id, tgt_chat_id)
        target_doc_id = existing.get("_id") if existing else f"{s_canon}_{t_canon}"

        await mirror_db.update_one(
            {"_id": target_doc_id},
            {
                "$set": {
                    "user_id": u_id,
                    "src_chat_id": s_canon,
                    "tgt_chat_id": t_canon,
                    "src_title": str(src_title),
                    "tgt_title": str(tgt_title),
                    "updated_at": datetime.datetime.now()
                }
            },
            upsert=True
        )
    except Exception as e:
        print(f"[MongoDB] save_mirror_session_info error: {e}")

async def get_user_mirror_sessions(user_id, limit=0):
    """Retrieves all saved mirror sessions for a user, sorted by last updated."""
    cursor = mirror_db.find(
        {"$or": [{"user_id": user_id}, {"user_id": {"$exists": False}}]}
    ).sort("updated_at", -1)
    if limit and limit > 0:
        cursor = cursor.limit(limit)
    sessions = []
    async for doc in cursor:
        sessions.append(doc)
    return sessions

async def delete_mirror_session(src_chat_id, tgt_chat_id):
    """Deletes a saved mirror/C2T session across all chat ID variants and clears its C2T checkpoints."""
    try:
        s_vars = _get_chat_id_variants(src_chat_id)
        t_vars = _get_chat_id_variants(tgt_chat_id)
        id_list = [f"{s}_{t}" for s in s_vars for t in t_vars]
        await mirror_db.delete_many({
            "$or": [
                {"_id": {"$in": id_list}},
                {"src_chat_id": {"$in": s_vars}, "tgt_chat_id": {"$in": t_vars}}
            ]
        })
        try:
            await c2t_db.delete_many({
                "$or": [
                    {"_id": {"$in": id_list}},
                    {"src_chat_id": {"$in": s_vars}, "tgt_chat_id": {"$in": t_vars}}
                ]
            })
        except Exception:
            pass
    except Exception as e:
        print(f"[MongoDB] delete_mirror_session error: {e}")

async def get_mirror_sessions_by_chat(chat_id):
    """Retrieves all saved mirror sessions associated with a target or source group ID."""
    try:
        c_id = int(chat_id)
        cursor = mirror_db.find({"$or": [{"tgt_chat_id": c_id}, {"src_chat_id": c_id}]})
        sessions = []
        async for doc in cursor:
            sessions.append(doc)
        return sessions
    except Exception as e:
        print(f"[MongoDB] get_mirror_sessions_by_chat error: {e}")
        return []




async def update_mirror_session_target(src_chat_id, old_tgt_chat_id, new_tgt_chat_id, new_tgt_title=""):
    """Updates the target chat ID and title for a saved mirror session."""
    old_doc = await mirror_db.find_one({"_id": f"{src_chat_id}_{old_tgt_chat_id}"})
    if old_doc:
        old_doc["_id"] = f"{src_chat_id}_{new_tgt_chat_id}"
        old_doc["tgt_chat_id"] = int(new_tgt_chat_id)
        if new_tgt_title:
            old_doc["tgt_title"] = new_tgt_title
        old_doc["updated_at"] = datetime.datetime.now()
        await mirror_db.delete_one({"_id": f"{src_chat_id}_{old_tgt_chat_id}"})
        await mirror_db.insert_one(old_doc)
        return True
    return False


# ─── Auto-Schedule Helpers for Mirror Sessions (Per-Bot Isolated) ───

async def set_mirror_auto_schedule(src_chat_id: int, tgt_chat_id: int, hour: int, minute: int, timezone_offset: float, timezone_label: str, bot_id: str = "default"):
    """Saves a daily auto-sync schedule for a specific bot on a mirror session."""
    bot_key = str(bot_id or "default")
    try:
        await mirror_db.update_one(
            {"_id": f"{src_chat_id}_{tgt_chat_id}"},
            {"$set": {
                f"auto_schedules.{bot_key}": {
                    "enabled": True,
                    "hour": hour,
                    "minute": minute,
                    "tz_offset": timezone_offset,
                    "tz_label": timezone_label,
                    "last_run_date": None
                },
                "updated_at": datetime.datetime.now()
            }},
            upsert=True
        )
    except Exception as e:
        print(f"[MongoDB] set_mirror_auto_schedule error: {e}")

async def disable_mirror_auto_schedule(src_chat_id: int, tgt_chat_id: int, bot_id: str = "default"):
    """Disables the daily auto-sync schedule for a specific bot on a mirror session."""
    bot_key = str(bot_id or "default")
    try:
        await mirror_db.update_one(
            {"_id": f"{src_chat_id}_{tgt_chat_id}"},
            {"$set": {f"auto_schedules.{bot_key}.enabled": False, "updated_at": datetime.datetime.now()}}
        )
    except Exception as e:
        print(f"[MongoDB] disable_mirror_auto_schedule error: {e}")

async def get_all_scheduled_mirror_sessions(bot_id: str = "default"):
    """Returns all sessions that have an active auto-schedule enabled for THIS specific bot."""
    bot_key = str(bot_id or "default")
    try:
        cursor = mirror_db.find({f"auto_schedules.{bot_key}.enabled": True})
        sessions = []
        async for doc in cursor:
            sessions.append(doc)
        return sessions
    except Exception as e:
        print(f"[MongoDB] get_all_scheduled_mirror_sessions error: {e}")
        return []

async def update_mirror_schedule_last_run(src_chat_id: int, tgt_chat_id: int, run_date: str, bot_id: str = "default"):
    """Updates last_run_date for a specific bot's scheduled mirror session."""
    bot_key = str(bot_id or "default")
    try:
        await mirror_db.update_one(
            {"_id": f"{src_chat_id}_{tgt_chat_id}"},
            {"$set": {f"auto_schedules.{bot_key}.last_run_date": run_date}}
        )
    except Exception as e:
        print(f"[MongoDB] update_mirror_schedule_last_run error: {e}")


# ─── Per-Bot Smart Content Detector (Live Auto-Detect New Posts) ───

async def toggle_mirror_live_detect(src_chat_id: int, tgt_chat_id: int, bot_id: str = "default") -> bool:
    """Toggles Live Smart Content Detector ON/OFF for a specific bot on a mirror session."""
    bot_key = str(bot_id or "default")
    try:
        doc = await mirror_db.find_one({"_id": f"{src_chat_id}_{tgt_chat_id}"}) or {}
        current = bool((doc.get("live_detect") or {}).get(bot_key, False))
        new_val = not current
        await mirror_db.update_one(
            {"_id": f"{src_chat_id}_{tgt_chat_id}"},
            {"$set": {f"live_detect.{bot_key}": new_val, "updated_at": datetime.datetime.now()}},
            upsert=True
        )
        return new_val
    except Exception as e:
        print(f"[MongoDB] toggle_mirror_live_detect error: {e}")
        return False

async def get_all_live_detect_sessions(bot_id: str = "default"):
    """Returns all sessions where Smart Content Detector is enabled for THIS specific bot."""
    bot_key = str(bot_id or "default")
    try:
        cursor = mirror_db.find({f"live_detect.{bot_key}": True})
        sessions = []
        async for doc in cursor:
            sessions.append(doc)
        return sessions
    except Exception as e:
        print(f"[MongoDB] get_all_live_detect_sessions error: {e}")
        return []


# ─── Per-Bot, Per-User Last Active Task State (Auto-Resume Latest Task Per User on Restart) ───
bot_runtime_db = db["bot_runtime_state"]

async def save_bot_last_task(bot_id: str, task_type: str, user_id: int, params: dict):
    """Overwrites ONLY this user's slot on this bot so each user has 1 latest task and all active users resume on restart."""
    bot_key = str(bot_id or "default")
    uid = int(user_id)
    try:
        await bot_runtime_db.update_one(
            {"_id": f"last_task_{bot_key}_{uid}"},
            {"$set": {
                "bot_id": bot_key,
                "task_type": task_type,
                "user_id": uid,
                "params": params,
                "status": "running",
                "updated_at": datetime.datetime.now()
            }},
            upsert=True
        )
    except Exception as e:
        print(f"[MongoDB] save_bot_last_task error: {e}")

async def update_bot_last_task_progress(bot_id: str, user_id: int, params_update: dict):
    """Updates progress fields inside params for a specific user's currently tracked task."""
    bot_key = str(bot_id or "default")
    uid = int(user_id)
    try:
        set_fields = {f"params.{k}": v for k, v in params_update.items()}
        set_fields["updated_at"] = datetime.datetime.now()
        await bot_runtime_db.update_one(
            {"_id": f"last_task_{bot_key}_{uid}", "status": "running"},
            {"$set": set_fields}
        )
    except Exception as e:
        print(f"[MongoDB] update_bot_last_task_progress error: {e}")

async def clear_bot_last_task(bot_id: str, user_id: int, final_status: str = "completed"):
    """Marks a user's tracked task as finished/stopped so it does not auto-resume on next restart."""
    bot_key = str(bot_id or "default")
    uid = int(user_id)
    try:
        await bot_runtime_db.update_one(
            {"_id": f"last_task_{bot_key}_{uid}"},
            {"$set": {"status": final_status, "updated_at": datetime.datetime.now()}}
        )
    except Exception as e:
        print(f"[MongoDB] clear_bot_last_task error: {e}")

async def get_all_bot_last_tasks(bot_id: str):
    """Returns all interrupted running tasks (1 latest task per user) for this bot."""
    bot_key = str(bot_id or "default")
    try:
        cursor = bot_runtime_db.find({"bot_id": bot_key, "status": "running"})
        tasks = []
        async for doc in cursor:
            tasks.append(doc)
        return tasks
    except Exception as e:
        print(f"[MongoDB] get_all_bot_last_tasks error: {e}")
        return []



DEFAULT_GROUP_BIO = (
    "Don't DM to anyone ⚠️\n\n"
    "https://telegra.ph/Disclaimer-cum-DMCA-09-13-2"
)

def strip_contact_line_from_bio(bio_text: str) -> str:
    """Removes any 'Contact: ...' line from group/channel bio text cleanly."""
    if not bio_text:
        return ""
    import re
    cleaned = re.sub(r'(?im)^[^\n]*\bcontact\s*:\s*[^\n]*$', '', bio_text)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()
    return cleaned

async def get_custom_group_bio() -> str:
    """Retrieves configured global group bio/description from MongoDB, or default (with Contact ID stripped)."""
    doc = await db.find_one({"_id": "global_group_bio"})
    if doc and doc.get("bio"):
        bio_val = doc["bio"]
        cleaned = strip_contact_line_from_bio(bio_val)
        if cleaned != bio_val:
            await db.update_one({"_id": "global_group_bio"}, {"$set": {"bio": cleaned or DEFAULT_GROUP_BIO}})
            bio_val = cleaned or DEFAULT_GROUP_BIO
        return bio_val
    return DEFAULT_GROUP_BIO

async def set_custom_group_bio(bio: str):
    """Sets custom global group bio/description in MongoDB."""
    await db.update_one({"_id": "global_group_bio"}, {"$set": {"bio": bio}}, upsert=True)

async def reset_custom_group_bio():
    """Resets global group bio to default."""
    await db.delete_one({"_id": "global_group_bio"})


DEFAULT_MAIN_CHANNEL_LINK = "https://t.me/+mMVhzHHfVcA4MDI1"

async def get_main_channel_link() -> str:
    """Retrieves custom configured main/force sub channel link from MongoDB, or default."""
    try:
        doc = await db.find_one({"_id": "global_main_channel_link"})
        if doc and doc.get("link"):
            return doc["link"]
    except Exception:
        pass
    return DEFAULT_MAIN_CHANNEL_LINK

async def set_main_channel_link(link: str):
    """Sets custom global main/force sub channel link in MongoDB."""
    await db.update_one({"_id": "global_main_channel_link"}, {"$set": {"link": link}}, upsert=True)


# ─────────────────────────────────────────────────────────────────────────────
# LINK MIRROR CHECKPOINTS — Separate from topic_mirror_sessions
# Keyed by src_chat_id + src_topic_id + tgt_chat_id + tgt_topic_id
# Each unique (source, source_topic) → (target, target_topic) combo
# gets its own independent last_msg_id so:
#   • Group A's progress never bleeds into Group B
#   • Normal group-to-group mirror is completely unaffected
# ─────────────────────────────────────────────────────────────────────────────
link_mirror_db = mongo.user_data.link_mirror_checkpoints


def _lm_key(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id) -> str:
    return f"{src_chat_id}_{src_topic_id or 0}_{tgt_chat_id}_{tgt_topic_id or 0}"


async def get_link_mirror_checkpoint(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id) -> int:
    """Returns the last successfully copied message ID for this exact link-mirror route. 0 = start from beginning."""
    try:
        doc = await link_mirror_db.find_one({"_id": _lm_key(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id)})
        return doc.get("last_msg_id", 0) if doc else 0
    except Exception:
        return 0


async def save_link_mirror_checkpoint(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id, last_msg_id: int):
    """Saves the last copied message ID for this exact link-mirror route."""
    try:
        key = _lm_key(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id)
        await link_mirror_db.update_one(
            {"_id": key},
            {"$set": {
                "last_msg_id": last_msg_id,
                "src_chat_id": src_chat_id,
                "src_topic_id": src_topic_id or 0,
                "tgt_chat_id": tgt_chat_id,
                "tgt_topic_id": tgt_topic_id or 0,
                "updated_at": datetime.datetime.now()
            }},
            upsert=True
        )
    except Exception as e:
        print(f"[LinkMirrorDB] save_checkpoint error: {e}")


async def reset_link_mirror_checkpoint(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id):
    """Resets (deletes) checkpoint for a link-mirror route so next run starts fresh."""
    try:
        await link_mirror_db.delete_one({"_id": _lm_key(src_chat_id, src_topic_id, tgt_chat_id, tgt_topic_id)})
    except Exception:
        pass


async def is_user_verified(user_id: int) -> bool:
    """Safe check if user has verified session/token or bio access."""
    try:
        from toxic.modules.shrink import is_user_verified as shrink_is_verified
        return await shrink_is_verified(user_id)
    except Exception:
        return False



# CHANNEL TO TOPIC CHECKPOINTS
# Keyed by src_chat_id + tgt_chat_id
c2t_db = mongo.user_data.c2t_checkpoints

def _c2t_key(src_chat_id, tgt_chat_id) -> str:
    return f"{src_chat_id}_{tgt_chat_id}"

async def get_c2t_checkpoint(src_chat_id, tgt_chat_id) -> int:
    """Returns the last copied message ID for channel-to-topics mirror."""
    try:
        doc = await c2t_db.find_one({"_id": _c2t_key(src_chat_id, tgt_chat_id)})
        return doc.get("last_msg_id", 0) if doc else 0
    except Exception:
        return 0

async def save_c2t_checkpoint(src_chat_id, tgt_chat_id, last_msg_id: int):
    """Saves the last copied message ID for channel-to-topics mirror."""
    try:
        key = _c2t_key(src_chat_id, tgt_chat_id)
        await c2t_db.update_one(
            {"_id": key},
            {"$set": {
                "last_msg_id": int(last_msg_id),
                "src_chat_id": src_chat_id,
                "tgt_chat_id": tgt_chat_id,
                "updated_at": datetime.datetime.now()
            }},
            upsert=True
        )
    except Exception as e:
        print(f"[C2T_DB] save_checkpoint error: {e}")

async def reset_c2t_checkpoint(src_chat_id, tgt_chat_id):
    """Resets the channel-to-topics checkpoint."""
    try:
        await c2t_db.delete_one({"_id": _c2t_key(src_chat_id, tgt_chat_id)})
    except Exception:
        pass


async def save_target_forum_topic(tgt_chat_id: int, topic_title: str, topic_id: int):
    """Saves a created/discovered topic title -> topic_id mapping for a target group in MongoDB."""
    try:
        clean_title = str(topic_title).strip()
        clean_lower = clean_title.lower()
        await c2t_db.update_one(
            {"_id": f"group_topics_{tgt_chat_id}"},
            {"$set": {
                f"topics.{clean_lower}": int(topic_id),
                "tgt_chat_id": tgt_chat_id,
                "updated_at": datetime.datetime.now()
            }},
            upsert=True
        )
    except Exception as e:
        print(f"[C2T_DB] save_target_forum_topic error: {e}")

async def get_target_forum_topics(tgt_chat_id: int) -> dict:
    """Retrieves all previously saved topics for a target group from MongoDB."""
    try:
        doc = await c2t_db.find_one({"_id": f"group_topics_{tgt_chat_id}"})
        if doc and "topics" in doc:
            return doc["topics"]
    except Exception as e:
        print(f"[C2T_DB] get_target_forum_topics error: {e}")
    return {}


async def get_target_completion_mode(tgt_chat_id: int) -> str:
    """
    Returns completion message delivery mode for a target group:
    'general' (default) -> sends strictly 1 completion message in the General topic.
    'all'               -> sends completion message inside every topic thread.
    """
    try:
        doc = await config_db.find_one({"_id": f"completion_mode_{tgt_chat_id}"})
        if doc and "mode" in doc:
            return doc["mode"]
    except Exception as e:
        print(f"[DB] get_target_completion_mode error: {e}")
    return "general"


async def set_target_completion_mode(tgt_chat_id: int, mode: str):
    """Saves completion message delivery mode ('general' or 'all') for a target group."""
    try:
        await config_db.update_one(
            {"_id": f"completion_mode_{tgt_chat_id}"},
            {"$set": {"mode": mode, "updated_at": datetime.datetime.now()}},
            upsert=True
        )
    except Exception as e:
        print(f"[DB] set_target_completion_mode error: {e}")
