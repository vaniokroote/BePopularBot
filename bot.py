#!/usr/bin/env python
# -*- coding: utf-8 -*-
import logging
import asyncio
import random
import sqlite3
import os
from telegram.ext import CallbackContext
from datetime import datetime
import time
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes, MessageHandler, filters
# Целевое количество каналов для запуска
TARGET_CHANNELS = 1000  # можете изменить на своё число
# ID администраторов (можно указать несколько через запятую)
ADMIN_IDS = [863816927]  # замените на реальные ID
REFERRAL_BONUS = 50  # баллов за приглашённого друга
# Включи логирование, чтобы видеть ошибки
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)
# Стоимость одного показа (в баллах)
PRICE_PER_VIEW = 1  # 1 балл = 1 показ
# Токен бота (замените на свой, если нужно)
TOKEN = "8755418772:AAEeXU8x5uth1howcPNhyC65z5GLRCaZVd8"  # Убедитесь, что токен правильный!
# Набор бонусов и их вероятности (в процентах)
BONUS_VALUES = [20, 50, 80, 200, 350, 500, 600, 700, 800, 900, 999]
BONUS_WEIGHTS = [20, 35, 25, 10, 5, 2.5, 1.5, 0.5, 0.3, 0.2, 0.1]
# Кэш для хранения результатов частых запросов
cache = {
    'channels_count': {'value': 0, 'timestamp': 0},
    'active_users_count': {'value': 0, 'timestamp': 0},
    # можно добавить другие
}

CACHE_TTL = 60  # время жизни кэша в секундах (1 минута)
# --- Работа с базой данных SQLite ---
def init_db():
    """Создаёт таблицы, если их нет"""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Таблица пользователей (с bonus_claimed)
    cur.execute("""CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    balance INTEGER DEFAULT 0,
    registered_channel TEXT,
    bonus_claimed INTEGER DEFAULT 0,
    notified_launch INTEGER DEFAULT 0,
    last_action_time REAL DEFAULT 0,
    daily_actions INTEGER DEFAULT 0,
    last_action_date TEXT DEFAULT '',
    last_reminder_sent REAL DEFAULT 0,
    referrer_id INTEGER DEFAULT 0,
    referrals_count INTEGER DEFAULT 0,
    completed_tasks INTEGER DEFAULT 0,
    violations_count INTEGER DEFAULT 0,       
    violations_date TEXT DEFAULT '',           
    blocked_until REAL DEFAULT 0              
)""")

    # Таблица каналов
    cur.execute("""CREATE TABLE IF NOT EXISTS channels (
        channel_id TEXT PRIMARY KEY,
        owner_id INTEGER,
        title TEXT,
        total_views INTEGER DEFAULT 0,
        shown_count INTEGER DEFAULT 0,
        is_active BOOLEAN DEFAULT 1,
        bot_added BOOLEAN DEFAULT 0
    )""")

    # Таблица задач
    cur.execute("""CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        channel_id TEXT,
        status TEXT DEFAULT 'pending'
    )""")

    cur.execute("""CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
    )""")

    cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('ad_text', 'Здесь могла быть ваша реклама! 🎯')")

    cur.execute("""CREATE TABLE IF NOT EXISTS support_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        username TEXT,
        message TEXT,
        timestamp REAL,
        status TEXT DEFAULT 'unread'
    )""")

    cur.execute("""CREATE TABLE IF NOT EXISTS pending_rewards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    channel_id TEXT,
    reward_amount INTEGER DEFAULT 1,         
    checked_time REAL,                       
    status TEXT DEFAULT 'pending'            
    )""")
    
    # Индексы для ускорения запросов
    cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user_status ON tasks (user_id, status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_channels_owner ON channels (owner_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_channels_views ON channels (total_views, shown_count)")

    conn.commit()
    conn.close()

def save_support_message(user_id, username, message):
    """Сохраняет сообщение пользователя в базу."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute('''
        INSERT INTO support_messages (user_id, username, message, timestamp, status)
        VALUES (?, ?, ?, ?, 'unread')
    ''', (user_id, username, message, time.time()))
    conn.commit()
    conn.close()

def get_unread_messages():
    """Возвращает список непрочитанных сообщений."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute("SELECT id, user_id, username, message, timestamp FROM support_messages WHERE status='unread' ORDER BY timestamp")
    rows = cur.fetchall()
    conn.close()
    return rows

def mark_message_read(msg_id):
    """Помечает сообщение как прочитанное."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute("UPDATE support_messages SET status='read' WHERE id=?", (msg_id,))
    conn.commit()
    conn.close()

def is_admin(user_id):
    return user_id in ADMIN_IDS

def get_cached_channels_count():
    now = time.time()
    if now - cache['channels_count']['timestamp'] > CACHE_TTL:
        # Пересчитываем
        conn = sqlite3.connect('users.db')
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM channels")
        cache['channels_count']['value'] = cur.fetchone()[0]
        conn.close()
        cache['channels_count']['timestamp'] = now
    return cache['channels_count']['value']

def get_cached_active_users_count():
    now = time.time()
    if now - cache['active_users_count']['timestamp'] > CACHE_TTL:
        conn = sqlite3.connect('users.db')
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users WHERE registered_channel IS NOT NULL")
        cache['active_users_count']['value'] = cur.fetchone()[0]
        conn.close()
        cache['active_users_count']['timestamp'] = now
    return cache['active_users_count']['value']
def get_ad_text():
    """Возвращает текущий рекламный текст из базы данных."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key='ad_text'")
    row = cur.fetchone()
    conn.close()
    return row[0] if row else "Здесь могла быть ваша реклама! 🎯"

def set_ad_text(text):
    """Устанавливает новый рекламный текст в базу данных."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute("REPLACE INTO settings (key, value) VALUES ('ad_text', ?)", (text,))
    conn.commit()
    conn.close()

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_admin(user_id):
        await update.message.reply_text("⛔ Доступ запрещён.")
        return

    keyboard = [
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton("📢 Рассылка", callback_data="admin_broadcast")],
        [InlineKeyboardButton("🔄 Сброс пользователя", callback_data="admin_reset_user")],
        [InlineKeyboardButton("➕ Начислить баллы", callback_data="admin_add_balance")],
        [InlineKeyboardButton("📨 Сообщения", callback_data="admin_messages")],  # <-- новая кнопка
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("🔧 Панель администратора:", reply_markup=reply_markup)
async def notify_users_about_launch(context: ContextTypes.DEFAULT_TYPE):
    """Отправляет уведомление о запуске всем пользователям, которые ещё не получали его."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    # Выбираем пользователей, которые ещё не получали уведомление (можно ограничить только теми, у кого есть канал)
    cur.execute('SELECT user_id FROM users WHERE notified_launch = 0')
    users = cur.fetchall()
    if not users:
        conn.close()
        return

    text = (
        "🎉 **Бот BePopular официально запущен!**\n\n"
        "Цель в 1000 каналов достигнута. Теперь вы можете:\n"
        "– Зарабатывать баллы, подписываясь на каналы (/earn)\n"
        "– Покупать показы для своего канала (/buy)\n\n"
        "💰 **Ваш приветственный бонус ждёт вас!**\n"
        "Просто введите команду /start, чтобы получить случайное количество баллов от 20 до 999 и начать пользоваться ботом."
    )

    sent_count = 0
    for (user_id,) in users:
        try:
            await context.bot.send_message(chat_id=user_id, text=text, parse_mode='Markdown')
            cur.execute('UPDATE users SET notified_launch = 1 WHERE user_id = ?', (user_id,))
            sent_count += 1
            await asyncio.sleep(0.05)  # задержка, чтобы избежать flood-блокировки
        except Exception as e:
            print(f"Не удалось отправить уведомление пользователю {user_id}: {e}")
            # Если пользователь заблокировал бота или ещё что-то, просто пропускаем

    conn.commit()
    conn.close()
    print(f"📢 Уведомления о запуске отправлены {sent_count} пользователям.")
async def is_bot_admin(bot, channel_username):
    """Проверяет, является ли бот администратором канала."""
    try:
        bot_user = await bot.get_me()
        member = await bot.get_chat_member(chat_id=f"@{channel_username}", user_id=bot_user.id)
        return member.status == 'administrator'
    except Exception as e:
        # Если канал не существует, бот не в админах или другие ошибки
        print(f"Ошибка проверки админства: {e}")
        return False
async def check_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Проверяет админство бота и подписку владельца на свой канал."""
    user_id = update.effective_user.id
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    cur.execute('SELECT registered_channel FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    if not row or not row[0]:
        await update.message.reply_text("Сначала зарегистрируйте канал через /register.")
        conn.close()
        return

    channel = row[0]
    bot = context.bot
    is_admin = await is_bot_admin(bot, channel)

    if is_admin:
        try:
            owner_member = await bot.get_chat_member(chat_id=f"@{channel}", user_id=user_id)
            owner_status = owner_member.status
            if owner_status in ['creator', 'administrator', 'member']:
                cur.execute('UPDATE channels SET bot_added = 1, is_active = 1 WHERE channel_id = ?', (channel,))
                conn.commit()
                # Обновляем клавиатуру: убираем кнопку проверки
                await update.message.reply_text(
                    f"✅ Бот является администратором, и вы подписаны на канал @{channel}.\n"
                    "Канал активирован. Теперь вы можете покупать показы через /buy или в магазине.",
                    reply_markup=get_main_keyboard(user_id)
                )
            else:
                cur.execute('UPDATE channels SET bot_added = 1, is_active = 0 WHERE channel_id = ?', (channel,))
                conn.commit()
                await update.message.reply_text(
                    f"⚠️ Бот является администратором, но вы **не подписаны** на свой канал @{channel}.\n"
                    "Пожалуйста, подпишитесь на канал и повторите /check для активации.",
                    reply_markup=get_main_keyboard(user_id)  # можно оставить старую клавиатуру, но для единообразия тоже обновим
                )
        except Exception as e:
            cur.execute('UPDATE channels SET bot_added = 1, is_active = 0 WHERE channel_id = ?', (channel,))
            conn.commit()
            await update.message.reply_text(
                f"❌ Не удалось проверить вашу подписку на канал @{channel}.\n"
                "Убедитесь, что вы подписаны, и попробуйте снова.",
                reply_markup=get_main_keyboard(user_id)
            )
    else:
        cur.execute('UPDATE channels SET bot_added = 0, is_active = 0 WHERE channel_id = ?', (channel,))
        conn.commit()
        await update.message.reply_text(
            f"❌ Бот не является администратором канала @{channel}.\n"
            "Добавьте бота в администраторы и повторите /check.",
            reply_markup=get_main_keyboard(user_id)
        )

    conn.close()
async def periodic_admin_check(context: CallbackContext):
    """
    Периодическая задача: проверяет все активные каналы:
      - наличие бота в администраторах,
      - подписку владельца на свой канал.
    Если что-то не так, деактивирует канал (is_active = 0) и уведомляет владельца.
    """
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Выбираем все активные каналы
    cur.execute('SELECT channel_id, owner_id FROM channels WHERE is_active = 1')
    channels = cur.fetchall()

    deactivated = 0
    for (channel_id, owner_id) in channels:
        try:
            bot = context.bot
            is_admin = await is_bot_admin(bot, channel_id)
            if is_admin:
                # Проверяем подписку владельца
                try:
                    owner_member = await bot.get_chat_member(chat_id=f"@{channel_id}", user_id=owner_id)
                    if owner_member.status not in ['creator', 'administrator', 'member']:
                        # Владелец не подписан
                        cur.execute('UPDATE channels SET is_active = 0 WHERE channel_id = ?', (channel_id,))
                        deactivated += 1
                        await context.bot.send_message(
                            chat_id=owner_id,
                            text=f"⚠️ Вы отписались от своего канала @{channel_id}. Канал деактивирован. Подпишитесь и выполните /check для активации."
                        )
                except Exception as e:
                    # Ошибка при проверке подписки (например, канал приватный)
                    print(f"Ошибка проверки подписки владельца канала {channel_id}: {e}")
                    # Для безопасности деактивируем
                    cur.execute('UPDATE channels SET is_active = 0 WHERE channel_id = ?', (channel_id,))
                    deactivated += 1
            else:
                # Бот не админ – деактивируем
                cur.execute('UPDATE channels SET is_active = 0 WHERE channel_id = ?', (channel_id,))
                deactivated += 1
                await context.bot.send_message(
                    chat_id=owner_id,
                    text=f"⚠️ Бот потерял права администратора в канале @{channel_id}.\n"
                         "Канал деактивирован. Пожалуйста, добавьте бота в администраторы и выполните /check для восстановления."
                )
        except Exception as e:
            print(f"Общая ошибка при проверке канала {channel_id}: {e}")

    conn.commit()
    conn.close()
    print(f"🔍 Фоновая проверка завершена. Деактивировано каналов: {deactivated}")
async def check_pending_rewards(context: CallbackContext):
    """Проверяет отложенные награды: если пользователь отписался – списывает баллы и возвращает владельцу."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    now = time.time()
    cur.execute('''
        SELECT id, user_id, channel_id, reward_amount FROM pending_rewards
        WHERE status = 'pending' AND checked_time <= ?
    ''', (now,))
    pending = cur.fetchall()

    if not pending:
        conn.close()
        return

    today = datetime.now().date().isoformat()

    for (pid, user_id, channel_id, reward_amount) in pending:
        try:
            bot = context.bot
            is_subscribed = await check_subscription(bot, user_id, channel_id)

            if is_subscribed:
                # Подписка сохранилась – просто помечаем как paid, ничего не начисляем (уже начислено)
                cur.execute('UPDATE pending_rewards SET status = "paid" WHERE id = ?', (pid,))
                # Здесь НЕ увеличиваем completed_tasks и НЕ отправляем рекламу – это уже сделано сразу
            else:
                # Пользователь отписался – списываем баллы (может уйти в минус)
                cur.execute('UPDATE users SET balance = balance - ? WHERE user_id = ?', (reward_amount, user_id))
                # Возвращаем баллы владельцу канала
                cur.execute('SELECT owner_id FROM channels WHERE channel_id = ?', (channel_id,))
                owner = cur.fetchone()
                if owner:
                    owner_id = owner[0]
                    cur.execute('UPDATE users SET balance = balance + ? WHERE user_id = ?', (reward_amount, owner_id))
                    try:
                        await context.bot.send_message(
                            chat_id=owner_id,
                            text=f"⚠️ Пользователь {user_id} отписался от вашего канала @{channel_id} после получения баллов. "
                                 f"Вам возвращён {reward_amount} балл."
                        )
                    except:
                        pass

                # Увеличиваем счётчик нарушений
                cur.execute('SELECT violations_count, violations_date FROM users WHERE user_id = ?', (user_id,))
                row = cur.fetchone()
                if row:
                    vcount, vdate = row
                    if vdate == today:
                        vcount += 1
                    else:
                        vcount = 1
                        vdate = today
                else:
                    vcount = 1
                    vdate = today

                cur.execute('UPDATE users SET violations_count = ?, violations_date = ? WHERE user_id = ?',
                            (vcount, vdate, user_id))

                if vcount >= 30:
                    blocked_until = now + 24 * 3600
                    cur.execute('UPDATE users SET blocked_until = ? WHERE user_id = ?', (blocked_until, user_id))
                    try:
                        await context.bot.send_message(
                            chat_id=user_id,
                            text="🚫 Вы превысили лимит отписок за день. Команда /earn заблокирована на 24 часа."
                        )
                    except:
                        pass

                cur.execute('UPDATE pending_rewards SET status = "violation" WHERE id = ?', (pid,))

        except Exception as e:
            print(f"Ошибка при обработке pending_reward {pid}: {e}")

    conn.commit()
    conn.close()
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_admin(user_id):
        return
    cleared = False
    for key in ['awaiting_broadcast', 'awaiting_reset_user', 'awaiting_add_balance']:
        if context.user_data.pop(key, None):
            cleared = True
    if cleared:
        await update.message.reply_text("❌ Действие отменено.")
    else:
        await update.message.reply_text("Нет активного действия.")
def get_main_keyboard(user_id):
    """Возвращает ReplyKeyboardMarkup с основными командами, учитывая статус админства."""
    # По умолчанию кнопки
    keyboard = [
        ["📢 Заработать", "🛒 Магазин"],
        ["ℹ️ Помощь"]
    ]
    # Проверяем, нужно ли показывать кнопку проверки админки
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute('''
        SELECT c.bot_added 
        FROM users u
        LEFT JOIN channels c ON u.registered_channel = c.channel_id
        WHERE u.user_id = ?
    ''', (user_id,))
    row = cur.fetchone()
    conn.close()
    # Если канал зарегистрирован и бот не админ (bot_added = 0), показываем кнопку
    if row is not None and row[0] == 0:
        # Вставляем кнопку проверки вторым рядом, например
        keyboard.insert(1, ["🔍 Проверить админку"])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=False)
async def distribute_bonus_to_early_users():
    """
    Начисляет бонус всем пользователям, у которых зарегистрирован канал,
    и которые ещё не получали бонус (bonus_claimed = 0).
    Вызывается автоматически при достижении цели.
    """
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Выбираем всех пользователей с registered_channel не NULL и bonus_claimed = 0
    cur.execute('''
        SELECT user_id FROM users
        WHERE registered_channel IS NOT NULL AND bonus_claimed = 0
    ''')
    users = cur.fetchall()

    if not users:
        conn.close()
        return

    # Для каждого пользователя выбираем случайный бонус и начисляем
    for (user_id,) in users:
        bonus = random.choices(BONUS_VALUES, weights=BONUS_WEIGHTS)[0]
        cur.execute('''
            UPDATE users SET balance = balance + ?, bonus_claimed = 1
            WHERE user_id = ?
        ''', (bonus, user_id))

    conn.commit()
    conn.close()

    print(f"🎁 Бонусы начислены {len(users)} пользователям, зарегистрировавшим каналы до запуска.")
import time
from datetime import datetime, timedelta

async def send_channel_reminders(context: CallbackContext):
    """
    Периодическая задача: отправляет напоминания пользователям,
    которые давно не проявляли активность и имеют доступные каналы для подписки.
    """
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Порог неактивности: например, 3 дня (в секундах)
    inactivity_threshold = 3 * 24 * 3600
    now = time.time()
    min_last_action = now - inactivity_threshold

    # Выбираем пользователей с зарегистрированным каналом,
    # которые не получали напоминание последние 3 дня (или никогда)
    # и у которых последнее действие было раньше порога
    cur.execute('''
        SELECT user_id, username, last_reminder_sent FROM users
        WHERE registered_channel IS NOT NULL
          AND last_action_time < ?
          AND (last_reminder_sent < ? OR last_reminder_sent = 0)
    ''', (min_last_action, now - inactivity_threshold))

    users_to_notify = cur.fetchall()
    if not users_to_notify:
        conn.close()
        return

    # Проверяем, есть ли вообще активные каналы в системе
    cur.execute('SELECT COUNT(*) FROM channels WHERE total_views > shown_count')
    total_active = cur.fetchone()[0]
    if total_active == 0:
        conn.close()
        return  # нечего предлагать

    sent_count = 0
    for (user_id, username, last_reminder) in users_to_notify:
        try:
            # Дополнительно можно проверить, есть ли для этого пользователя новые каналы
            # (которые он ещё не смотрел). Но для упрощения будем считать, что если есть хоть один активный канал, то уведомляем.
            # Если хотите точнее, можно сделать подзапрос как в send_next_channel.
            cur.execute('''
                SELECT COUNT(*) FROM channels
                WHERE owner_id != ?
                  AND total_views > shown_count
                  AND channel_id NOT IN (
                      SELECT channel_id FROM tasks
                      WHERE user_id = ? AND status IN ('completed', 'skipped')
                  )
            ''', (user_id, user_id))
            available_for_user = cur.fetchone()[0]
            if available_for_user == 0:
                continue  # для этого пользователя нет новых каналов

            text = (
                "👋 Привет! Давно не виделись.\n"
                f"В боте появились новые каналы для подписки. "
                f"Сейчас доступно {available_for_user} каналов.\n"
                "Зайди и заработай баллы: /earn"
            )
            await context.bot.send_message(chat_id=user_id, text=text)
            # Обновляем время последнего напоминания
            cur.execute('UPDATE users SET last_reminder_sent = ? WHERE user_id = ?', (now, user_id))
            sent_count += 1
            await asyncio.sleep(0.05)  # небольшая задержка
        except Exception as e:
            print(f"Не удалось отправить уведомление пользователю {user_id}: {e}")

    conn.commit()
    conn.close()
    print(f"📨 Отправлено напоминаний: {sent_count}")
# --- Команда /start ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    username = user.username

    # --- Проверяем реферальный аргумент ---
    referrer_id = 0
    if context.args and context.args[0].startswith('ref'):
        try:
            referrer_id = int(context.args[0][3:])  # отрезаем 'ref'
            # Нельзя приглашать самого себя
            if referrer_id == user_id:
                referrer_id = 0
        except ValueError:
            referrer_id = 0

    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    cur.execute('SELECT bonus_claimed, balance FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()

    if row is None:
        # Новый пользователь – вставляем с referrer_id (если есть)
        cur.execute('''
            INSERT INTO users (user_id, username, balance, registered_channel, bonus_claimed, referrer_id)
            VALUES (?, ?, 0, NULL, 0, ?)
        ''', (user_id, username, referrer_id))
        balance = 0
        claimed = 0
    else:
        # Существующий пользователь – просто обновляем username
        claimed = row[0]
        balance = row[1]
        cur.execute('UPDATE users SET username = ? WHERE user_id = ?', (username, user_id))

    conn.commit()

    channels_count = get_cached_channels_count()
    goal_reached = channels_count >= TARGET_CHANNELS

    # Начисление бонуса при достижении цели (оставляем без изменений)
    bonus_text = ""
    if goal_reached and not claimed:
        bonus = random.choices(BONUS_VALUES, weights=BONUS_WEIGHTS)[0]
        cur.execute('UPDATE users SET balance = balance + ?, bonus_claimed = 1 WHERE user_id = ?', (bonus, user_id))
        conn.commit()
        balance += bonus
        bonus_text = f"🎁 Поздравляем! Вы получили приветственный бонус: **{bonus} баллов**!\n\n"

    conn.close()

    # Формируем сообщение (без изменений)
    if not goal_reached:
        message = (
            f"Привет, {user.first_name}!\n\n"
            f"{bonus_text}"
            "Это бот взаимного продвижения BePopular.\n\n"
            f"📊 Статус запуска: зарегистрировано {channels_count} из {TARGET_CHANNELS} каналов.\n"
            "🎁 Когда мы достигнем цели, каждый, кто зарегистрировал канал, получит случайный бонус от 20 до 999 баллов!\n\n"
            "Чтобы зарегистрировать свой канал, используй команду /register."
        )
    else:
        message = (
            f"Привет, {user.first_name}!\n\n"
            f"{bonus_text}"
            "🎉 Бот полностью запущен! Теперь вы можете зарабатывать и тратить баллы.\n\n"
            "Доступные команды:\n"
            "/earn – зарабатывать баллы (подписываться на каналы)\n"
            "/buy – купить показы для своего канала\n"
            "/balance – проверить баланс\n"
            "/check – проверить, добавлен ли бот в админы вашего канала\n"
            "/register – зарегистрировать канал"
        )
    warning_text = (
    "\n\n⚠️ **Важно:** Баллы начисляются сразу после подписки, но если вы отпишетесь от канала в ближайшее время, "
    "они будут списаны (баланс может стать отрицательным). За частые отписки доступ к /earn может на 24 часа блокироваться."
    )
    message += warning_text
    message += "\n\nИспользуя бота, вы соглашаетесь с /terms"

    await update.message.reply_text(message, reply_markup=get_main_keyboard(user_id))
async def handle_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обрабатывает нажатия на ReplyKeyboardMarkup."""
    text = update.message.text
    user_id = update.effective_user.id

    if text == "📢 Заработать":
        await earn(update, context)
    elif text == "💰 Баланс":
        await balance(update, context)
    elif text == "📦 Купить показы":
        # Для /buy нужно передать аргумент, но здесь мы просто вызовем команду без аргументов,
        # а она сама запросит количество. Можно также вызвать /buy без аргументов.
        # Упростим: перенаправим на команду buy без аргументов.
        await buy(update, context)  # но функция buy ожидает аргументы, поэтому лучше вызвать команду через context.args? Неудобно.
        # Альтернатива: создать отдельную функцию, которая запрашивает количество.
        # Пока просто перенаправим на команду buy, но она запросит аргумент.
    elif text == "🔍 Проверить админку":
        await check_admin(update, context)
    elif text == "📊 Прогресс":
        await progress(update, context)
    elif text == "ℹ️ Помощь":
        await help_command(update, context)  # создадим ниже
    else:
        await unknown(update, context)
# --- Команда /register ---
async def register(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Пожалуйста, укажите username вашего канала.\n"
            "Например: /register @mychannel\n"
            "Или отправьте ссылку: /register https://t.me/mychannel"
        )
        return

    channel_input = context.args[0]

    # Очистка ссылки
    if 't.me/' in channel_input:
        if '+' in channel_input:
            await update.message.reply_text(
                "Приватные каналы пока не поддерживаются. Укажите публичный @username."
            )
            return
        channel_username = channel_input.split('t.me/')[-1]
    elif channel_input.startswith('@'):
        channel_username = channel_input[1:]
    else:
        channel_username = channel_input

    user_id = update.effective_user.id
    username = update.effective_user.username or "no_username"

    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # --- Автоматическое создание пользователя, если его нет ---
    cur.execute('SELECT user_id FROM users WHERE user_id = ?', (user_id,))
    if not cur.fetchone():
        cur.execute('INSERT INTO users (user_id, username, balance, registered_channel, bonus_claimed) VALUES (?, ?, 0, NULL, 0)', 
                    (user_id, username))
        conn.commit()
        print(f"Пользователь {user_id} создан при регистрации канала")  # можно оставить для админ-лога

    # Получаем referrer_id текущего пользователя
    cur.execute('SELECT referrer_id FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    referrer_id = row[0] if row and row[0] else 0

    # Проверяем, зарегистрирован ли уже этот канал
    cur.execute('SELECT channel_id FROM channels WHERE channel_id = ?', (channel_username,))
    existing = cur.fetchone()
    if existing:
        cur.execute('UPDATE users SET registered_channel = ? WHERE user_id = ?', (channel_username, user_id))
        conn.commit()
        conn.close()
        channels_count = get_cached_channels_count()
        await update.message.reply_text(
            f"Канал @{channel_username} уже зарегистрирован в системе.\n"
            f"📊 Текущий прогресс: {channels_count} из {TARGET_CHANNELS} каналов."
        )
        return

    # Новый канал
    cur.execute('UPDATE users SET registered_channel = ? WHERE user_id = ?', (channel_username, user_id))
    cur.execute('''
        INSERT INTO channels (channel_id, owner_id, title, total_views, shown_count, is_active, bot_added)
        VALUES (?, ?, ?, 0, 0, 1, 0)
    ''', (channel_username, user_id, channel_username))

    # Если есть реферер, начисляем бонус
    if referrer_id:
        cur.execute('UPDATE users SET balance = balance + ?, referrals_count = referrals_count + 1 WHERE user_id = ?', (REFERRAL_BONUS, referrer_id))
        cur.execute('UPDATE users SET referrer_id = 0 WHERE user_id = ?', (user_id,))
        try:
            await context.bot.send_message(
                chat_id=referrer_id,
                text=f"🎉 По вашему приглашению пользователь {user_id} зарегистрировал канал! Вам начислено {REFERRAL_BONUS} баллов."
            )
        except Exception as e:
            print(f"Не удалось уведомить реферера {referrer_id}: {e}")

    conn.commit()
    conn.close()

    # Сбрасываем кэш
    cache['channels_count']['timestamp'] = 0
    cache['active_users_count']['timestamp'] = 0

    channels_count = get_cached_channels_count()
    await update.message.reply_text(
        f"Канал @{channel_username} зарегистрирован!\n\n"
        f"📊 Прогресс запуска: {channels_count} из {TARGET_CHANNELS} каналов.\n\n"
        "⚠️ **Важно:** для проверки подписок бот должен быть администратором вашего канала.\n"
        "Пожалуйста, добавьте бота в администраторы вашего канала (с правом просмотра подписчиков).",
        reply_markup=get_main_keyboard(user_id)
    )
    if channels_count >= TARGET_CHANNELS:
        await notify_users_about_launch(context)
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "🤖 **BePopular Bot**\n\n"
        "Команды:\n"
        "/start - начать\n"
        "/register - зарегистрировать канал\n"
        "/earn - зарабатывать баллы\n"
        "/balance - баланс\n"
        "/buy - купить показы\n"
        "/check - проверить админку\n"
        "/progress - прогресс запуска\n"
        "/admin - панель администратора (только для админов)"
    )
    await update.message.reply_text(text, parse_mode='Markdown')
from telegram import WebAppInfo

async def app_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    web_app_url = f"https://wasteee.pythonanywhere.com?user_id={user_id}"
    keyboard = [[InlineKeyboardButton("🛒 Открыть магазин", web_app=WebAppInfo(url=web_app_url))]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("Нажмите кнопку, чтобы открыть магазин:", reply_markup=reply_markup)

async def show_message(query, context):
    """Отображает текущее сообщение из списка с кнопками навигации."""
    messages = context.user_data['admin_messages']
    index = context.user_data['admin_msg_index']
    msg_id, user_id, username, msg_text, timestamp = messages[index]

    # Форматируем время
    from datetime import datetime
    dt = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")

    text = (
        f"📨 **Сообщение {index+1} из {len(messages)}**\n"
        f"От: {username} (ID: {user_id})\n"
        f"Время: {dt}\n\n"
        f"Текст: {msg_text}"
    )

    keyboard = []
    # Кнопка "Отметить прочитанным" всегда доступна
    keyboard.append([InlineKeyboardButton("✅ Отметить прочитанным", callback_data=f"msg_read_{msg_id}")])
    # Кнопки навигации, если есть
    nav_buttons = []
    if index > 0:
        nav_buttons.append(InlineKeyboardButton("◀ Предыдущее", callback_data="msg_prev"))
    if index < len(messages) - 1:
        nav_buttons.append(InlineKeyboardButton("Следующее ▶", callback_data="msg_next"))
    if nav_buttons:
        keyboard.append(nav_buttons)
    keyboard.append([InlineKeyboardButton("🔙 В админ-панель", callback_data="admin_back")])

    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
# --- Команда /balance ---
async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute('SELECT balance FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    balance = row[0] if row else 0
    conn.close()
    await update.message.reply_text(f"Ваш баланс: {balance} баллов.")
import time
from datetime import date
async def referral_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    bot_username = (await context.bot.get_me()).username
    link = f"https://t.me/{bot_username}?start=ref{user_id}"
    text = (
        f"🔗 Ваша реферальная ссылка:\n{link}\n\n"
        "Приглашайте друзей! Когда они зарегистрируют свой канал, вы получите бонус 50 баллов за каждого."
    )
    await update.message.reply_text(text)
async def check_antispam(user_id):
    """
    Проверяет, может ли пользователь совершить действие.
    Возвращает (ok, message), где ok - булево, message - сообщение об ошибке (если ok=False).
    """
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute('SELECT last_action_time, daily_actions, last_action_date FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return True, ""  # пользователь есть, но мало ли

    last_time, daily_actions, last_date = row
    now = time.time()
    today = date.today().isoformat()  # например, "2025-03-14"

    # Сброс счётчика, если день сменился
    if last_date != today:
        daily_actions = 0
        last_date = today

    # Проверка интервала (например, 5 секунд)
    if now - last_time < 5:
        conn.close()
        return False, "⏳ Слишком часто! Подождите несколько секунд."

    # Проверка дневного лимита (например, 100 действий)
    if daily_actions >= 100:
        conn.close()
        return False, "❌ Вы исчерпали дневной лимит подписок (100). Попробуйте завтра."

    # Обновляем данные в базе (увеличиваем счётчик и время)
    cur.execute('''
        UPDATE users SET last_action_time = ?, daily_actions = ?, last_action_date = ?
        WHERE user_id = ?
    ''', (now, daily_actions + 1, last_date, user_id))
    conn.commit()
    conn.close()

    return True, ""
# --- Команда /earn ---
async def earn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat_id

    conn = sqlite3.connect('users.db')
    cur = conn.cursor()
    cur.execute('SELECT blocked_until FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    if row and row[0] and time.time() < row[0]:
        until = datetime.fromtimestamp(row[0]).strftime("%Y-%m-%d %H:%M")
        await update.message.reply_text(
            f"🚫 Команда /earn временно заблокирована из-за частых отписок.\n"
            f"Блокировка снимется автоматически после {until} (по московскому времени)."
        )
        conn.close()
        return
    conn.close()

    ok, msg = await check_antispam(user_id)
    if not ok:
        await update.message.reply_text(msg)
        return

    await send_next_channel(user_id, chat_id, context)
async def progress(update: Update, context: ContextTypes.DEFAULT_TYPE):
    channels_count = get_cached_channels_count()
    await update.message.reply_text(
       f"📊 Прогресс запуска: зарегистрировано {channels_count} из {TARGET_CHANNELS} каналов."
    )
async def buy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда для покупки показов: /buy <количество>"""
    user_id = update.effective_user.id

    # --- Новый блок: если аргументы не указаны, показываем кнопки выбора количества ---
    if not context.args:
        keyboard = [
            [InlineKeyboardButton("10", callback_data="buy_10"),
             InlineKeyboardButton("50", callback_data="buy_50")],
            [InlineKeyboardButton("100", callback_data="buy_100"),
             InlineKeyboardButton("500", callback_data="buy_500")],
            [InlineKeyboardButton("Другое", callback_data="buy_other")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text("Выберите количество показов:", reply_markup=reply_markup)
        return  # Выходим, ждём выбора через кнопки

    # --- Старая логика (если аргументы есть) ---
    try:
        views_to_buy = int(context.args[0])
        if views_to_buy <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Количество показов должно быть положительным числом.")
        return

    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Проверяем, есть ли у пользователя зарегистрированный канал
    cur.execute('SELECT registered_channel FROM users WHERE user_id = ?', (user_id,))
    user_row = cur.fetchone()
    if not user_row or not user_row[0]:
        await update.message.reply_text("Сначала зарегистрируйте канал через /register.")
        conn.close()
        return

    channel_id = user_row[0]

    # Проверяем, добавлен ли бот в админы канала
    cur.execute('SELECT bot_added FROM channels WHERE channel_id = ?', (channel_id,))
    bot_added = cur.fetchone()
    if not bot_added or bot_added[0] == 0:
        await update.message.reply_text(
            "❌ Для покупки показов бот должен быть администратором вашего канала.\n"
            "Сначала добавьте бота в администраторы, затем используйте /check для подтверждения."
        )
        conn.close()
        return

    # Проверяем баланс
    cur.execute('SELECT balance FROM users WHERE user_id = ?', (user_id,))
    balance = cur.fetchone()[0]
    total_cost = views_to_buy * PRICE_PER_VIEW
    if balance < total_cost:
        await update.message.reply_text(
            f"Недостаточно баллов. У вас {balance} баллов, нужно {total_cost}."
        )
        conn.close()
        return

    # Получаем текущее количество активных пользователей
    total_users = get_cached_active_users_count()

    # Получаем текущее количество купленных показов для канала
    cur.execute('SELECT total_views FROM channels WHERE channel_id = ?', (channel_id,))
    total_views = cur.fetchone()[0]

    # Вычисляем доступный лимит
    available = max(0, total_users - total_views)

    if views_to_buy > available:
        await update.message.reply_text(
            f"⚠️ Вы не можете купить больше {available} показов.\n"
            f"Сейчас в системе {total_users} активных пользователей.\n"
            f"У вашего канала уже куплено {total_views} показов.\n"
            "Пожалуйста, уменьшите количество или подождите, пока база пользователей вырастет."
        )
        conn.close()
        return

    # Списываем баллы и увеличиваем показы канала
    cur.execute('UPDATE users SET balance = balance - ? WHERE user_id = ?', (total_cost, user_id))
    cur.execute('''
        UPDATE channels SET total_views = total_views + ?
        WHERE channel_id = ?
    ''', (views_to_buy, channel_id))

    conn.commit()
    conn.close()

    remaining = total_users - (total_views + views_to_buy)
    await update.message.reply_text(
        f"✅ Успешно! Вы купили {views_to_buy} показов для канала @{channel_id}.\n"
        f"Потрачено: {total_cost} баллов.\n"
        f"Теперь у канала всего {total_views + views_to_buy} купленных показов.\n"
        f"Осталось свободных слотов: {remaining} (из {total_users} пользователей)."
    )
async def show_purchase_confirmation(update_or_query, context, user_id, amount):
    """Показывает подтверждение покупки с деталями."""
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Получаем данные пользователя
    cur.execute('SELECT balance, registered_channel FROM users WHERE user_id = ?', (user_id,))
    user_row = cur.fetchone()
    if not user_row or not user_row[1]:
        text = "Сначала зарегистрируйте канал через /register."
        await send_or_edit(update_or_query, text)
        conn.close()
        return

    balance = user_row[0]
    channel_id = user_row[1]

    # Проверяем, добавлен ли бот в админы
    cur.execute('SELECT bot_added FROM channels WHERE channel_id = ?', (channel_id,))
    bot_added = cur.fetchone()
    if not bot_added or bot_added[0] == 0:
        text = "❌ Для покупки показов бот должен быть администратором вашего канала.\nСначала используйте /check."
        await send_or_edit(update_or_query, text)
        conn.close()
        return

    total_cost = amount * PRICE_PER_VIEW
    if balance < total_cost:
        text = f"Недостаточно баллов. У вас {balance}, нужно {total_cost}."
        await send_or_edit(update_or_query, text)
        conn.close()
        return

    # Проверка лимита по активным пользователям
    total_users = get_cached_active_users_count()
    cur.execute('SELECT total_views FROM channels WHERE channel_id = ?', (channel_id,))
    total_views = cur.fetchone()[0]
    available = max(0, total_users - total_views)
    if amount > available:
        text = f"⚠️ Вы не можете купить больше {available} показов. У вашего канала уже {total_views} показов, в системе {total_users} пользователей."
        await send_or_edit(update_or_query, text)
        conn.close()
        return

    conn.close()

    # Показываем подтверждение
    text = (f"📦 **Покупка показов**\n\n"
            f"Количество: {amount}\n"
            f"Стоимость: {total_cost} баллов\n"
            f"Ваш баланс: {balance}\n"
            f"Доступно слотов: {available}\n\n"
            f"Подтверждаете?")
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Да", callback_data=f"confirm_buy_{amount}"),
         InlineKeyboardButton("❌ Нет", callback_data="cancel_buy")]
    ])
    await send_or_edit(update_or_query, text, reply_markup=keyboard)
async def send_or_edit(update_or_query, text, reply_markup=None):
    if isinstance(update_or_query, Update):
        await update_or_query.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    else:
        await update_or_query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
async def process_purchase(user_id, amount, context, query=None, message=None):
    """
    Выполняет покупку показов для пользователя.
    Если передан query (callback), отвечает через него, иначе через message.
    Возвращает True при успехе, False при ошибке.
    """
    # Определяем, через что отвечать
    reply_func = query.edit_message_text if query else message.reply_text

    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Проверяем, есть ли у пользователя зарегистрированный канал
    cur.execute('SELECT registered_channel FROM users WHERE user_id = ?', (user_id,))
    user_row = cur.fetchone()
    if not user_row or not user_row[0]:
        await reply_func("Сначала зарегистрируйте канал через /register.")
        conn.close()
        return False

    channel_id = user_row[0]

    # Проверяем, добавлен ли бот в админы канала
    cur.execute('SELECT bot_added FROM channels WHERE channel_id = ?', (channel_id,))
    bot_added = cur.fetchone()
    if not bot_added or bot_added[0] == 0:
        await reply_func(
            "❌ Для покупки показов бот должен быть администратором вашего канала.\n"
            "Сначала добавьте бота в администраторы, затем используйте /check для подтверждения."
        )
        conn.close()
        return False

    # Проверяем баланс
    cur.execute('SELECT balance FROM users WHERE user_id = ?', (user_id,))
    balance = cur.fetchone()[0]
    total_cost = amount * PRICE_PER_VIEW
    if balance < total_cost:
        await reply_func(
            f"Недостаточно баллов. У вас {balance} баллов, нужно {total_cost}."
        )
        conn.close()
        return False

    # Получаем текущее количество активных пользователей
    total_users = get_cached_active_users_count()

    # Получаем текущее количество купленных показов для канала
    cur.execute('SELECT total_views FROM channels WHERE channel_id = ?', (channel_id,))
    total_views = cur.fetchone()[0]

    # Вычисляем доступный лимит
    available = max(0, total_users - total_views)

    if amount > available:
        await reply_func(
            f"⚠️ Вы не можете купить больше {available} показов.\n"
            f"Сейчас в системе {total_users} активных пользователей.\n"
            f"У вашего канала уже куплено {total_views} показов.\n"
            "Пожалуйста, уменьшите количество или подождите, пока база пользователей вырастет."
        )
        conn.close()
        return False

    # Списываем баллы и увеличиваем показы канала
    cur.execute('UPDATE users SET balance = balance - ? WHERE user_id = ?', (total_cost, user_id))
    cur.execute('UPDATE channels SET total_views = total_views + ? WHERE channel_id = ?', (amount, channel_id))

    conn.commit()
    conn.close()

    remaining = total_users - (total_views + amount)
    await reply_func(
        f"✅ Успешно! Вы купили {amount} показов для канала @{channel_id}.\n"
        f"Потрачено: {total_cost} баллов.\n"
        f"Теперь у канала всего {total_views + amount} купленных показов.\n"
        f"Осталось свободных слотов: {remaining} (из {total_users} пользователей)."
    )
    return True
async def terms(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает правила использования и политику конфиденциальности."""
    text = (
        "📜 **Правила использования бота BePopular**\n\n"
        "1. Регистрируя канал, вы подтверждаете, что являетесь его владельцем.\n"
        "2. Запрещено использовать бота для продвижения каналов с противозаконным контентом.\n"
        "3. Бот не несёт ответственности за содержание каналов, размещённых пользователями.\n"
        "4. Мы не гарантируем точное количество подписчиков из-за возможных технических сбоев.\n"
        "5. Администрация оставляет за собой право блокировать пользователей без объяснения причин.\n\n"
        "🔒 **Политика конфиденциальности**\n"
        "Мы собираем только необходимые данные: ваш Telegram ID, username и информацию о каналах для функционирования бота. "
        "Данные не передаются третьим лицам. Вы можете запросить удаление своих данных, написав администратору через команду /support.\n\n"
        "📄 Полная версия правил: https://clck.ru/3Sbwxk"
    )
    await update.message.reply_text(text, parse_mode='Markdown')
# --- Обработка кнопок (для earn) ---
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id

    # === Админские callback'и ===
    if data.startswith("admin_"):
        if not is_admin(user_id):
            await query.edit_message_text("⛔ Доступ запрещён.")
            return

        if data == "admin_stats":
            conn = sqlite3.connect('users.db')
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM users")
            total_users = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM channels")
            total_channels = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM channels WHERE total_views > shown_count")
            active_offers = cur.fetchone()[0]
            cur.execute("SELECT SUM(balance) FROM users")
            total_balance = cur.fetchone()[0] or 0
            conn.close()
            text = (
                f"📊 **Статистика бота**\n\n"
                f"👤 Пользователей: {total_users}\n"
                f"📢 Каналов: {total_channels}\n"
                f"🎯 Активных предложений: {active_offers}\n"
                f"💰 Всего баллов: {total_balance}"
            )
            await query.edit_message_text(text, parse_mode='Markdown')
            return

        elif data == "admin_broadcast":
            await query.edit_message_text(
                "📢 Отправьте текст для рассылки.\n"
                "Для отмены введите /cancel"
            )
            context.user_data['awaiting_broadcast'] = True
            return

        elif data == "admin_reset_user":
            await query.edit_message_text(
                "🔄 Введите ID пользователя для сброса (удалится его канал, обнулится баланс).\n"
                "Для отмены введите /cancel"
            )
            context.user_data['awaiting_reset_user'] = True
            return

        elif data == "admin_add_balance":
            await query.edit_message_text(
                "➕ Введите ID пользователя и сумму через пробел.\n"
                "Например: `123456789 50`\nДля отмены введите /cancel"
            )
            context.user_data['awaiting_add_balance'] = True
            return

        elif data == "admin_messages":
            messages = get_unread_messages()
            if not messages:
                await query.edit_message_text("📭 Нет новых сообщений.")
                return
            context.user_data['admin_messages'] = messages
            context.user_data['admin_msg_index'] = 0
            await show_message(query, context)
            return

    # === Обработка сообщений поддержки ===
    if data.startswith("msg_read_"):
        msg_id = int(data.split("_")[2])
        mark_message_read(msg_id)
        messages = context.user_data.get('admin_messages', [])
        context.user_data['admin_messages'] = [m for m in messages if m[0] != msg_id]
        if context.user_data['admin_messages']:
            await show_message(query, context)
        else:
            await query.edit_message_text("📭 Все сообщения прочитаны.")
        return

    if data == "msg_next":
        index = context.user_data.get('admin_msg_index', 0)
        messages = context.user_data.get('admin_messages', [])
        if index < len(messages) - 1:
            context.user_data['admin_msg_index'] = index + 1
            await show_message(query, context)
        return

    if data == "msg_prev":
        index = context.user_data.get('admin_msg_index', 0)
        if index > 0:
            context.user_data['admin_msg_index'] = index - 1
            await show_message(query, context)
        return

    if data == "admin_back":
        keyboard = [
            [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
            [InlineKeyboardButton("📢 Рассылка", callback_data="admin_broadcast")],
            [InlineKeyboardButton("🔄 Сброс пользователя", callback_data="admin_reset_user")],
            [InlineKeyboardButton("➕ Начислить баллы", callback_data="admin_add_balance")],
            [InlineKeyboardButton("📨 Сообщения", callback_data="admin_messages")],
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("🔧 Панель администратора:", reply_markup=reply_markup)
        return

    # === Обработка покупок ===
    if data.startswith('buy_'):
        amount_str = data[4:]
        if amount_str == "other":
            await query.edit_message_text("Введите желаемое количество показов числом:")
            context.user_data['awaiting_buy_amount'] = True
        else:
            amount = int(amount_str)
            context.user_data['buy_amount'] = amount
            keyboard = [
                [InlineKeyboardButton("✅ Да", callback_data="confirm_buy"),
                 InlineKeyboardButton("❌ Нет", callback_data="cancel_buy")]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.edit_message_text(
                f"Вы хотите купить {amount} показов.\n"
                f"Стоимость: {amount * PRICE_PER_VIEW} баллов.\n\n"
                "Подтвердите покупку:",
                reply_markup=reply_markup
            )
        return

    if data == "confirm_buy":
        amount = context.user_data.get('buy_amount')
        if not amount:
            await query.edit_message_text("Ошибка: сумма не найдена. Попробуйте снова /buy.")
            return
        user_id = query.from_user.id
        success = await process_purchase(user_id, amount, context, query=query)
        if success:
            context.user_data.pop('buy_amount', None)
        return

    if data == "cancel_buy":
        await query.edit_message_text("❌ Покупка отменена.")
        context.user_data.pop('buy_amount', None)
        return

    # === Обработка подписок ===
    if data.startswith('sub_'):
        channel_id = data[4:]

        # Проверяем подписку
        bot = context.bot
        is_subscribed = await check_subscription(bot, user_id, channel_id)

        if not is_subscribed:
            await query.edit_message_text(
                "❌ Вы не подписаны на этот канал. Подпишитесь и нажмите «Подписался» ещё раз, "
                "или нажмите «Пропустить»."
            )
            return

        # Проверка антиспама
        ok, msg = await check_antispam(user_id)
        if not ok:
            await query.edit_message_text(msg)
            return

        conn = sqlite3.connect('users.db')
        cur = conn.cursor()

        # Начисляем баллы сразу
        cur.execute('UPDATE users SET balance = balance + 1 WHERE user_id = ?', (user_id,))
        # Увеличиваем счётчик показов канала
        cur.execute('UPDATE channels SET shown_count = shown_count + 1 WHERE channel_id = ?', (channel_id,))
        # Получаем новый баланс
        cur.execute('SELECT balance FROM users WHERE user_id = ?', (user_id,))
        new_balance = cur.fetchone()[0]

        # Создаём отложенное задание на проверку через 5 часов (для списания)
        check_time = time.time() + 5 * 3600
        cur.execute('''
            INSERT INTO pending_rewards (user_id, channel_id, reward_amount, checked_time, status)
            VALUES (?, ?, 1, ?, 'pending')
        ''', (user_id, channel_id, check_time))

        # Увеличиваем счётчик завершённых заданий (для рекламы) – делаем сразу
        cur.execute('UPDATE users SET completed_tasks = completed_tasks + 1 WHERE user_id = ?', (user_id,))
        cur.execute('SELECT completed_tasks FROM users WHERE user_id = ?', (user_id,))
        completed = cur.fetchone()[0]

        conn.commit()
        conn.close()

        # Сообщаем об успехе
        await query.edit_message_text(
            f"✅ Баллы начислены! Ваш баланс: {new_balance}.\n"
            "⚠️ Внимание: если вы отпишетесь от канала в течение 5 часов, баллы будут списаны, "
            "и вы получите нарушение. При накоплении нарушений доступ к /earn может быть временно ограничен.\n\n"
            "Ищу следующий канал..."
        )

        # Рекламная вставка сразу, если нужно
        if completed % 50 == 0:
            ad_text = get_ad_text()
            await context.bot.send_message(chat_id=user_id, text=ad_text)

        # Отправляем следующий канал
        chat_id = query.message.chat_id
        await send_next_channel(user_id, chat_id, context)
        return
    if data.startswith('skip_'):
        channel_id = data[5:]
        conn = sqlite3.connect('users.db')
        cur = conn.cursor()
        cur.execute('UPDATE tasks SET status = "skipped" WHERE user_id = ? AND channel_id = ?',
                    (user_id, channel_id))
        conn.commit()
        conn.close()

        await query.edit_message_text("⏭ Пропущено. Ищу следующий канал...")
        chat_id = query.message.chat_id
        await send_next_channel(user_id, chat_id, context)
        return
async def set_ad(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Админская команда для установки рекламного текста."""
    user_id = update.effective_user.id
    if not is_admin(user_id):
        return

    if not context.args:
        await update.message.reply_text(
            "Укажите текст рекламы.\n"
            "Пример: /set_ad Купите слона! @sale_bot"
        )
        return

    new_ad = ' '.join(context.args)
    set_ad_text(new_ad)
    await update.message.reply_text(f"✅ Рекламный текст обновлён:\n\n{new_ad}")
# --- Заглушка для неизвестных команд ---
async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Извините, я не понимаю эту команду.")
async def handle_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text

    # --- Обработка Reply-кнопок ---
    if text == "📢 Заработать":
        await earn(update, context)
        return
    elif text == "🛒 Магазин":
        await app_command(update, context)
        return
    elif text == "ℹ️ Помощь":
        await help_command(update, context)
        return
    elif text == "🔍 Проверить админку":
        await check_admin(update, context)
        return
# остальные команды (баланс, купить показы, прогресс, рефералка) теперь удалены из клавиатуры

    # --- 1. Обработка ввода количества для покупки (для всех пользователей) ---
    if context.user_data.get('awaiting_buy_amount'):
        try:
            amount = int(text.strip())
            if amount <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Пожалуйста, введите положительное число.")
            return

        # Убираем флаг ожидания
        context.user_data.pop('awaiting_buy_amount', None)
        # Сохраняем сумму и показываем подтверждение
        context.user_data['buy_amount'] = amount
        total_cost = amount * PRICE_PER_VIEW
        keyboard = [
            [InlineKeyboardButton("✅ Да", callback_data="confirm_buy"),
             InlineKeyboardButton("❌ Нет", callback_data="cancel_buy")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text(
            f"Вы хотите купить {amount} показов.\n"
            f"Стоимость: {total_cost} баллов.\n\n"
            "Подтвердите покупку:",
            reply_markup=reply_markup
        )
        return

    # --- 2. Админские функции (только для администраторов) ---
    if is_admin(user_id):
        # Рассылка
        if context.user_data.get('awaiting_broadcast'):
            await update.message.reply_text("⏳ Начинаю рассылку...")
            conn = sqlite3.connect('users.db')
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users")
            users = cur.fetchall()
            conn.close()

            success = 0
            failed = 0
            for (uid,) in users:
                try:
                    await context.bot.send_message(chat_id=uid, text=text, parse_mode='Markdown')
                    success += 1
                    await asyncio.sleep(0.05)
                except Exception as e:
                    failed += 1
            await update.message.reply_text(f"✅ Рассылка завершена.\nУспешно: {success}\nОшибок: {failed}")
            context.user_data.pop('awaiting_broadcast', None)
            return

        # Сброс пользователя
        if context.user_data.get('awaiting_reset_user'):
            try:
                target_id = int(text.strip())
            except ValueError:
                await update.message.reply_text("❌ Некорректный ID. Введите число.")
                return

            conn = sqlite3.connect('users.db')
            cur = conn.cursor()
            cur.execute("SELECT registered_channel FROM users WHERE user_id = ?", (target_id,))
            row = cur.fetchone()
            if row and row[0]:
                cur.execute("DELETE FROM channels WHERE owner_id = ?", (target_id,))
            cur.execute("UPDATE users SET balance = 0, registered_channel = NULL, bonus_claimed = 0 WHERE user_id = ?", (target_id,))
            cur.execute("DELETE FROM tasks WHERE user_id = ?", (target_id,))
            conn.commit()
            conn.close()
            await update.message.reply_text(f"✅ Данные пользователя {target_id} сброшены.")
            context.user_data.pop('awaiting_reset_user', None)
            return

        # Начисление баллов
        if context.user_data.get('awaiting_add_balance'):
            parts = text.strip().split()
            if len(parts) != 2:
                await update.message.reply_text("❌ Введите ID и сумму через пробел (например: 12345 100).")
                return
            try:
                target_id = int(parts[0])
                amount = int(parts[1])
            except ValueError:
                await update.message.reply_text("❌ ID и сумма должны быть числами.")
                return

            conn = sqlite3.connect('users.db')
            cur = conn.cursor()
            cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, target_id))
            conn.commit()
            conn.close()
            await update.message.reply_text(f"✅ Пользователю {target_id} начислено {amount} баллов.")
            context.user_data.pop('awaiting_add_balance', None)
            return

    # --- 3. Если ничего не подошло ---
    await update.message.reply_text("Извините, я не понимаю эту команду. Используйте /help.")
async def check_subscription(bot, user_id, channel_username):
    try:
        member = await bot.get_chat_member(chat_id=f"@{channel_username}", user_id=user_id)
        return member.status in ['member', 'administrator', 'creator']
    except Exception as e:
        # Если ошибка связана с отсутствием прав бота, деактивируем канал
        if "Forbidden" in str(e) or "bot is not a member" in str(e):
            conn = sqlite3.connect('users.db')
            cur = conn.cursor()
            cur.execute('UPDATE channels SET is_active = 0 WHERE channel_id = ?', (channel_username,))
            conn.commit()
            conn.close()
        return False
async def send_next_channel(user_id, chat_id, context):
    """
    Ищет следующий доступный канал для user_id и отправляет его в чат chat_id.
    Возвращает True, если канал отправлен, иначе False.
    """
    conn = sqlite3.connect('users.db')
    cur = conn.cursor()

    # Проверяем, зарегистрирован ли у пользователя свой канал
    cur.execute('SELECT registered_channel FROM users WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    if not row or not row[0]:
        await context.bot.send_message(
            chat_id=chat_id,
            text="Сначала зарегистрируйте свой канал через /register."
        )
        conn.close()
        return False

    # Ищем подходящий канал для подписки, исключая уже просмотренные
    cur.execute('''
        SELECT channel_id FROM channels
        WHERE owner_id != ? 
          AND total_views > shown_count 
          AND is_active = 1
          AND channel_id NOT IN (
              SELECT channel_id FROM tasks 
              WHERE user_id = ? AND status IN ('completed', 'skipped')
          )
        ORDER BY RANDOM() LIMIT 1
    ''', (user_id, user_id))
    
    channel_row = cur.fetchone()
    if not channel_row:
        await context.bot.send_message(
            chat_id=chat_id,
            text="Пока нет новых каналов для подписки. Зайдите позже."
        )
        conn.close()
        return False

    channel_id = channel_row[0]

    # Создаём задание
    cur.execute('''
        INSERT INTO tasks (user_id, channel_id, status)
        VALUES (?, ?, 'pending')
    ''', (user_id, channel_id))
    conn.commit()
    conn.close()

    # Отправляем сообщение с кнопками
    keyboard = [
        [InlineKeyboardButton("✅ Подписался", callback_data=f"sub_{channel_id}")],
        [InlineKeyboardButton("⏭ Пропустить", callback_data=f"skip_{channel_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await context.bot.send_message(
        chat_id=chat_id,
        text=f"Подпишитесь на канал @{channel_id}\nПосле подписки нажмите кнопку «Подписался», чтобы получить баллы.",
        reply_markup=reply_markup
    )
    return True
async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда для отправки сообщения администратору."""
    if not context.args:
        await update.message.reply_text(
            "📝 Опишите вашу проблему или вопрос после команды.\n"
            "Например: `/support У меня не засчитываются подписки`",
            parse_mode='Markdown'
        )
        return

    user_id = update.effective_user.id
    username = update.effective_user.username or "нет юзернейма"
    message = ' '.join(context.args)

    save_support_message(user_id, username, message)

    await update.message.reply_text(
        "✅ Ваше сообщение отправлено администратору. "
        "Ответ придёт в личные сообщения, если администратор свяжется с вами."
    )
# --- Функция для установки меню команд ---
async def set_commands(app):
    commands = [
        BotCommand("start", "Запустить бота и зарегистрироваться"),
        BotCommand("register", "Зарегистрировать свой канал"),
        BotCommand("check", "Проверить, добавлен ли бот в админы вашего канала"),
        BotCommand("earn", "Начать зарабатывать баллы (подписываться на каналы)"),
        BotCommand("app", "Открыть панель управления"),
        BotCommand("help", "Помощь и команды"),
        BotCommand("terms", "Правила использования"),
        BotCommand("support", "Связаться с администратором")
    ]
    await app.bot.set_my_commands(commands)

async def post_init(application: Application) -> None:
    # Эта функция будет вызвана автоматически после инициализации бота
    await set_commands(application)

def main():
    from telegram.request import HTTPXRequest
    import datetime
    from datetime import timedelta

    # Настройки прокси (порт 9150 для Tor Browser)
    proxy_url = "socks5://127.0.0.1:9150"

    # Инициализация БД
    init_db()

    # Создаём приложение с прокси через метод proxy() (без _url)
    application = Application.builder() \
        .token(TOKEN) \
        .proxy(proxy_url) \
        .get_updates_proxy(proxy_url) \
        .post_init(post_init) \
        .build()

    # Планируем задачи (job_queue)
    job_queue = application.job_queue
    if job_queue:
        job_queue.run_repeating(check_pending_rewards, interval=900, first=30, name="pending_rewards")
        job_queue.run_repeating(periodic_admin_check, interval=timedelta(hours=12), first=60, name="admin_check")
        job_queue.run_daily(send_channel_reminders, time=datetime.time(hour=12, minute=0), name="channel_reminders")

    # Добавляем обработчики команд
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("register", register))
    application.add_handler(CommandHandler("check", check_admin))
    application.add_handler(CommandHandler("balance", balance))
    application.add_handler(CommandHandler("earn", earn))
    application.add_handler(CommandHandler("progress", progress))
    application.add_handler(CommandHandler("buy", buy))
    application.add_handler(CommandHandler("admin", admin_panel))
    application.add_handler(CommandHandler("cancel", cancel))
    application.add_handler(CommandHandler("ref", referral_link))
    application.add_handler(CommandHandler("support", support))
    application.add_handler(CommandHandler("terms", terms))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("unknown", unknown))
    application.add_handler(CommandHandler("app", app_command))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_input))

    # Получаем URL для webhook из переменной окружения
    WEBHOOK_URL = os.getenv("RENDER_EXTERNAL_URL")  # Render сам подставляет этот URL
    if not WEBHOOK_URL:
        print("WEBHOOK_URL не задан. Бот запускается в режиме polling для локального тестирования.")
        application.run_polling()
    else:
        # Для webhook нужно указать порт и путь
        port = int(os.environ.get("PORT", 10000))
        application.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path="",
            webhook_url=WEBHOOK_URL
        )

    print("Бот запущен...")

if __name__ == "__main__":
    main()