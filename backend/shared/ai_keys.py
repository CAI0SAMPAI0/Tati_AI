import os
from typing import List


def get_groq_keys() -> List[str]:
    """Coleta e deduplica chaves da API Groq configuradas no ambiente."""
    keys: List[str] = []
    raw_list = os.getenv("GROQ_KEYS", "")
    if raw_list:
        for item in raw_list.split(","):
            cleaned = item.strip()
            if cleaned and cleaned not in keys:
                keys.append(cleaned)

    for env_var in (
        "GROQ_API_KEY",
        "GROQ_API_KEY_1",
        "GROQ_API_KEY_2",
        "GROQ_API_KEY_3",
        "GROQ_API_KEY_4",
    ):
        val = (os.getenv(env_var) or "").strip()
        if val and val not in keys:
            keys.append(val)

    return keys
