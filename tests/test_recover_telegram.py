from datetime import date, timezone

import pytest

from categories import seed_categories
from entries import TYPE_EXPENSE, TYPE_INCOME, Entry
from recover_telegram import recover_chat

BOT_ID = 101
USER_ID = 202


def message(message_id, sender, text, **fields):
    return {
        "id": message_id,
        "date": "2026-11-25T10:10:00",
        "from_id": f"user{sender}",
        "type": "message",
        "text": text,
        **fields,
    }


def test_recovery_uses_bot_confirmations_and_guesses_recent_categories():
    chat = {
        "id": BOT_ID,
        "type": "bot_chat",
        "messages": [
            message(1, USER_ID, "Старое без подтверждения 500"),
            message(2, USER_ID, "Проезд 1200.5"),
            message(3, BOT_ID, ["Записал: ", {"type": "bold", "text": "Проезд"}, " — 1 200.50 ₽ — Транспорт"]),
            message(4, USER_ID, "Зарплата -100к"),
            message(5, BOT_ID, "Записал: Зарплата — 100 000 — Стабильный доход"),
            message(6, USER_ID, "проезд 200"),
            message(7, USER_ID, "такси 400"),
            message(8, BOT_ID, "Название новой категории? Отменить — /cancel."),
            message(9, USER_ID, "Клуб 24"),
            message(10, USER_ID, "/list 5"),
            message(11, BOT_ID, "• Транспорт: 1 200 ₽"),
            message(12, USER_ID, "Прочая покупка 100"),
            message(13, USER_ID, "Подработка -1000"),
        ],
    }

    records = recover_chat(chat, BOT_ID, USER_ID, seed_categories(), timezone.utc)

    assert [record.message_id for record in records] == [3, 5, 6, 7, 12, 13]
    assert [record.inferred for record in records] == [False, False, True, True, True, True]
    day = date(2026, 11, 25)
    assert [record.entry for record in records] == [
        Entry(day, "Проезд", 1200.5, "Транспорт", TYPE_EXPENSE),
        Entry(day, "Зарплата", 100000, "Стабильный доход", TYPE_INCOME),
        Entry(day, "проезд", 200, "Транспорт", TYPE_EXPENSE),
        Entry(day, "такси", 400, "Транспорт", TYPE_EXPENSE),
        Entry(day, "Прочая покупка", 100, "Другое", TYPE_EXPENSE),
        Entry(day, "Подработка", 1000, "Нестабильный доход", TYPE_INCOME),
    ]


def test_recovery_rejects_an_export_from_a_different_chat():
    with pytest.raises(ValueError, match="указанным ботом"):
        recover_chat(
            {"id": 42, "type": "bot_chat", "messages": []},
            BOT_ID,
            USER_ID,
            seed_categories(),
            timezone.utc,
        )
