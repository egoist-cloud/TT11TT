# ====================================================
# TT11TT — Discord бот (egoist + second)
# ====================================================
# egoist — токен 1 (DISCORD_TOKEN_1): стоит в войсе по команде, 24/7.
# second — токен 2 (DISCORD_TOKEN_2): сам сидит в войсе в фулл-муте и принимает
#          команды в ЛС: `!on egoist`, `!off egoist`.
import os
import sys
import asyncio
import logging
import time

import discord
from aiohttp import web

# ====================================================
# ЛОГИРОВАНИЕ
# ====================================================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    stream=sys.stdout,
    force=True,
)
log = logging.getLogger(__name__)

# ====================================================
# ENV
# ====================================================
def get_env_int(name, default=0):
    val = os.getenv(name)
    if not val: return default
    try: return int(val.strip())
    except ValueError:
        log.error("Переменная %s должна быть числом, а не '%s'!", name, val)
        return default

def get_env_str(name):
    val = os.getenv(name)
    return val.strip() if val else None

def get_env_bool(name, default=False):
    val = get_env_str(name)
    if val is None: return default
    return val.lower() in ("1", "true", "yes", "on")

def get_env_id_list(name):
    raw = get_env_str(name)
    if not raw: return []
    out = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part:
            try: out.append(int(part))
            except ValueError: log.error("В %s не-число: %s", name, part)
    return out

TOKEN_EGOIST = get_env_str("DISCORD_TOKEN_1")
TOKEN_SECOND = get_env_str("DISCORD_TOKEN_2")

# Канал по умолчанию: cs2red. Если VOICE_CHANNEL_ID не задан, идём сюда.
DEFAULT_VOICE_CHANNEL_ID = 1579943728976502825
MAIN_CHANNEL_ID = get_env_int("VOICE_CHANNEL_ID") or DEFAULT_VOICE_CHANNEL_ID
GUILD_ID = get_env_int("GUILD_ID")
PORT = get_env_int("PORT", 10000)

ALLOW_COMMANDS_IN_GUILD = get_env_bool("ALLOW_COMMANDS_IN_GUILD", True)
ALLOWED_COMMAND_USERS = {1113899288192356402, 1416125087324831815} | set(
    get_env_id_list("ALLOWED_USER_IDS") + get_env_id_list("OWNER_IDS")
)

# ====================================================
# УТИЛИТЫ
# ====================================================
def fmt_uptime():
    u = int(time.time() - start_time)
    return f"{u // 3600}ч {(u % 3600) // 60}м {u % 60}с"

def _voice_supported():
    try:
        from discord.voice_client import has_nacl
        return bool(has_nacl)
    except Exception:
        return False

def _is_in_voice(client, channel_id):
    if not client.voice_clients: return False
    vc = client.voice_clients[0]
    return vc.is_connected() and vc.channel and vc.channel.id == channel_id

# ====================================================
# СОСТОЯНИЕ
# ====================================================
start_time = time.time()
_shutdown_event = asyncio.Event()
enabled = True          # режим egoist: по умолчанию стоит в канале
watcher_egoist = None

# ====================================================
# HTTP-СЕРВЕР
# ====================================================
async def _http_health(request):
    return web.json_response({"status": "ok", "uptime": fmt_uptime()})

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", _http_health)
    app.router.add_get("/health", _http_health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    log.info("HTTP-сервер запущен на 0.0.0.0:%d", PORT)

# ====================================================
# WATCHER (egoist)
# ====================================================
class Watcher:
    def __init__(self, token, name):
        self.token = token
        self.name = name
        self.key = name.lower()
        intents = discord.Intents.default()
        intents.message_content = True
        intents.voice_states = True
        self.client = discord.Client(intents=intents, chunk_guilds_at_startup=False)
        self.manual_mode = False
        self.disabled = True
        self._connect_lock = asyncio.Lock()
        self._watchdog_task = None
        self._register_events()

    def _register_events(self):
        @self.client.event
        async def on_ready():
            log.info("[%s] авторизован как %s", self.name, self.client.user)
            self._start_watchdog()
            if enabled:
                self.disabled = False
                self.manual_mode = True
                await self.connect(MAIN_CHANNEL_ID)

        @self.client.event
        async def on_voice_state_update(member, before, after):
            if GUILD_ID and member.guild.id != GUILD_ID: return
            if member.id != self.client.user.id: return
            if before.channel and after.channel and before.channel.id == after.channel.id: return
            if not after.channel or after.channel.id != MAIN_CHANNEL_ID:
                log.info("[%s] вылетел из канала, переподключение...", self.name)
                await asyncio.sleep(5)
                if self.manual_mode and not self.disabled:
                    await self.connect(MAIN_CHANNEL_ID)

    def _start_watchdog(self):
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = self.client.loop.create_task(self._watchdog())

    async def _watchdog(self):
        while not _shutdown_event.is_set():
            await asyncio.sleep(30)
            if self.manual_mode and not self.disabled and self.client.is_ready():
                if not _is_in_voice(self.client, MAIN_CHANNEL_ID):
                    log.info("[%s] watchdog: не в голосе, переподключение", self.name)
                    await self.connect(MAIN_CHANNEL_ID)

    async def connect(self, channel_id):
        async with self._connect_lock:
            if self.disabled or channel_id == 0: return False, "Отключен"
            if not _voice_supported(): return False, "Нет PyNaCl"
            try:
                channel = self.client.get_channel(channel_id) or await self.client.fetch_channel(channel_id)
                if not channel: return False, "Канал не найден"
                if _is_in_voice(self.client, channel_id): return True, "Уже в канале"
                if self.client.voice_clients:
                    await self.client.voice_clients[0].disconnect(force=True)
                    await asyncio.sleep(2)
                await channel.connect(timeout=60.0, self_deaf=True, self_mute=True)
                log.info("[%s] подключен к %s", self.name, channel.name)
                return True, "Успешно"
            except Exception as e:
                return False, str(e)

    async def disconnect(self):
        if self.client.voice_clients:
            try: await self.client.voice_clients[0].disconnect(force=True)
            except Exception: pass

    async def start(self):
        while not _shutdown_event.is_set():
            try:
                await self.client.start(self.token)
            except Exception as e:
                log.error("[%s] ошибка старта: %s, рестарт через 30с", self.name, e)
                await asyncio.sleep(30)

# ====================================================
# SECOND (сидит в войсе в фулл-муте 24/7)
# ====================================================
_second_intents = discord.Intents.default()
_second_intents.message_content = True
_second_intents.voice_states = True
second_client = discord.Client(intents=_second_intents, chunk_guilds_at_startup=False)

async def _ensure_second_connected():
    if not MAIN_CHANNEL_ID or not second_client.is_ready(): return
    if _is_in_voice(second_client, MAIN_CHANNEL_ID): return
    try:
        channel = second_client.get_channel(MAIN_CHANNEL_ID)
        if not channel: return
        if second_client.voice_clients:
            await second_client.voice_clients[0].disconnect(force=True)
            await asyncio.sleep(2)
        await channel.connect(timeout=60.0, self_deaf=True, self_mute=True)
        log.info("[SECOND] подключен к %s (В МУТЕ)", channel.name)
    except Exception as e:
        log.warning("[SECOND] ошибка подключения: %s", e)

def _attach_second_events():
    @second_client.event
    async def on_ready():
        log.info("[SECOND] авторизован как %s", second_client.user)
        await _ensure_second_connected()
        second_client.loop.create_task(_watchdog_second())

    @second_client.event
    async def on_voice_state_update(member, before, after):
        if GUILD_ID and member.guild.id != GUILD_ID: return
        if member.id != second_client.user.id: return
        if before.channel and after.channel and before.channel.id == after.channel.id: return
        if not after.channel or after.channel.id != MAIN_CHANNEL_ID:
            log.info("[SECOND] вылетел из канала, переподключение...")
            await asyncio.sleep(5)
            await _ensure_second_connected()

async def _watchdog_second():
    while not _shutdown_event.is_set():
        await asyncio.sleep(60)
        if second_client.is_ready() and not _is_in_voice(second_client, MAIN_CHANNEL_ID):
            await _ensure_second_connected()

# ====================================================
# ОБРАБОТКА КОМАНД
# ====================================================
def _is_allowed_user(message):
    return message.author.id in ALLOWED_COMMAND_USERS

def _is_command_channel(message):
    if message.guild is None: return True          # ЛС от вас
    if message.channel.id == MAIN_CHANNEL_ID: return True  # текстовый чат самого войса
    return ALLOW_COMMANDS_IN_GUILD

async def _set_watcher_enabled(target, value):
    global enabled
    if target is None: return False, "не настроен (нет токена)"
    if value:
        if not MAIN_CHANNEL_ID: return False, "не задан VOICE_CHANNEL_ID"
        if not target.client.is_ready(): return False, "ещё не авторизован"
        enabled = True
        target.disabled = False
        target.manual_mode = True
        ok, msg = await target.connect(MAIN_CHANNEL_ID)
        if not ok:
            target.manual_mode = False
            target.disabled = True
        return ok, msg
    enabled = False
    target.manual_mode = False
    target.disabled = True
    await target.disconnect()
    return True, "выключен"

def _on_msg(bound_client):
    async def on_message(message):
        if bound_client.user is None or message.author.id == bound_client.user.id:
            return
        content = (message.content or "").strip()
        if not content.startswith("!"): return
        if not _is_command_channel(message) or not _is_allowed_user(message):
            return

        parts = content.lower().split()
        cmd = parts[0]

        if cmd in ("!on", "!off", "!вкл", "!выкл"):
            turn_on = cmd in ("!on", "!вкл")
            if len(parts) >= 2 and parts[1] != "egoist":
                await message.channel.send(f"⚠️ Дежурный `{parts[1]}` не настроен. Есть только `egoist`.")
                return
            ok, msg = await _set_watcher_enabled(watcher_egoist, turn_on)
            if turn_on:
                await message.channel.send(f"✅ egoist вкл ({msg})." if ok else f"❌ Ошибка: {msg}")
            else:
                await message.channel.send(f"⚙️ egoist {msg}." if ok else f"❌ Ошибка: {msg}")
            return

        if cmd == "!panel":
            lines = [f"📊 **Панель** | Uptime: {fmt_uptime()}"]
            lines.append(f"• SECOND: {'🟢' if bound_client.is_ready() else '🔴'} (voice={_is_in_voice(bound_client, MAIN_CHANNEL_ID)})")
            if watcher_egoist:
                lines.append(f"• EGOIST: {'🟢' if watcher_egoist.client.is_ready() else '🔴'}")
                lines.append(f"• режим egoist: {'включён' if enabled else 'выключен'}")
                lines.append(f"• egoist voice={_is_in_voice(watcher_egoist.client, MAIN_CHANNEL_ID)}")
            await message.channel.send("\n".join(lines)); return

        if cmd == "!ping":
            lines = ["🏓 Ping"]
            if bound_client.is_ready(): lines.append(f"• SECOND: {bound_client.latency*1000:.0f}ms")
            if watcher_egoist and watcher_egoist.client.is_ready():
                lines.append(f"• EGOIST: {watcher_egoist.client.latency*1000:.0f}ms")
            await message.channel.send("\n".join(lines)); return

        if cmd == "!help":
            await message.channel.send("`!on egoist`\n`!off egoist`\n`!panel`, `!ping`")
            return
    return on_message

# ====================================================
# ЗАПУСК
# ====================================================
async def main():
    global watcher_egoist
    log.info("="*50)
    log.info("TT11TT запуск | VOICE_CHANNEL_ID=%s | GUILD_ID=%s", MAIN_CHANNEL_ID, GUILD_ID)
    log.info("Голос (PyNaCl): %s", "ОК" if _voice_supported() else "НЕТ!")
    log.info("egoist: %s | second: %s", "токен есть" if TOKEN_EGOIST else "нет токена",
             "токен есть" if TOKEN_SECOND else "нет токена")
    log.info("="*50)

    if TOKEN_EGOIST:
        watcher_egoist = Watcher(TOKEN_EGOIST, "Egoist")

    second_client.event(_on_msg(second_client))
    _attach_second_events()
    if watcher_egoist:
        watcher_egoist.client.event(_on_msg(watcher_egoist.client))

    tasks = [start_web_server()]
    if TOKEN_SECOND: tasks.append(second_client.start(TOKEN_SECOND))
    if watcher_egoist: tasks.append(watcher_egoist.start())

    await asyncio.gather(*tasks, return_exceptions=True)

if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        pass
