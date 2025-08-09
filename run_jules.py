# -*- coding: utf-8 -*-

# =============================================================================
# --- 1. ИМПОРТЫ ---
# =============================================================================
import asyncio
import json
import logging
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta
from io import BytesIO

# ВАЖНО: Установите библиотеку Pillow: pip install Pillow
from PIL import Image

import requests
from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from openai import OpenAI
from telethon import TelegramClient
from telethon.errors import ChannelPrivateError
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.types import MessageMediaPhoto, MessageMediaDocument
from aiogram.enums import ChatMemberStatus

# =============================================================================
# --- 2. КОНФИГУРАЦИЯ ---
# =============================================================================
# Вставьте сюда ваши данные
TELEGRAM_TOKEN = '8056809319:AAHxa9V6YjhB71W7roxCD9x6_b93ondjBHg'  # Токен вашего бота
OPENAI_API_KEY = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpZCI6IjNmM2Y3M2UzLTJkYTItNDQzZC1iYWRkLWQ1YTcyMzA3YjhiNiIsImlzRGV2ZWxvcGVyIjp0cnVlLCJpYXQiOjE3NTA1Nzg3ODYsImV4cCI6MjA2NjE1NDc4Nn0.vVwkuaC6fDB2SzuYYR2NjJEPmz-p9RAgjKKOT8tmk2M'  # Твой токен от bothub
OPENAI_BASE_URL = 'https://bothub.chat/api/v2/openai/v1'  # или другой URL, например, bothub.chat
API_ID = '22912137'  # Для Telethon
API_HASH = '798210b3aabab943e8405c485c3b054f'
GOOGLE_API_KEY = 'AIzaSyDs-6cPYyGhrWd3L2ERiCmM4nounG9U0Xc'
GOOGLE_CSE_ID = '52ec6dd3b9e964806'  # Custom Search Engine ID

# Настройки путей
DB_PATH = 'data/bot_data.db'
SESSION_PATH = 'session/user_session'
MEDIA_DIR = 'media'
CHANNEL_PHOTOS_DIR = 'data/channel_photos'
SCHEDULER_TIMEZONE = "Asia/Novokuznetsk"

# =============================================================================
# --- 3. СОЗДАНИЕ ДИРЕКТОРИЙ И ЛОГГИРОВАНИЕ ---
# =============================================================================
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(MEDIA_DIR, exist_ok=True)
os.makedirs(os.path.dirname(SESSION_PATH), exist_ok=True)
os.makedirs(CHANNEL_PHOTOS_DIR, exist_ok=True)

logging.basicConfig(level=logging.INFO)

# =============================================================================
# --- 4. ШАБЛОНЫ ПРОМПТОВ ---
# =============================================================================
POST_TEMPLATE = """
Ты — SMM-специалист с 10-летним опытом. Твоя задача — написать текст для поста в Telegram-канал.
Используй только эти HTML-теги для форматирования: <b>, <i>, <u>, <s>, <code>, <pre>, <a href="...">.
Пост должен быть не длиннее 850 символов.
Пиши только сам текст поста, без лишних вступлений и комментариев.
Вот информация для поста:
- Цель поста: {goal}
- Детальное описание целевой аудитории (используй эту информацию для стиля и содержания): 
{audience}
- Основная тема (промпт): {prompt}
- Призыв к действию: {cta}
- Ссылка для вставки в пост: {link}

ВАЖНО: Весь текст поста должен быть написан на этом языке: {language}.
"""
PARAPHRASE_TEMPLATE = """
Ты — профессиональный рерайтер. Перефразируй следующий текст поста, сохранив его основной смысл и структуру.
Используй синонимы, измени порядок слов, но не теряй ключевую идею.
Используй только HTML-теги для форматирования: <b>, <i>, <u>, <s>, <code>, <pre>, <a href="...">.
Новый текст должен быть не длиннее 850 символов.
Пиши только сам перефразированный текст, без лишних вступлений.
Оригинальный текст:
"{text}"

ВАЖНО: Весь перефразированный текст должен быть на этом языке: {language}.
"""
IMAGE_PROMPT_TEMPLATE = "Напиши короткий, но детальный промпт на английском языке для генерации изображения в нейросети (например, Midjourney или DALL-E). Промпт должен идеально соответствовать содержанию и настроению следующего текста:\n\n{text}"
SEARCH_QUERY_TEMPLATE = "Создай 3-4 ключевых слова на русском языке для поиска изображения в Google Images, которые наилучшим образом отражают суть этого текста:\n\n{text}"

# =============================================================================
# --- 5. ГЛОБАЛЬНЫЕ ОБЪЕКТЫ И КЛИЕНТЫ API ---
# =============================================================================
storage = MemoryStorage()
dp = Dispatcher(storage=storage)
bot = Bot(token=TELEGRAM_TOKEN, default=DefaultBotProperties(parse_mode='HTML'))
scheduler = AsyncIOScheduler(timezone=SCHEDULER_TIMEZONE)
tg_client = TelegramClient(SESSION_PATH, API_ID, API_HASH)
telethon_lock = asyncio.Lock()
openai_client = OpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cursor = conn.cursor()


# =============================================================================
# --- 6. СОСТОЯНИЯ FSM ---
# =============================================================================
class RegisterChannel(StatesGroup):
    getting_post = State()
    getting_link = State()
    getting_photos = State()
    getting_audience_profession = State()
    getting_audience_location = State()
    getting_audience_age = State()
    getting_audience_interests = State()
    getting_channel_goal = State()
    getting_language = State()


class CreatePost(StatesGroup):
    source_choice = State()
    goal = State()
    audience = State()
    prompt = State()
    cta = State()
    link = State()
    media_choice = State()
    media_upload = State()
    confirm = State()
    schedule_time = State()


class CopyPost(StatesGroup):
    link_input = State()
    post_choice = State()
    media_choice = State()
    media_upload = State()
    confirm = State()
    schedule_time = State()


# =============================================================================
# --- 7. ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ (API, DB, HTML) ---
# =============================================================================
def setup_database():
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS channels (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        channel_name TEXT NOT NULL,
        channel_id TEXT NOT NULL UNIQUE,
        description TEXT,
        link TEXT,
        avatar BLOB,
        audience_profession TEXT,
        audience_location TEXT,
        audience_age TEXT,
        audience_interests TEXT,
        channel_goal TEXT,
        language TEXT
    )''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS channel_photos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, channel_db_id INTEGER, photo_path TEXT,
        FOREIGN KEY (channel_db_id) REFERENCES channels (id)
    )''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS scheduled_posts (
        id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, channel_id TEXT NOT NULL,
        text TEXT, media TEXT, schedule_time TEXT NOT NULL
    )''')
    conn.commit()


async def generate_with_openai(prompt_text, model="gpt-3.5-turbo"):
    try:
        response = await asyncio.to_thread(
            openai_client.chat.completions.create,
            model=model, messages=[{"role": "user", "content": prompt_text}]
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        logging.error(f"Ошибка при обращении к OpenAI: {e}")
        return None


async def generate_image_with_openai(prompt, model="dall-e-3", size="1024x1024", n=1):
    try:
        response = await asyncio.to_thread(
            openai_client.images.generate, model=model, prompt=prompt, n=n, size=size
        )
        return response.data[0].url
    except Exception as e:
        logging.error(f"Ошибка генерации изображения: {e}")
        return None


async def search_google_image(query):
    """
    Ищет изображение в Google, проверяя MIME-тип и расширение файла, чтобы убедиться, что это прямое изображение.
    """
    VALID_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
    try:
        url = "https://www.googleapis.com/customsearch/v1"
        params = {
            'key': GOOGLE_API_KEY,
            'cx': GOOGLE_CSE_ID,
            'q': query,
            'searchType': 'image',
            'num': 5,  # Запрашиваем 5 результатов для повышения шансов
            'safe': 'high'
        }

        response = await asyncio.to_thread(requests.get, url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        items = data.get('items', [])

        # Ищем первый результат, который является изображением
        for item in items:
            mime_type = item.get('mime', '')
            link = item.get('link', '')

            # Проверяем и MIME-тип, и расширение файла
            if mime_type.startswith('image/') and link.lower().endswith(VALID_EXTENSIONS):
                logging.info(f"Найдено подходящее изображение: {link} (MIME: {mime_type})")
                return link

        logging.warning(f"Google API не вернул подходящих изображений для запроса: {query}")
        return None

    except requests.exceptions.HTTPError as http_err:
        logging.error(f"HTTP ошибка при поиске в Google: {http_err} - {http_err.response.text}")
        return None
    except requests.exceptions.RequestException as e:
        # For other network issues like timeouts, connection errors
        logging.error(f"Ошибка сети при поиске в Google: {e}")
        return None
    except Exception as e:
        # For other errors like JSON decoding
        logging.error(f"Неожиданная ошибка при поиске в Google: {e}")
        return None


async def download_and_clean_image(url):
    """
    Скачивает, проверяет и очищает изображение с помощью Pillow.
    Это решает проблему IMAGE_PROCESS_FAILED и ошибки 403 Forbidden.
    """
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        response = requests.get(url, stream=True, timeout=15, headers=headers)
        response.raise_for_status()

        # Читаем изображение в память
        image_data = BytesIO(response.content)

        # Открываем через Pillow для валидации и конвертации
        with Image.open(image_data) as img:
            # Конвертируем в RGB, чтобы избежать проблем с палитрой (PNG) или прозрачностью
            img = img.convert("RGB")

            # Сохраняем в новый буфер в формате JPEG
            output_buffer = BytesIO()
            img.save(output_buffer, format='JPEG')
            output_buffer.seek(0)

            # Сохраняем очищенный файл на диск
            file_path = os.path.join(MEDIA_DIR, f"{uuid.uuid4()}.jpg")
            with open(file_path, 'wb') as f:
                f.write(output_buffer.read())

            return file_path

    except requests.RequestException as e:
        logging.error(f"Ошибка скачивания файла: {e}")
        return None
    except Exception as e:
        # Эта ошибка сработает, если Pillow не сможет открыть файл (например, это не картинка)
        logging.error(f"Ошибка обработки изображения с помощью Pillow: {e}")
        return None


def clean_html(text):
    """
    Очищает текст от неподдерживаемых HTML-тегов, заменяя их на переносы строк,
    чтобы избежать ошибок парсинга в Telegram.
    """
    # Заменяем <p> и <br> теги на переносы строк
    text = re.sub(r'<p.*?>', '', text)  # Удаляем открывающий <p> тег, даже с атрибутами
    text = text.replace('</p>', '\n')
    text = text.replace('<br>', '\n').replace('<br/>', '\n')
    return text.strip()


# =============================================================================
# --- 8. ФУНКЦИИ ПУБЛИКАЦИИ И ПЛАНИРОВЩИКА ---
# =============================================================================
async def send_post_to_channel(channel_id, text, media_paths):
    cleaned_text = clean_html(text)
    if not media_paths:
        await bot.send_message(chat_id=channel_id, text=cleaned_text)
        return
    media_group = []
    try:
        first_media = types.InputMediaPhoto(media=types.FSInputFile(media_paths[0]), caption=cleaned_text)
        media_group.append(first_media)
        for path in media_paths[1:]:
            media_group.append(types.InputMediaPhoto(media=types.FSInputFile(path)))
        await bot.send_media_group(chat_id=channel_id, media=media_group)
    except TelegramBadRequest as e:
        if "can't be sent in a media group" in e.message or len(media_paths) == 1:
            await bot.send_photo(chat_id=channel_id, photo=types.FSInputFile(media_paths[0]), caption=cleaned_text)
        else:
            raise e


async def publish_post_job(post_id):
    logging.info(f"Выполняется запланированная задача для поста {post_id}")
    cursor.execute("SELECT user_id, channel_id, text, media FROM scheduled_posts WHERE id=?", (post_id,))
    post_data = cursor.fetchone()
    if post_data:
        user_id, channel_id, text, media_json = post_data
        media_paths = json.loads(media_json) if media_json else []
        try:
            await send_post_to_channel(channel_id, text, media_paths)
            await bot.send_message(user_id,
                                   f"✅ Ваш запланированный пост в канале (ID: {channel_id}) был успешно опубликован!")
        except Exception as e:
            await bot.send_message(user_id,
                                   f"⚠️ Не удалось опубликовать ваш запланированный пост в канале (ID: {channel_id}).\nПричина: {e}")
        finally:
            cursor.execute("DELETE FROM scheduled_posts WHERE id=?", (post_id,))
            conn.commit()
            for path in media_paths:
                if os.path.exists(path): os.remove(path)


def load_scheduled_jobs():
    cursor.execute("SELECT id, schedule_time FROM scheduled_posts")
    jobs = cursor.fetchall()
    now = datetime.now().isoformat()
    for job_id, schedule_time_iso in jobs:
        if schedule_time_iso < now:
            cursor.execute("DELETE FROM scheduled_posts WHERE id=?", (job_id,))
        else:
            schedule_time = datetime.fromisoformat(schedule_time_iso)
            scheduler.add_job(publish_post_job, 'date', run_date=schedule_time, args=[job_id], id=job_id)
    conn.commit()


# =============================================================================
# --- 9. ОБРАБОТЧИКИ (ХЕНДЛЕРЫ) ---
# =============================================================================

# --- Общие и управление каналами ---
@dp.message(CommandStart())
async def start(message: types.Message, state: FSMContext):
    await state.clear()
    builder = ReplyKeyboardBuilder()
    builder.row(types.KeyboardButton(text="📝 Создать пост"), types.KeyboardButton(text="🔄 Скопировать пост"))
    builder.row(types.KeyboardButton(text="📢 Мои каналы"))
    await message.answer("👋 Привет! Я ваш личный SMM-ассистент.", reply_markup=builder.as_markup(resize_keyboard=True))


@dp.message(F.text == "📢 Мои каналы")
async def my_channels(message: types.Message):
    user_id = message.from_user.id
    cursor.execute("SELECT channel_name, channel_id FROM channels WHERE user_id=?", (user_id,))
    channels = cursor.fetchall()
    builder = InlineKeyboardBuilder()
    if channels:
        text = "Ваши зарегистрированные каналы:"
        for name, ch_id in channels:
            builder.button(text=f"❌ {name}", callback_data=f"delete_channel_{ch_id}")
    else:
        text = "У вас пока нет зарегистрированных каналов."
    builder.button(text="➕ Зарегистрировать новый канал", callback_data="register_channel_start")
    builder.adjust(1)
    await message.answer(text, reply_markup=builder.as_markup())


@dp.callback_query(F.data.startswith("delete_channel_"))
async def delete_channel(callback: types.CallbackQuery):
    channel_id = callback.data.split("_")[2]
    cursor.execute("DELETE FROM channels WHERE channel_id=? AND user_id=?", (channel_id, callback.from_user.id))
    conn.commit()
    await callback.answer("Канал удален!", show_alert=True)
    await my_channels(callback.message)
    await callback.message.delete()


# --- Регистрация канала (новый, улучшенный флоу) ---
@dp.callback_query(F.data == "register_channel_start")
async def register_channel_start_new(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(RegisterChannel.getting_post)
    await callback.message.edit_text(
        "Чтобы начать, **перешлите мне любой пост из вашего канала**.\n\n"
        "Я автоматически проверю ваши права администратора и соберу публичную информацию о канале."
    )
    await callback.answer()


@dp.message(RegisterChannel.getting_post, F.forward_from_chat)
async def reg_post_forwarded(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    channel_id = message.forward_from_chat.id

    await message.answer("Проверяю права администратора... ⏳")

    try:
        # 1. Admin Verification using the bot itself
        member = await bot.get_chat_member(chat_id=channel_id, user_id=user_id)
        if member.status not in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR]:
            await message.answer(
                "⚠️ **Ошибка:** Вы не являетесь администратором этого канала. Зарегистрировать канал может только администратор.")
            await state.clear()
            return

        await message.answer("✅ Права администратора подтверждены!")
        await message.answer("Собираю информацию о канале...")

        # 2. Fetch Channel Info using the bot
        chat_info = await bot.get_chat(chat_id=channel_id)

        await state.update_data(
            user_id=user_id,
            channel_id=str(channel_id),
            channel_name=chat_info.title,
            description=chat_info.description,
            photos=[]
        )

        # 3. Download Avatar using the bot
        if chat_info.photo:
            file = await bot.get_file(chat_info.photo.big_file_id)
            avatar_bytes_io = await bot.download_file(file.file_path)
            await state.update_data(avatar=avatar_bytes_io.read())

        await message.answer(
            f"Канал '{chat_info.title}' успешно распознан.\n\nТеперь давайте соберем оставшуюся информацию.")
        await state.set_state(RegisterChannel.getting_link)
        await message.answer("Отправьте ссылку на канал (например, `https://t.me/durov`).")

    except TelegramBadRequest as e:
        if "user not found" in e.message:
            await message.answer(
                "⚠️ **Ошибка:** Не могу найти вас в списке участников канала. Убедитесь, что у вас есть права администратора и вы не анонимны.")
        else:
            await message.answer(f"⚠️ **Ошибка Telegram:** {e.message}")
        await state.clear()
    except Exception as e:
        logging.error(f"Ошибка при регистрации канала: {e}")
        await message.answer(f"⚠️ Произошла непредвиденная ошибка: {e}")
        await state.clear()


@dp.message(RegisterChannel.getting_link, F.text.startswith('https://t.me/'))
async def reg_link_new(message: types.Message, state: FSMContext):
    await state.update_data(link=message.text)
    await state.set_state(RegisterChannel.getting_photos)
    await message.answer(
        "Отлично! Теперь отправьте до 8 фото, характеризующих канал, или пропустите этот шаг, нажав кнопку 'Готово'.",
        reply_markup=InlineKeyboardBuilder().button(text="➡️ Готово", callback_data="skip_photos_new").as_markup()
    )


@dp.message(RegisterChannel.getting_photos, F.photo)
async def reg_photos_collect_new(message: types.Message, state: FSMContext):
    data = await state.get_data()
    photos = data.get('photos', [])
    if len(photos) >= 8:
        await message.answer("Достигнут лимит в 8 фото. Нажмите 'Готово'.")
        return
    file = await message.bot.get_file(message.photo[-1].file_id)
    photo_path = os.path.join(CHANNEL_PHOTOS_DIR, f"{uuid.uuid4()}.jpg")
    await message.bot.download_file(file.file_path, destination=photo_path)
    photos.append(photo_path)
    await state.update_data(photos=photos)
    await message.answer(f"Фото {len(photos)}/8 добавлено.")


@dp.callback_query(F.data == "skip_photos_new", StateFilter(RegisterChannel.getting_photos))
async def reg_photos_done_new(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(RegisterChannel.getting_audience_profession)
    await callback.message.answer(
        "Понял. Теперь подробно опишите вашу целевую аудиторию.\n\n**Какая у них профессия или род занятий?**")
    await callback.answer()


@dp.message(RegisterChannel.getting_audience_profession)
async def reg_audience_profession(message: types.Message, state: FSMContext):
    await state.update_data(audience_profession=message.text)
    await state.set_state(RegisterChannel.getting_audience_location)
    await message.answer("**Где они живут (страна, город)?**")


@dp.message(RegisterChannel.getting_audience_location)
async def reg_audience_location(message: types.Message, state: FSMContext):
    await state.update_data(audience_location=message.text)
    await state.set_state(RegisterChannel.getting_audience_age)
    await message.answer("**Какой у них возраст?** (например, 25-35)")


@dp.message(RegisterChannel.getting_audience_age)
async def reg_audience_age(message: types.Message, state: FSMContext):
    await state.update_data(audience_age=message.text)
    await state.set_state(RegisterChannel.getting_audience_interests)
    await message.answer("**Чем они интересуются?**")


@dp.message(RegisterChannel.getting_audience_interests)
async def reg_audience_interests(message: types.Message, state: FSMContext):
    await state.update_data(audience_interests=message.text)
    await state.set_state(RegisterChannel.getting_channel_goal)
    await message.answer(
        "Почти готово. **Какова главная цель вашего канала?** (например, продажа услуг, информирование, развлечение)")


@dp.message(RegisterChannel.getting_channel_goal)
async def reg_channel_goal(message: types.Message, state: FSMContext):
    await state.update_data(channel_goal=message.text)
    await state.set_state(RegisterChannel.getting_language)

    builder = InlineKeyboardBuilder()
    builder.button(text="Русский", callback_data="set_lang_ru")
    builder.button(text="English", callback_data="set_lang_en")
    await message.answer(
        "И последний вопрос: **на каком основном языке ведется канал?**",
        reply_markup=builder.as_markup()
    )


@dp.callback_query(F.data.startswith("set_lang_"), StateFilter(RegisterChannel.getting_language))
async def reg_set_language(callback: types.CallbackQuery, state: FSMContext):
    lang = callback.data.split("_")[-1]
    await state.update_data(language=lang)
    data = await state.get_data()

    try:
        cursor.execute(
            """INSERT INTO channels (
                user_id, channel_name, channel_id, description, link, avatar, 
                audience_profession, audience_location, audience_age, audience_interests, channel_goal, language
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data['user_id'], data['channel_name'], data['channel_id'], data['description'], data['link'],
                data.get('avatar'),
                data['audience_profession'], data['audience_location'], data['audience_age'],
                data['audience_interests'], data['channel_goal'], data['language']
            )
        )
        channel_db_id = cursor.lastrowid
        for photo_path in data.get('photos', []):
            cursor.execute("INSERT INTO channel_photos (channel_db_id, photo_path) VALUES (?, ?)",
                           (channel_db_id, photo_path))
        conn.commit()
        await callback.message.answer("✅ Канал успешно зарегистрирован!", reply_markup=types.ReplyKeyboardRemove())
        await start(callback.message, state)
    except sqlite3.IntegrityError:
        await callback.message.answer("⚠️ Ошибка: Канал с таким ID уже зарегистрирован.")
    except Exception as e:
        logging.error(f"Ошибка сохранения канала в БД: {e}")
        await callback.message.answer(f"⚠️ Произошла ошибка при сохранении канала: {e}")
    finally:
        await state.clear()


# --- Создание поста ---
async def select_channel_for_action(message: types.Message, action: str):
    user_id = message.from_user.id
    cursor.execute("SELECT channel_name, channel_id FROM channels WHERE user_id=?", (user_id,))
    channels = cursor.fetchall()
    if not channels:
        await message.answer("У вас нет зарегистрированных каналов. Сначала добавьте канал.",
                             reply_markup=InlineKeyboardBuilder().button(text="➕ Зарегистрировать новый канал",
                                                                         callback_data="register_channel_start").as_markup())
        return False
    builder = InlineKeyboardBuilder()
    for name, ch_id in channels:
        builder.button(text=name, callback_data=f"channel_selected_{action}_{ch_id}")
    builder.adjust(1)
    await message.answer("Выберите канал для публикации:", reply_markup=builder.as_markup())
    return True


@dp.message(F.text == "📝 Создать пост")
async def create_post_start(message: types.Message, state: FSMContext):
    if await select_channel_for_action(message, "create"):
        await state.set_state(CreatePost.source_choice)


@dp.callback_query(F.data.startswith("channel_selected_create_"))
async def create_post_channel_selected(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(target_channel_id=callback.data.split("_")[-1])
    builder = InlineKeyboardBuilder()
    builder.button(text="Использовать данные канала", callback_data="create_from_channel_data")
    builder.button(text="Заполнить данные заново", callback_data="create_fill_new")
    builder.adjust(1)
    await callback.message.edit_text("Откуда взять информацию для поста?", reply_markup=builder.as_markup())


@dp.callback_query(F.data == "create_from_channel_data")
async def create_from_channel_data(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cursor.execute("""
        SELECT audience_profession, audience_location, audience_age, audience_interests, channel_goal, link 
        FROM channels 
        WHERE channel_id=?
    """, (data['target_channel_id'],))
    ch_data = cursor.fetchone()

    if not ch_data:
        await callback.message.edit_text("⚠️ Не удалось найти данные для этого канала. Пожалуйста, попробуйте снова.")
        await callback.answer()
        return

    # Форматируем детальную информацию о ЦА в одну строку
    audience_full_description = (
        f"Профессия: {ch_data[0] or 'не указано'}\n"
        f"Место жительства: {ch_data[1] or 'не указано'}\n"
        f"Возраст: {ch_data[2] or 'не указано'}\n"
        f"Интересы: {ch_data[3] or 'не указано'}"
    )

    await state.update_data(
        post_audience=audience_full_description,
        post_goal=ch_data[4],
        post_link=ch_data[5]
    )

    await state.set_state(CreatePost.prompt)
    await callback.message.edit_text("Данные канала загружены. Введите основную тему поста.")
    await callback.answer()


@dp.callback_query(F.data == "create_fill_new")
async def create_fill_new(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(CreatePost.goal)
    await callback.message.edit_text("Введите цель этого поста.")


@dp.message(CreatePost.goal)
async def post_goal(message: types.Message, state: FSMContext):
    await state.update_data(post_goal=message.text)
    await state.set_state(CreatePost.audience)
    await message.answer("Для кого этот пост?")


@dp.message(CreatePost.audience)
async def post_audience(message: types.Message, state: FSMContext):
    await state.update_data(post_audience=message.text)
    await state.set_state(CreatePost.prompt)
    await message.answer("Теперь введите основную тему поста.")


async def generate_and_show_post_text(message: types.Message, state: FSMContext):
    await message.answer("� Генерирую текст... Это может занять до 30 секунд.")
    data = await state.get_data()

    # Получаем язык канала из базы данных
    cursor.execute("SELECT language FROM channels WHERE channel_id=?", (data['target_channel_id'],))
    lang_data = cursor.fetchone()
    language = lang_data[0] if lang_data else 'Русский'  # По умолчанию русский

    full_prompt = POST_TEMPLATE.format(
        goal=data.get('post_goal', ''),
        audience=data.get('post_audience', ''),
        prompt=data.get('post_prompt', ''),
        cta=data.get('post_cta', ''),
        link=data.get('post_link', ''),
        language=language
    )
    generated_text = await generate_with_openai(full_prompt)
    if not generated_text:
        await message.answer("⚠️ Ошибка при генерации текста. Попробуйте снова.")
        await state.clear()
        return
    await state.update_data(post_text=generated_text)
    await message.answer("Вот что получилось:")
    await message.answer(clean_html(generated_text), disable_web_page_preview=True)
    await state.set_state(CreatePost.media_choice)
    await choose_media_options(message, state, "create")


@dp.message(CreatePost.prompt)
async def post_prompt(message: types.Message, state: FSMContext):
    data = await state.get_data()
    await state.update_data(post_prompt=message.text)
    if 'post_cta' not in data:
        await state.set_state(CreatePost.cta)
        await message.answer("Какой призыв к действию?")
    else:
        await generate_and_show_post_text(message, state)


@dp.message(CreatePost.cta)
async def post_cta(message: types.Message, state: FSMContext):
    await state.update_data(post_cta=message.text)
    data = await state.get_data()
    if 'post_link' in data and data['post_link']:
        await generate_and_show_post_text(message, state)
    else:
        await state.set_state(CreatePost.link)
        await message.answer("Вставьте ссылку, если она нужна в посте.")


@dp.message(CreatePost.link)
async def post_link(message: types.Message, state: FSMContext):
    await state.update_data(post_link=message.text)
    await generate_and_show_post_text(message, state)


# --- Копирование поста ---
@dp.message(F.text == "🔄 Скопировать пост")
async def copy_post_start(message: types.Message, state: FSMContext):
    if await select_channel_for_action(message, "copy"):
        await state.set_state(CopyPost.link_input)


@dp.callback_query(F.data.startswith("channel_selected_copy_"))
async def copy_post_channel_selected(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(target_channel_id=callback.data.split("_")[-1])
    await state.set_state(CopyPost.link_input)
    await callback.message.edit_text("Отправьте ссылку на пост или канал для копирования.")


async def process_copied_post(message: types.Message, state: FSMContext, msg):
    await message.answer("Пост получен. Делаю рерайт текста...")
    data = await state.get_data()

    # Получаем язык канала из базы данных
    cursor.execute("SELECT language FROM channels WHERE channel_id=?", (data['target_channel_id'],))
    lang_data = cursor.fetchone()
    language = lang_data[0] if lang_data else 'Русский'

    new_text = await generate_with_openai(PARAPHRASE_TEMPLATE.format(text=msg.text, language=language))
    if not new_text:
        await message.answer("⚠️ Не удалось перефразировать текст.")
        await state.clear()
        return
    await state.update_data(post_text=new_text)
    original_media_path = None
    if msg.media and (isinstance(msg.media, MessageMediaPhoto) or isinstance(msg.media, MessageMediaDocument)):
        await message.answer("Скачиваю медиа из оригинала...")
        original_media_path = await tg_client.download_media(msg.media, file=MEDIA_DIR)
        await state.update_data(original_media_path=original_media_path)
    await message.answer("Вот перефразированный текст:")
    await message.answer(clean_html(new_text), disable_web_page_preview=True)
    await state.set_state(CopyPost.media_choice)
    await choose_media_options(message, state, "copy")


@dp.message(CopyPost.link_input, F.text.startswith("https://t.me/"))
async def copy_link_received(message: types.Message, state: FSMContext):
    await message.answer("⏳ Ищу пост...")
    async with telethon_lock:
        if not tg_client.is_connected(): await tg_client.start()
        try:
            parts = message.text.strip().split('/')
            entity = parts[3]
            post_id = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else None
            if post_id:
                msg = await tg_client.get_messages(entity, ids=post_id)
                if not msg or not msg.text:
                    await message.answer("⚠️ Пост не найден или в нем нет текста.")
                    return
                await process_copied_post(message, state, msg)
            else:
                messages = await tg_client.get_messages(entity, limit=10)
                valid_posts = [m for m in messages if m and m.text and not m.sticker][:5]
                if not valid_posts:
                    await message.answer("⚠️ Не нашел подходящих постов в этом канале.")
                    return
                await state.update_data(source_channel_entity=entity)
                builder = InlineKeyboardBuilder()
                for i, msg in enumerate(valid_posts):
                    builder.button(text=f"Пост #{i + 1}: {msg.text[:30]}...", callback_data=f"copy_select_{msg.id}")
                builder.adjust(1)
                await state.set_state(CopyPost.post_choice)
                await message.answer("Выберите пост для копирования:", reply_markup=builder.as_markup())
        except Exception as e:
            await message.answer(f"⚠️ Ошибка: {e}")
            await state.clear()


@dp.callback_query(F.data.startswith("copy_select_"), StateFilter(CopyPost.post_choice))
async def copy_post_selected(callback: types.CallbackQuery, state: FSMContext):
    post_id = int(callback.data.split("_")[-1])
    data = await state.get_data()
    async with telethon_lock:
        if not tg_client.is_connected(): await tg_client.start()
        msg = await tg_client.get_messages(data['source_channel_entity'], ids=post_id)
        await process_copied_post(callback.message, state, msg)


# --- Выбор медиа и публикация (общие хендлеры) ---
async def choose_media_options(message: types.Message, state: FSMContext, action_type: str):
    data = await state.get_data()
    builder = InlineKeyboardBuilder()
    builder.button(text="📎 Прикрепить свои медиа", callback_data=f"media_upload_{action_type}")
    builder.button(text="🎨 Сгенерировать нейросетью", callback_data=f"media_generate_{action_type}")
    builder.button(text="🌐 Найти в Google", callback_data=f"media_search_{action_type}")
    if action_type == "copy" and data.get('original_media_path'):
        builder.button(text="🖼️ Взять из оригинала", callback_data="media_original")
    builder.button(text="✍️ Оставить только текст", callback_data=f"media_none_{action_type}")
    builder.adjust(1)
    await message.answer("Теперь выберите, что делать с медиа:", reply_markup=builder.as_markup())


async def confirm_post_creation(message: types.Message, state: FSMContext, action_type: str):
    if action_type == "create":
        await state.set_state(CreatePost.confirm)
    else:
        await state.set_state(CopyPost.confirm)
    data = await state.get_data()
    await message.answer("✨ *ПРЕДПРОСМОТР ПОСТА* ✨", parse_mode="Markdown")
    try:
        await send_post_to_channel(message.chat.id, data.get('post_text', ''), data.get('final_media', []))
    except Exception as e:
        await message.answer(f"Не удалось сформировать превью: {e}")
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Опубликовать сейчас", callback_data="publish_now")
    builder.button(text="🗓 Запланировать", callback_data="publish_schedule")
    builder.button(text="❌ Отменить", callback_data="publish_cancel")
    builder.adjust(2, 1)
    await message.answer("Все верно? Публикуем или планируем?", reply_markup=builder.as_markup())


@dp.callback_query(F.data.startswith("media_upload_"))
async def media_upload_start(callback: types.CallbackQuery, state: FSMContext):
    action_type = callback.data.split('_')[-1]
    await state.set_state(CreatePost.media_upload if action_type == "create" else CopyPost.media_upload)
    await state.update_data(uploaded_media=[])
    await callback.message.edit_text("Отправляйте фото (до 8 штук). Когда закончите, нажмите 'Готово'.",
                                     reply_markup=InlineKeyboardBuilder().button(text="✅ Готово",
                                                                                 callback_data=f"upload_done_{action_type}").as_markup())


@dp.message(StateFilter(CreatePost.media_upload, CopyPost.media_upload), F.photo)
async def media_upload_process(message: types.Message, state: FSMContext):
    data = await state.get_data()
    media_list = data.get('uploaded_media', [])
    if len(media_list) >= 8:
        await message.answer("Достигнут лимит в 8 фото. Нажмите 'Готово'.")
        return
    file = await message.bot.get_file(message.photo[-1].file_id)
    file_path = os.path.join(MEDIA_DIR, f"{uuid.uuid4()}.jpg")
    await message.bot.download(file, destination=file_path)
    media_list.append(file_path)
    await state.update_data(uploaded_media=media_list)
    await message.answer(f"Фото {len(media_list)}/8 добавлено.")


@dp.callback_query(F.data.startswith("upload_done_"))
async def media_upload_done(callback: types.CallbackQuery, state: FSMContext):
    action_type = callback.data.split('_')[-1]
    data = await state.get_data()
    await state.update_data(final_media=data.get('uploaded_media', []))
    await confirm_post_creation(callback.message, state, action_type)


@dp.callback_query(F.data.startswith("media_generate_"))
async def media_generate(callback: types.CallbackQuery, state: FSMContext):
    action_type = callback.data.split('_')[-1]
    data = await state.get_data()
    await callback.message.edit_text("🎨 Генерирую изображение...")
    prompt = await generate_with_openai(IMAGE_PROMPT_TEMPLATE.format(text=data.get('post_text')))
    image_url = await generate_image_with_openai(prompt) if prompt else None
    image_path = await download_and_clean_image(image_url) if image_url else None
    if not image_path:
        await callback.message.answer(
            "⚠️ Не удалось сгенерировать изображение. Пожалуйста, попробуйте снова или выберите другой способ.")
        await choose_media_options(callback.message, state, action_type)
        return
    await state.update_data(final_media=[image_path])
    await confirm_post_creation(callback.message, state, action_type)


@dp.callback_query(F.data.startswith("media_search_"))
async def media_search(callback: types.CallbackQuery, state: FSMContext):
    action_type = callback.data.split('_')[-1]
    data = await state.get_data()
    await callback.message.edit_text("🌐 Ищу изображение в Google...")
    query = await generate_with_openai(SEARCH_QUERY_TEMPLATE.format(text=data.get('post_text')))

    if not query:
        await callback.message.answer(
            "⚠️ Не удалось создать поисковый запрос для Google. Пожалуйста, попробуйте снова или выберите другой способ.")
        await choose_media_options(callback.message, state, action_type)
        return

    image_url = await search_google_image(query)

    if not image_url:
        await callback.message.answer(
            f"⚠️ К сожалению, по запросу `{query}` ничего не найдено. Попробуйте снова или выберите другой способ.")
        await choose_media_options(callback.message, state, action_type)
        return

    logging.info(f"Попытка скачать и обработать изображение по URL: {image_url}")
    image_path = await download_and_clean_image(image_url)

    if not image_path:
        await callback.message.answer(
            "⚠️ Не удалось скачать или обработать найденное изображение. Возможно, оно повреждено или в неподдерживаемом формате. Пожалуйста, попробуйте снова или выберите другой способ.")
        await choose_media_options(callback.message, state, action_type)
        return

    await state.update_data(final_media=[image_path])
    await confirm_post_creation(callback.message, state, action_type)


@dp.callback_query(F.data == "media_original")
async def media_original(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.update_data(final_media=[data.get('original_media_path')] if data.get('original_media_path') else [])
    await confirm_post_creation(callback.message, state, "copy")


@dp.callback_query(F.data.startswith("media_none_"))
async def media_none(callback: types.CallbackQuery, state: FSMContext):
    action_type = callback.data.split('_')[-1]
    await state.update_data(final_media=[])
    await confirm_post_creation(callback.message, state, action_type)


@dp.callback_query(F.data == "publish_now", StateFilter(CreatePost.confirm, CopyPost.confirm))
async def publish_now(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await callback.message.edit_text("Публикую пост...")
    try:
        await send_post_to_channel(data['target_channel_id'], data['post_text'], data.get('final_media', []))
        await callback.message.answer("✅ Пост успешно опубликован!")
    except Exception as e:
        await callback.message.answer(f"⚠️ Ошибка при публикации: {e}")
    finally:
        for path in data.get('final_media', []):
            if os.path.exists(path): os.remove(path)
        await start(callback.message, state)


@dp.callback_query(F.data == "publish_schedule", StateFilter(CreatePost.confirm, CopyPost.confirm))
async def publish_schedule_start(callback: types.CallbackQuery, state: FSMContext):
    current_state = await state.get_state()
    await state.set_state(CreatePost.schedule_time if "CreatePost" in current_state else CopyPost.schedule_time)
    await callback.message.edit_text("Введите дату и время публикации в формате `ГГГГ-ММ-ДД ЧЧ:ММ`.")


@dp.message(StateFilter(CreatePost.schedule_time, CopyPost.schedule_time))
async def publish_schedule_set(message: types.Message, state: FSMContext):
    try:
        schedule_time = datetime.strptime(message.text, "%Y-%m-%d %H:%M")
        if schedule_time < datetime.now() or schedule_time > datetime.now() + timedelta(days=365):
            await message.answer("Некорректная дата. Планировать можно на год вперед от текущего момента.")
            return
        data = await state.get_data()
        post_id = str(uuid.uuid4())
        cursor.execute(
            "INSERT INTO scheduled_posts (id, user_id, channel_id, text, media, schedule_time) VALUES (?, ?, ?, ?, ?, ?)",
            (post_id, message.from_user.id, data['target_channel_id'], data['post_text'],
             json.dumps(data.get('final_media', [])), schedule_time.isoformat()))
        conn.commit()
        scheduler.add_job(publish_post_job, 'date', run_date=schedule_time, args=[post_id], id=post_id)
        await message.answer(f"✅ Пост запланирован на {schedule_time.strftime('%d.%m.%Y в %H:%M')}.")
        await start(message, state)
    except ValueError:
        await message.answer("Неверный формат даты. Пожалуйста, используйте `ГГГГ-ММ-ДД ЧЧ:ММ`.")


@dp.callback_query(F.data == "publish_cancel", StateFilter(CreatePost.confirm, CopyPost.confirm))
async def publish_cancel(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    for path in data.get('final_media', []):
        if os.path.exists(path): os.remove(path)
    await callback.message.edit_text("Действие отменено.")
    await start(callback.message, state)


# =============================================================================
# --- 10. ЗАПУСК БОТА ---
# =============================================================================
async def main():
    setup_database()
    scheduler.start()
    load_scheduled_jobs()
    await tg_client.start()
    logging.info("Бот запущен и готов к работе.")
    await dp.start_polling(bot)


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Бот остановлен.")
