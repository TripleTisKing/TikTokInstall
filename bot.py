import asyncio
import logging
import os
import re
import tempfile

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import Message, BufferedInputFile, FSInputFile
from dotenv import load_dotenv

from pathlib import Path
load_dotenv(Path(__file__).parent / ".env")

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN. Создай файл .env по образцу .env.example")

API = "https://www.tikwm.com/api/"
MAX_SIZE = 49 * 1024 * 1024

logging.basicConfig(level=logging.INFO)
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

URL_RE = re.compile(r"https?://[^\s]+", re.I)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


@dp.message(CommandStart())
async def start(m: Message):
    await m.answer("Скидывайте ссылку из TikTok — отправлю без водяного знака.")


async def tikwm(session: aiohttp.ClientSession, url: str) -> dict:
    params = {"url": url, "hd": 1}
    async with session.get(API, params=params, timeout=aiohttp.ClientTimeout(total=60)) as r:
        data = await r.json(content_type=None)
    if data.get("code") != 0:
        raise RuntimeError(data.get("msg") or "tikwm error")
    return data["data"]


async def get_bytes(session: aiohttp.ClientSession, url: str) -> bytes:
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=180)) as r:
        r.raise_for_status()
        return await r.read()


async def send_video(m: Message, session: aiohttp.ClientSession, url: str, caption: str):
    raw = await get_bytes(session, url)
    if len(raw) <= MAX_SIZE:
        await m.answer_video(BufferedInputFile(raw, filename="tiktok.mp4"), caption=caption)
        return
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(raw)
        path = f.name
    try:
        await m.answer_video(FSInputFile(path), caption=caption)
    finally:
        if os.path.exists(path):
            os.unlink(path)


def ytdlp_fallback(url: str) -> str:
    import yt_dlp
    opts = {
        "outtmpl": os.path.join(tempfile.gettempdir(), "tt_%(id)s.%(ext)s"),
        "format": "mp4/best[ext=mp4]/best",
        "quiet": True,
        "noplaylist": True,
        "nocheckcertificate": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return ydl.prepare_filename(info)


@dp.message(F.text.regexp(URL_RE))
async def handle(m: Message):
    url = URL_RE.search(m.text).group(0)
    status = await m.answer("⏳ Качаю…")
    caption = ""

    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            info = await tikwm(session, url)
            video_url = info.get("hdplay") or info.get("play")
            caption = (info.get("title") or "")[:1000]
            if not video_url:
                raise RuntimeError("Ссылка на видео не найдена")
            await send_video(m, session, video_url, caption)
        await status.delete()
    except Exception as e:
        logging.warning(f"tikwm не сработал ({e}), пробую yt-dlp...")
        try:
            path = await asyncio.to_thread(ytdlp_fallback, url)
            try:
                await m.answer_video(FSInputFile(path), caption=caption)
                await status.delete()
            finally:
                if os.path.exists(path):
                    os.unlink(path)
        except Exception as err:
            logging.error(f"Ошибка скачивания: {err}")
            await status.edit_text("❌ Не удалось скачать видео. Проверьте ссылку.")


async def main():
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())