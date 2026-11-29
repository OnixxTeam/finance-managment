"""Восстановление операций из JSON-экспорта отдельного чата Telegram Desktop."""

import argparse
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

import catalog
from catalog import SYSTEM_CATEGORY, Category
from categories import INCOME_CATEGORIES, seed_categories
from categorizer import get_categorizer
from config import DATABASE_PATH, TELEGRAM_BOT_TOKEN, TELEGRAM_USER_ID
from entries import TYPE_EXPENSE, TYPE_INCOME, Entry, parse_entry
from report import format_amount
from storage import SQLiteStorage

CONFIRMATION = re.compile(
    r"Записал:\s*(.+) — (\d[\d \u00a0\u202f]*(?:[.,]\d+)?)(?:\s*₽)? — (.+)",
    re.DOTALL,
)
CATEGORY_INPUT_PROMPTS = ("Название новой категории?", "Новое название для «")
SALARY = re.compile(r"зарплат|оклад|аванс|зп\b", re.IGNORECASE)


@dataclass(frozen=True)
class RecoveredEntry:
    message_id: int
    entry: Entry
    inferred: bool = False


def _message_text(message: dict) -> str:
    text = message.get("text", "")
    if isinstance(text, list):
        text = "".join(part if isinstance(part, str) else part.get("text", "") for part in text)
    return text.strip()


def _day(message: dict, timezone: tzinfo, *, confirmed: bool = False) -> date:
    stamp = (message.get("edited_unixtime") if confirmed else None) or message.get("date_unixtime")
    if stamp:
        return datetime.fromtimestamp(int(stamp), timezone).date()
    return datetime.fromisoformat(message["date"]).date()


def _description_key(description: str) -> str:
    return catalog.normalize_name(description).casefold()


def recover_chat(
    chat: dict, bot_id: int, user_id: int, categories: list[Category], timezone: tzinfo
) -> list[RecoveredEntry]:
    if str(chat.get("id")) != str(bot_id) or chat.get("type") not in {"bot_chat", "personal_chat"}:
        raise ValueError("Нужен JSON-экспорт отдельного чата с указанным ботом.")

    messages = sorted(chat["messages"], key=lambda message: message["id"])
    owner = f"user{user_id}"
    bot = f"user{bot_id}"
    pending: dict[int, tuple[dict, str, float]] = {}
    recovered: list[RecoveredEntry] = []
    known_categories: dict[tuple[str, str], str] = {}
    last_confirmation_id = 0
    awaiting_category_name = False

    for message in messages:
        if message.get("type") != "message":
            continue
        message_id = message["id"]
        sender = message.get("from_id")
        text = _message_text(message)
        if sender == owner:
            if not text or text.startswith("/"):
                awaiting_category_name = False
                continue
            if awaiting_category_name:
                awaiting_category_name = False
                continue
            parsed = parse_entry(text)
            if parsed:
                pending[message_id] = (message, *parsed)
            continue
        if sender != bot:
            continue
        awaiting_category_name = text.startswith(CATEGORY_INPUT_PROMPTS)
        if text.startswith("Не понял.") and pending:
            pending.pop(message.get("reply_to_message_id") or next(reversed(pending)), None)
        match = CONFIRMATION.fullmatch(text)
        if match is None:
            continue

        description, formatted_amount, category = (part.strip() for part in match.groups())
        amount = float("".join(formatted_amount.split()).replace(",", "."))
        if not category or not description or not math.isfinite(amount):
            continue
        original_id = message.get("reply_to_message_id")
        if original_id not in pending:
            original_id = next(
                (
                    candidate_id
                    for candidate_id in reversed(pending)
                    if _description_key(pending[candidate_id][1]) == _description_key(description)
                    and format_amount(abs(pending[candidate_id][2])) == format_amount(amount)
                ),
                None,
            )

        original = pending.pop(original_id, None)
        is_income = category in INCOME_CATEGORIES or (original is not None and original[2] < 0)
        entry_type = TYPE_INCOME if is_income else TYPE_EXPENSE
        known_categories[entry_type, _description_key(description)] = category
        entry = Entry(_day(message, timezone, confirmed=True), description, amount, category, entry_type)
        recovered.append(RecoveredEntry(message_id, entry))
        last_confirmation_id = message_id

    categorizer = get_categorizer(lambda: catalog.keywords_map(categories))
    for message_id, (message, description, amount) in pending.items():
        if message_id <= last_confirmation_id:
            continue
        entry_type = TYPE_INCOME if amount < 0 else TYPE_EXPENSE
        category = known_categories.get((entry_type, _description_key(description)))
        if category is None:
            if entry_type == TYPE_EXPENSE:
                category = categorizer.classify(description) or SYSTEM_CATEGORY
            else:
                category = INCOME_CATEGORIES[0 if SALARY.search(description) else 1]
        entry = Entry(_day(message, timezone), description, abs(amount), category, entry_type)
        recovered.append(RecoveredEntry(message_id, entry, inferred=True))

    return recovered


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path, help="result.json из экспорта Telegram Desktop")
    parser.add_argument("--database", type=Path, default=Path(DATABASE_PATH))
    parser.add_argument("--bot-id", type=int, help="ID бота, если в .env настроен другой бот")
    parser.add_argument("--timezone", default=os.environ.get("TZ") or "Europe/Moscow")
    parser.add_argument("--apply", action="store_true", help="записать восстановленные операции в БД")
    args = parser.parse_args()

    bot_id = args.bot_id or int(TELEGRAM_BOT_TOKEN.split(":", 1)[0])
    chat = json.loads(args.history.read_text(encoding="utf-8-sig"))
    storage = SQLiteStorage(args.database) if args.database.is_file() else None
    categories = storage.fetch_categories() if storage is not None else seed_categories()
    recovered = recover_chat(chat, bot_id, TELEGRAM_USER_ID, categories, ZoneInfo(args.timezone))
    inferred = [record for record in recovered if record.inferred]
    print(f"Распознано операций: {len(recovered)}. Категорий по описанию: {len(inferred)}.")
    for record in inferred:
        entry = record.entry
        print(
            f"{entry.day:%d.%m.%Y} · {entry.entry_type} · {entry.description} · "
            f"{format_amount(entry.amount)} · {entry.category}"
        )
    if args.apply:
        storage = storage or SQLiteStorage(args.database)
        restored = storage.restore_entries(
            (f"telegram:{bot_id}:{record.message_id}", record.entry) for record in recovered
        )
        print(f"Восстановлено: {restored}. Пропущено повторов: {len(recovered) - restored}.")


if __name__ == "__main__":
    main()
