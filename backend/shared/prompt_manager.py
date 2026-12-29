import os
import re
import shutil
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List

logger = logging.getLogger(__name__)

# Matches real template placeholders like {count}, {level}, {memory_section},
# while safely ignoring JSON literals like {"word": "..."} or multiline braces.
_VAR_PATTERN = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_SAFE_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9_\-]+$")

PROMPT_METADATA: Dict[str, Dict[str, str]] = {
    "tati_system_prompt": {
        "category": "Chat & Voice",
        "description": "Main personality, anti-AI rules, pedagogical correction style, and memory usage for Teacher Tati in Chat & Voice.",
    },
    "accent_instructions": {
        "category": "Chat & Voice",
        "description": "Regional English accent & vocabulary instructions (US, UK, AU, CA, IE, etc.).",
    },
    "cefr_level_guidelines": {
        "category": "Chat & Voice",
        "description": "CEFR A1–C2 speech complexity, sentence length, and vocabulary guidelines.",
    },
    "chat_simulation": {
        "category": "Chat & Voice",
        "description": "Roleplay simulation initial greeting, turn prompt, and per-level roleplay rules.",
    },
    "chat_summary": {
        "category": "Chat & Voice",
        "description": "End-of-conversation pedagogical summary report prompt.",
    },
    "chat_title": {
        "category": "Chat & Voice",
        "description": "Automatic conversation title generator after the student's first message.",
    },
    "leveling_assessment": {
        "category": "Chat & Voice",
        "description": "CEFR leveling test interview and final placement evaluation prompt.",
    },
    "cefr_activity_generator": {
        "category": "CEFR & Activities",
        "description": "Generates CEFR flashcards, reading, listening, grammar, and simulation materials from references.",
    },
    "image_prompt_generator": {
        "category": "Flashcards & Images",
        "description": "Generates photorealistic visual image prompts for flashcard illustrations.",
    },
    "exam_generator_system": {
        "category": "Exams",
        "description": "Trimestral exam question generator system instructions.",
    },
    "exam_dynamic_themes": {
        "category": "Exams",
        "description": "List of dynamic themes used to diversify trimestral exams.",
    },
    "exam_speaking_eval": {
        "category": "Exams",
        "description": "Evaluates student speaking answers in trimestral exams.",
    },
    "exam_writing_eval": {
        "category": "Exams",
        "description": "Evaluates student writing essays in trimestral exams.",
    },
    "pronunciation_teacher": {
        "category": "Pronunciation",
        "description": "Phonetic coaching feedback prompt for preset pronunciation phrases.",
    },
    "pronunciation_free_speech": {
        "category": "Pronunciation",
        "description": "Coaching prompt for free-speech pronunciation analysis.",
    },
    "pronunciation_write": {
        "category": "Pronunciation",
        "description": "Generates custom practice sentences for pronunciation training.",
    },
    "word_analysis": {
        "category": "Vocabulary",
        "description": "Interactive word lookup dictionary & example generator in chat.",
    },
    "taty_agent_communication": {
        "category": "Taty's Agent",
        "description": "Formato, estrutura e tom das mensagens enviadas pelo Taty's Agent aos alunos por e-mail e notificação no sistema.",
    },
}


class PromptManager:
    """
    Centralized Prompt Manager for Teacher Tatiana AI.
    Loads and versions prompts from Markdown files (.md) in backend/ai/prompts/.
    Supports shared MEDIA_ROOT/ai_prompts/ overrides for multi-replica Docker Swarm sync,
    variable protection validation, hot-reload via mtime, and safe template interpolation.
    """

    _CACHE: Dict[str, str] = {}
    _MTIMES: Dict[str, tuple[str, float]] = {}

    @classmethod
    def _get_prompts_dir(cls) -> str:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        prompts_dir = os.path.join(base_dir, "ai", "prompts")
        if not os.path.exists(prompts_dir):
            alt_dir = os.path.join(base_dir, "..", "backend", "ai", "prompts")
            if os.path.exists(alt_dir):
                return os.path.abspath(alt_dir)
        return prompts_dir

    @classmethod
    def _get_shared_overrides_dir(cls) -> Optional[str]:
        """
        Shared persistent directory under MEDIA_ROOT/ai_prompts/ so edits made via
        the Dashboard Config UI sync immediately across all Swarm replicas & Celery workers
        and survive container rebuilds.
        """
        try:
            from django.conf import settings

            media_root = getattr(settings, "MEDIA_ROOT", None)
            if media_root:
                return os.path.join(str(media_root), "ai_prompts")
        except Exception:
            pass
        return None

    @classmethod
    def _get_defaults_backup_dir(cls) -> Optional[str]:
        shared_dir = cls._get_shared_overrides_dir()
        if shared_dir:
            return os.path.join(shared_dir, ".defaults")
        return os.path.join(cls._get_prompts_dir(), ".defaults")

    @classmethod
    def _normalize_name(cls, prompt_name: str) -> str:
        clean = (prompt_name or "").strip()
        if clean.endswith(".md"):
            clean = clean[:-3]
        if not clean or not _SAFE_NAME_PATTERN.match(clean):
            raise ValueError(f"Invalid prompt name: '{prompt_name}'")
        return clean

    @classmethod
    def _resolve_active_filepath(cls, clean_name: str) -> str:
        filename = f"{clean_name}.md"
        shared_dir = cls._get_shared_overrides_dir()
        if shared_dir:
            override_path = os.path.join(shared_dir, filename)
            if os.path.exists(override_path):
                return override_path
        return os.path.join(cls._get_prompts_dir(), filename)

    @classmethod
    def _get_default_filepath(cls, clean_name: str) -> str:
        filename = f"{clean_name}.md"
        backup_dir = cls._get_defaults_backup_dir()
        if backup_dir:
            snap_path = os.path.join(backup_dir, filename)
            if os.path.exists(snap_path):
                return snap_path
        return os.path.join(cls._get_prompts_dir(), filename)

    @classmethod
    def extract_variables(cls, content: str) -> List[str]:
        """
        Extracts unique template placeholder names (e.g. ['count', 'level'])
        preserving first-seen order. Ignores JSON object keys with quotes.
        """
        if not content:
            return []
        seen: set[str] = set()
        ordered: List[str] = []
        for match in _VAR_PATTERN.finditer(content):
            var_name = match.group(1)
            if var_name not in seen:
                seen.add(var_name)
                ordered.append(var_name)
        return ordered

    @classmethod
    def load_raw_prompt(cls, prompt_name: str, force_reload: bool = False) -> str:
        """
        Carrega o conteúdo cru do arquivo .md correspondente ao prompt.
        Prefere override em MEDIA_ROOT/ai_prompts/ quando existir (para sincronizar réplicas),
        com fallback automático para backend/ai/prompts/<name>.md.
        """
        try:
            clean_name = cls._normalize_name(prompt_name)
        except ValueError:
            logger.warning(f"[PromptManager] Nome de prompt inválido: {prompt_name}")
            return ""

        filepath = cls._resolve_active_filepath(clean_name)

        if not os.path.exists(filepath):
            logger.warning(
                f"[PromptManager] Arquivo de prompt não encontrado: {filepath}"
            )
            return ""

        try:
            mtime = os.path.getmtime(filepath)
            cache_sig = (filepath, mtime)
            if (
                not force_reload
                and clean_name in cls._CACHE
                and cls._MTIMES.get(clean_name) == cache_sig
            ):
                return cls._CACHE[clean_name]

            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read()

            cls._CACHE[clean_name] = content
            cls._MTIMES[clean_name] = cache_sig
            return content
        except Exception as e:
            logger.error(
                f"[PromptManager] Erro ao ler prompt '{clean_name}' de {filepath}: {e}"
            )
            return cls._CACHE.get(clean_name, "")

    @classmethod
    def extract_section(cls, content: str, section_title: str) -> str:
        """
        Extrai o bloco de texto ou código de uma seção específica do Markdown (ex: '## Flashcards Generator').
        Ignora subtítulos '###' dentro da seção, parando apenas no próximo '## ' de nível 2 ou no fim do arquivo.
        """
        pattern = rf"^##\s+{re.escape(section_title)}\s*\r?\n(?:```(?:[a-zA-Z0-9_-]+)?\r?\n)?(.*?)(?:```|\r?\n##(?!#)|\Z)"
        match = re.search(pattern, content, re.DOTALL | re.IGNORECASE | re.MULTILINE)
        if match:
            return match.group(1).strip()
        return ""

    @classmethod
    def get_prompt(
        cls,
        prompt_name: str,
        section: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        """
        Retorna o prompt renderizado com as variáveis fornecidas.
        Interpola de forma segura apenas as chaves fornecidas sem quebrar em chaves JSON.
        """
        content = cls.load_raw_prompt(prompt_name)
        if not content:
            return ""

        text = cls.extract_section(content, section) if section else content

        # Remove bloco inicial de título markdown se for o arquivo inteiro
        if not section:
            text = re.sub(r"^#\s+[^\n]+\n+", "", text)

        # Interpolação segura de variáveis ({chave}) preservando {} literais do JSON
        for key, value in kwargs.items():
            placeholder = f"{{{key}}}"
            text = text.replace(placeholder, str(value) if value is not None else "")

        return text.strip()

    @classmethod
    def get_list(cls, prompt_name: str, section: Optional[str] = None) -> list:
        """
        Carrega uma lista de itens de um arquivo .md (linhas iniciadas com '-' ou '*').
        Útil para carregar listas temáticas como DYNAMIC_THEMES.
        """
        raw = cls.get_prompt(prompt_name, section=section)
        items = []
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith(("-", "*")):
                cleaned = line.lstrip("-* ").strip()
                if cleaned:
                    items.append(cleaned)
        return items

    @classmethod
    def _extract_title(cls, content: str, fallback_name: str) -> str:
        for line in (content or "").splitlines():
            s = line.strip()
            if s.startswith("# "):
                return s[2:].strip()
        return fallback_name.replace("_", " ").title()

    @classmethod
    def _read_file_text(cls, path: str) -> str:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            return ""

    @classmethod
    def list_prompts(cls) -> List[Dict[str, Any]]:
        """
        Retorna todos os prompts .md gerenciáveis com conteúdo atual, variáveis protegidas,
        metadados de categoria e status de personalização.
        """
        prompts_dir = cls._get_prompts_dir()
        if not os.path.isdir(prompts_dir):
            return []

        shared_dir = cls._get_shared_overrides_dir()
        items: List[Dict[str, Any]] = []

        for entry in sorted(os.listdir(prompts_dir)):
            if not entry.endswith(".md"):
                continue
            clean_name = entry[:-3]
            if not _SAFE_NAME_PATTERN.match(clean_name):
                continue

            repo_path = os.path.join(prompts_dir, entry)
            active_path = cls._resolve_active_filepath(clean_name)
            default_path = cls._get_default_filepath(clean_name)

            active_content = cls._read_file_text(active_path)
            default_content = cls._read_file_text(default_path) or active_content

            required_vars = cls.extract_variables(default_content)
            current_vars = cls.extract_variables(active_content)

            override_exists = bool(
                shared_dir and os.path.exists(os.path.join(shared_dir, entry))
            )
            is_customized = override_exists or (
                active_content.strip() != default_content.strip()
            )

            updated_at = None
            try:
                ts = os.path.getmtime(active_path)
                updated_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
            except Exception:
                pass

            meta = PROMPT_METADATA.get(clean_name, {})
            items.append(
                {
                    "name": clean_name,
                    "filename": entry,
                    "title": cls._extract_title(active_content, clean_name),
                    "category": meta.get("category", "General"),
                    "description": meta.get(
                        "description",
                        f"System prompt template ({entry}).",
                    ),
                    "content": active_content,
                    "default_content": default_content,
                    "required_variables": required_vars,
                    "current_variables": current_vars,
                    "is_customized": is_customized,
                    "updated_at": updated_at,
                    "prompts_dir": prompts_dir,
                    "repo_path": repo_path,
                }
            )

        return items

    @classmethod
    def validate_prompt_variables(
        cls, prompt_name: str, new_content: str
    ) -> Dict[str, Any]:
        """
        Valida se todas as variáveis protegidas ({count}, {level}, etc.) presentes no
        prompt padrão continuam presentes no conteúdo editado.
        """
        clean_name = cls._normalize_name(prompt_name)
        repo_path = os.path.join(cls._get_prompts_dir(), f"{clean_name}.md")
        if not os.path.exists(repo_path):
            raise FileNotFoundError(f"Prompt '{clean_name}' not found.")

        default_content = cls._read_file_text(cls._get_default_filepath(clean_name))
        required_vars = cls.extract_variables(default_content)
        new_vars = cls.extract_variables(new_content or "")
        new_vars_set = set(new_vars)
        required_set = set(required_vars)

        missing = [v for v in required_vars if v not in new_vars_set]
        extra = [v for v in new_vars if v not in required_set]

        return {
            "valid": len(missing) == 0,
            "required_variables": required_vars,
            "current_variables": new_vars,
            "missing_variables": missing,
            "extra_variables": extra,
        }

    @classmethod
    def _ensure_default_snapshot(cls, clean_name: str) -> None:
        backup_dir = cls._get_defaults_backup_dir()
        if not backup_dir:
            return
        os.makedirs(backup_dir, exist_ok=True)
        snap_path = os.path.join(backup_dir, f"{clean_name}.md")
        repo_path = os.path.join(cls._get_prompts_dir(), f"{clean_name}.md")
        if not os.path.exists(snap_path) and os.path.exists(repo_path):
            shutil.copy2(repo_path, snap_path)

    @classmethod
    def _atomic_write(cls, path: str, content: str) -> None:
        import uuid

        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
            os.replace(tmp_path, path)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            raise

    @classmethod
    def save_prompt(
        cls, prompt_name: str, new_content: str, updated_by: str = ""
    ) -> Dict[str, Any]:
        """
        Salva alterações de um prompt após validar variáveis protegidas.
        Grava simultaneamente em:
          1) backend/ai/prompts/<name>.md (arquivo local/container)
          2) MEDIA_ROOT/ai_prompts/<name>.md (volume compartilhado entre réplicas Swarm e backups)
        """
        clean_name = cls._normalize_name(prompt_name)
        repo_path = os.path.join(cls._get_prompts_dir(), f"{clean_name}.md")
        if not os.path.exists(repo_path):
            raise FileNotFoundError(f"Prompt '{clean_name}' not found.")

        if not isinstance(new_content, str) or not new_content.strip():
            raise ValueError("Prompt content cannot be empty.")

        validation = cls.validate_prompt_variables(clean_name, new_content)
        if not validation["valid"]:
            missing_fmt = ", ".join(f"{{{v}}}" for v in validation["missing_variables"])
            raise ValueError(
                f"Required template variables are missing and must not be removed or renamed: {missing_fmt}"
            )

        # Preserva cópia original antes da primeira edição
        cls._ensure_default_snapshot(clean_name)

        normalized_content = new_content.replace("\r\n", "\n")

        # 1. Atualiza o arquivo em backend/ai/prompts/<name>.md
        repo_written = False
        try:
            cls._atomic_write(repo_path, normalized_content)
            repo_written = True
        except Exception as e:
            logger.warning(
                f"[PromptManager] Could not write to repo prompts dir ({repo_path}): {e}"
            )

        # 2. Atualiza o espelho compartilhado em MEDIA_ROOT/ai_prompts/<name>.md
        shared_written = False
        shared_dir = cls._get_shared_overrides_dir()
        if shared_dir:
            try:
                cls._atomic_write(
                    os.path.join(shared_dir, f"{clean_name}.md"), normalized_content
                )
                shared_written = True
            except Exception as e:
                logger.warning(
                    f"[PromptManager] Could not write shared prompt override: {e}"
                )

        if not repo_written and not shared_written:
            raise RuntimeError(f"Failed to persist prompt '{clean_name}' to disk.")

        cls.clear_cache()
        logger.info(
            f"[PromptManager] Prompt '{clean_name}.md' updated by '{updated_by or 'staff'}' "
            f"(repo_written={repo_written}, shared_written={shared_written})"
        )

        # Retorna o item atualizado completo
        for item in cls.list_prompts():
            if item["name"] == clean_name:
                return item
        return {
            "name": clean_name,
            "content": normalized_content,
            "is_customized": True,
        }

    @classmethod
    def reset_prompt(cls, prompt_name: str, updated_by: str = "") -> Dict[str, Any]:
        """
        Restaura um prompt para o seu conteúdo original padrão.
        """
        clean_name = cls._normalize_name(prompt_name)
        repo_path = os.path.join(cls._get_prompts_dir(), f"{clean_name}.md")
        if not os.path.exists(repo_path):
            raise FileNotFoundError(f"Prompt '{clean_name}' not found.")

        backup_dir = cls._get_defaults_backup_dir()
        if backup_dir:
            snap_path = os.path.join(backup_dir, f"{clean_name}.md")
            if os.path.exists(snap_path):
                default_text = cls._read_file_text(snap_path)
                if default_text:
                    try:
                        cls._atomic_write(repo_path, default_text)
                    except Exception as e:
                        logger.warning(
                            f"[PromptManager] Failed restoring default to {repo_path}: {e}"
                        )

        shared_dir = cls._get_shared_overrides_dir()
        if shared_dir:
            override_path = os.path.join(shared_dir, f"{clean_name}.md")
            if os.path.exists(override_path):
                try:
                    os.remove(override_path)
                except Exception as e:
                    logger.warning(
                        f"[PromptManager] Failed removing override {override_path}: {e}"
                    )

        cls.clear_cache()
        logger.info(
            f"[PromptManager] Prompt '{clean_name}.md' reset to default by '{updated_by or 'staff'}'"
        )

        for item in cls.list_prompts():
            if item["name"] == clean_name:
                return item
        return {"name": clean_name, "is_customized": False}

    @classmethod
    def clear_cache(cls):
        """Limpa o cache em memória para forçar releitura dos arquivos."""
        cls._CACHE.clear()
        cls._MTIMES.clear()
