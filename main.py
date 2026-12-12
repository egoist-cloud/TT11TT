import os

import discord
from discord.ext import commands

# Все настройки берутся из переменных окружения (в Render: Environment)
TOKEN = os.environ.get("DISCORD_TOKEN", "")
GUILD_ID = int(os.environ.get("GUILD_ID", "0"))
VOICE_CHANNEL_ID = int(os.environ.get("VOICE_CHANNEL_ID", "0"))
DM_USER_ID = int(os.environ.get("DM_USER_ID", "0"))


class IdleBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    async def on_ready(self):
        print(f"Бот {self.user} онлайн. Серверов: {len(self.guilds)}")
        guild = self.get_guild(GUILD_ID)
        if guild:
            print(f"Подключён к серверу: {guild.name}")


bot = IdleBot()


def get_voice():
    """Голосовой клиент бота на целевом сервере."""
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return None, None
    return guild, guild.voice_client


async def notify(msg: str):
    """Пишет сообщение игроку в личку."""
    user = await bot.fetch_user(DM_USER_ID)
    try:
        await user.send(msg)
    except Exception as e:
        print(f"Не удалось отправить ЛС: {e}")


@bot.command(name="on")
async def on_cmd(ctx):
    if ctx.guild and ctx.guild.id != GUILD_ID:
        await ctx.send("Эта команда работает только на нужном сервере.")
        return

    guild, vc = get_voice()
    if not guild:
        await ctx.send("Не найден сервер.")
        return

    if vc:
        await ctx.send("Бот уже сидит в войсе.")
        return

    channel = guild.get_channel(VOICE_CHANNEL_ID)
    if not channel:
        await ctx.send(f"Голосовой канал с ID {VOICE_CHANNEL_ID} не найден.")
        return

    try:
        await channel.connect(self_deaf=True)
    except Exception as e:
        await ctx.send(f"Ошибка подключения: {e}")
        return

    await ctx.send(f"Бот включён и сидит в войсе {channel.name}.")
    await notify(f"Бот включён и сидит в голосовом канале «{channel.name}».")


@bot.command(name="off")
async def off_cmd(ctx):
    if ctx.guild and ctx.guild.id != GUILD_ID:
        await ctx.send("Эта команда работает только на нужном сервере.")
        return

    guild, vc = get_voice()
    if not vc:
        await ctx.send("Бот сейчас не в войсе.")
        return

    await vc.disconnect(force=True)
    await ctx.send("Бот выключен и вышел из войса.")
    await notify("Бот выключен и вышел из голосового канала.")


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Нет токена: переменная окружения DISCORD_TOKEN.")
    bot.run(TOKEN)