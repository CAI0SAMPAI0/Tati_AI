import re
from typing import Any, Iterable, Optional

CEFR_ORDER: dict[str, int] = {
    "A1": 1,
    "A2": 2,
    "B1": 3,
    "B2": 4,
    "C1": 5,
    "C2": 6,
}


def normalize_slug(value: str) -> str:
    """Normaliza uma string livre para slug lowercase com underscores."""
    return re.sub(
        r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (value or "").lower())
    ).strip("_")


def normalize_cefr_level(level: Optional[str], default: str = "A1") -> str:
    """Normaliza uma string de nível CEFR (A1..C2), tratando variantes como B1+."""
    clean = str(level or "").upper().strip()
    if clean in CEFR_ORDER:
        return clean
    if clean.startswith(("B1+", "B1-", "INTERMEDIATE")):
        return "B1"
    if clean.startswith(("A1", "BEGINNER")):
        return "A1"
    if clean.startswith(("A2", "ELEMENTARY", "PRE-INTERMEDIATE")):
        return "A2"
    if clean.startswith(("B2", "UPPER")):
        return "B2"
    if clean.startswith(("C1", "ADVANCED")):
        return "C1"
    if clean.startswith(("C2", "PROFICIENT")):
        return "C2"
    return default


def get_allowed_cefr_levels(user_level: Optional[str]) -> list[str]:
    """Retorna todos os níveis CEFR até o nível informado (inclusive)."""
    norm = normalize_cefr_level(user_level, default="A1")
    max_rank = CEFR_ORDER.get(norm, 1)
    return [lvl for lvl, rank in CEFR_ORDER.items() if rank <= max_rank]


def get_user_max_cefr_rank(user: Any) -> Optional[int]:
    """
    Retorna o ranking máximo CEFR permitido para o usuário.
    - Admins/professores/programador (`is_staff_user`): `None` (acesso irrestrito a todos os níveis).
    - Alunos autenticados: ranking do próprio `user.level` (padrão A1 = 1).
    - Anônimos: padrão A2 (2) para compatibilidade com listagens públicas sem token.
    """
    from .app_config import is_staff_user

    if user and not isinstance(user, bool):
        if is_staff_user(user):
            return None
        norm = normalize_cefr_level(getattr(user, "level", None), default="A1")
        return CEFR_ORDER.get(norm, 1)
    return CEFR_ORDER["A2"]


def extract_cefr_ranks(
    target_lvl: Optional[str] = None,
    target_levels: Optional[Iterable[str]] = None,
) -> list[int]:
    """Extrai rankings CEFR explícitos de um nível único ou lista de níveis."""
    raw_tokens: list[str] = []
    if target_lvl:
        for part in str(target_lvl).split(","):
            tok = part.strip().upper()
            if tok:
                raw_tokens.append(tok)
    if target_levels:
        for item in target_levels:
            for part in str(item or "").split(","):
                tok = part.strip().upper()
                if tok:
                    raw_tokens.append(tok)

    ranks: list[int] = []
    for tok in raw_tokens:
        if tok in CEFR_ORDER:
            ranks.append(CEFR_ORDER[tok])
        elif tok in ("B1+", "B1-B2"):
            ranks.append(CEFR_ORDER["B1"])
    return ranks


def is_cefr_allowed_for_user(
    user: Any,
    target_lvl: Optional[str] = None,
    target_levels: Optional[Iterable[str]] = None,
) -> bool:
    """
    Verifica se o usuário pode acessar uma atividade dos níveis informados:
    - Admins (`is_staff_user`): sempre True.
    - Itens marcados como `ALL` / `ANY` ou com todos os 6 níveis CEFR: sempre True.
    - Alunos: True se tiver pelo menos um nível <= `user.level`.
    """
    max_rank = get_user_max_cefr_rank(user)
    if max_rank is None:
        return True

    raw_tokens: list[str] = []
    if target_lvl:
        for part in str(target_lvl).split(","):
            tok = part.strip().upper()
            if tok:
                raw_tokens.append(tok)
    if target_levels:
        for item in target_levels:
            for part in str(item or "").split(","):
                tok = part.strip().upper()
                if tok:
                    raw_tokens.append(tok)

    if any(tok in ("ALL", "ANY", "GENERAL", "TODOS") for tok in raw_tokens):
        return True

    ranks = extract_cefr_ranks(target_lvl, target_levels)
    if not ranks or len(set(ranks)) >= len(CEFR_ORDER):
        return True
    return any(rank <= max_rank for rank in ranks)


def matches_level(
    user_lvl: str,
    target_lvl: str,
    target_levels: Optional[Iterable[str]] = None,
) -> bool:
    """Verifica se o nível CEFR do aluno corresponde ao alvo ou lista de níveis."""
    if not user_lvl or not target_lvl:
        return True
    u = str(user_lvl).upper().strip()
    t = str(target_lvl).upper().strip()
    if u in ("ALL", "ANY", "") or t in ("ALL", "ANY", "", u):
        return True
    if target_levels:
        normalized = [str(lvl).upper().strip() for lvl in target_levels]
        if u in normalized or "ALL" in normalized:
            return True
    return False
