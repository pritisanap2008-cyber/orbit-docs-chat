import uuid

from app import storage


def new_conversation_id():
    return uuid.uuid4().hex


def get_history(user_id, conversation_id, limit=6):
    return storage.get_messages(user_id, conversation_id, limit)


def save_exchange(user_id, conversation_id, question, answer):
    try:
        storage.add_messages(
            user_id, conversation_id, [("user", question), ("assistant", answer)]
        )
    except Exception as err:
        print("[chat] could not save the conversation:", err, flush=True)
