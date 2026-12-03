"""WebPush fuer neue Chatnachrichten.

Die Nachricht liegt bereits in ``e2ee_messages``. Push ist Beiwerk: ein
Fehler hier darf das Senden nicht scheitern lassen.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from models import E2eeMessage


def push_message(
    db: Session,
    message: E2eeMessage,
    mitglieder: set[int],
    bereits_zugestellt: set[int] | None = None,
) -> None:
    """WebPush an die uebrigen Mitglieder ohne aktiven Echtzeit-Zusteller."""
    if len(mitglieder) > 200:
        return
    try:
        from services import webpush_service

        ueberspringen = bereits_zugestellt or set()
        for uid in mitglieder:
            if uid == message.sender_user_id or uid in ueberspringen:
                continue
            webpush_service.sende_an_konto(
                db,
                uid,
                {
                    "type": "chat_message",
                    "chat_type": message.chat_type,
                    "chat_id": int(message.chat_id),
                    "client_uuid": message.client_uuid,
                    "ereignis": f"msg:{message.client_uuid}",
                    "url": f"/chat?type={message.chat_type}&id={int(message.chat_id)}",
                    "title": "Neue Nachricht",
                    "body": "Du hast eine neue verschluesselte Nachricht.",
                    "tag": f"msm-chat-{message.chat_type}-{message.chat_id}",
                },
            )
    except Exception:
        # Push ist Beiwerk; die Nachricht liegt bereits.
        return
