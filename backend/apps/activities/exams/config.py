import os
from typing import Dict, Any, List
from apps.authentication.models import User, UserRole
from shared.prompt_manager import PromptManager
from ..models import TrimestralExam

# Lista opcional de usernames liberados além da equipe (role-based) — exclusivamente via ambiente.
_env_allowed = {
    u.strip().lower()
    for u in os.getenv("TRIMESTRAL_ALLOWED_USERNAMES", "").split(",")
    if u.strip()
}

ALLOWED_USERNAMES = set(_env_allowed)


EXAMS_FOR_ALL = os.getenv("TRIMESTRAL_EXAMS_FOR_ALL", "false").strip().lower() in (
    "true",
    "1",
    "yes",
)


CEFR_OFFICIAL_GUIDELINES_URL = (
    "https://rm.coe.int/CoERMPublicCommonSearchServices/DisplayDCTMContent?documentId=090000168045bb52",
    "https://www.coe.int/en/web/common-european-framework-reference-languages/table-3-cefr-3.3-common-reference-levels-qualitative-aspects-of-spoken-language-use",
)


LEVEL_ORDER = ["A1", "A2", "B1", "B2", "C1", "C2"]


CEFR_LEVEL_SPECS: Dict[str, Dict[str, Any]] = {
    "A1": {
        "name": "Breakthrough",
        "writing_min_words": 25,
        "writing_max_words": 45,
        "reading_min_words": 35,
        "reading_max_words": 55,
        "reading_descriptors": "Very short, simple texts (notices, posters, personal messages, simple daily routines) using basic everyday vocabulary and simple SVO sentence structures.",
        "listening_min_words": 18,
        "listening_max_words": 30,
        "listening_duration": "10-15 seconds",
        "listening_descriptors": "Very short, slow, clearly articulated everyday exchanges or basic announcements (e.g. platform number, store hours, simple greetings).",
        "speaking_min_seconds": 15,
        "speaking_max_seconds": 25,
        "speaking_limit_seconds": 30,
        "speaking_descriptors": (
            "Table 3 (A1): Range: Very basic repertoire of words/phrases. "
            "Accuracy: Limited control of a few simple grammatical structures. "
            "Fluency: Very short, isolated, mainly pre-packaged utterances with much pausing. "
            "Coherence: Can link words with very basic connectors like 'and' or 'then'."
        ),
        "grammar_topics": "Present simple ('to be', 'have got', common action verbs), basic personal pronouns, basic prepositions of place and time (in, on, at), singular/plural nouns.",
        "vocabulary_topics": "Basic personal details, family, food, numbers, time, daily objects, basic places.",
    },
    "A2": {
        "name": "Waystage",
        "writing_min_words": 40,
        "writing_max_words": 65,
        "reading_min_words": 55,
        "reading_max_words": 85,
        "reading_descriptors": "Short, simple factual texts on familiar matters (emails, menus, advertisements, simple travel descriptions, personal letters).",
        "listening_min_words": 35,
        "listening_max_words": 55,
        "listening_duration": "18-28 seconds",
        "listening_descriptors": "Clear, standard speech on familiar everyday matters (e.g. airport/train announcements, ordering food, asking for directions, simple social conversations).",
        "speaking_min_seconds": 20,
        "speaking_max_seconds": 35,
        "speaking_limit_seconds": 45,
        "speaking_descriptors": (
            "Table 3 (A2): Range: Basic sentence patterns with memorized phrases and formulaic expressions. "
            "Accuracy: Uses some simple structures correctly, but systematically makes basic mistakes. "
            "Fluency: Can make self understood in very short utterances; false starts and hesitation very evident. "
            "Coherence: Can link groups of words with simple connectors like 'and', 'but', 'because'."
        ),
        "grammar_topics": "Past simple (regular and irregular), past continuous vs past simple, future with 'going to' and 'will', comparatives and superlatives, modals (can/could, must, should).",
        "vocabulary_topics": "Routine daily life, shopping, local geography, employment, hobbies, travel, weather.",
    },
    "B1": {
        "name": "Threshold",
        "writing_min_words": 60,
        "writing_max_words": 95,
        "reading_min_words": 85,
        "reading_max_words": 130,
        "reading_descriptors": "Straightforward factual texts on subjects related to fields of interest or work (short articles, personal narratives, cultural explanations, informational brochures).",
        "listening_min_words": 55,
        "listening_max_words": 90,
        "listening_duration": "28-45 seconds",
        "listening_descriptors": "Main points of clear standard speech on familiar matters regularly encountered in work, school, or leisure (e.g. radio interviews, podcasts, narratives, workplace dialogues).",
        "speaking_min_seconds": 30,
        "speaking_max_seconds": 50,
        "speaking_limit_seconds": 60,
        "speaking_descriptors": (
            "Table 3 (B1): Range: Has enough language to get by, with sufficient vocabulary to express thoughts on everyday topics. "
            "Accuracy: Uses reasonably accurately a repertoire of frequently used routines and patterns associated with predictable situations. "
            "Fluency: Can keep going comprehensibly, even though pausing for grammatical and lexical planning is noticeable. "
            "Coherence: Can link a series of shorter, discrete elements into a connected, linear sequence of points using 'although', 'however', 'so', 'therefore'."
        ),
        "grammar_topics": "Present perfect vs past simple, first and second conditionals, passive voice (simple), defining relative clauses (who, which, that), modals of deduction (might, must, can't), contrast connectors.",
        "vocabulary_topics": "Travel experiences, career and studies, environment, media, emotions, descriptive collocations.",
    },
    "B2": {
        "name": "Vantage",
        "writing_min_words": 90,
        "writing_max_words": 130,
        "reading_min_words": 130,
        "reading_max_words": 180,
        "reading_descriptors": "Articles and reports concerned with contemporary problems in which writers adopt particular stances or viewpoints; complex factual and analytical passages.",
        "listening_min_words": 90,
        "listening_max_words": 135,
        "listening_duration": "45-65 seconds",
        "listening_descriptors": "Standard spoken language on both familiar and unfamiliar topics encountered in personal, academic, or professional life (e.g. debates, panel discussions, documentary excerpts).",
        "speaking_min_seconds": 45,
        "speaking_max_seconds": 70,
        "speaking_limit_seconds": 80,
        "speaking_descriptors": (
            "Table 3 (B2): Range: Sufficient range of language to give clear descriptions, express viewpoints without much conspicuous searching for words. "
            "Accuracy: Good grammatical control; does not make mistakes which cause misunderstanding; can correct most mistakes. "
            "Fluency: Produces stretches of language with a fairly even tempo; few long pauses. "
            "Coherence: Uses a variety of connecting words efficiently to link utterances into clear, coherent discourse ('furthermore', 'on the other hand', 'nevertheless', 'consequently')."
        ),
        "grammar_topics": "Third conditional and mixed conditionals, past perfect continuous, advanced passives and reporting verbs, inversion with negative adverbials ('Not only...', 'Seldom...'), wish/if only, complex phrasal verbs.",
        "vocabulary_topics": "Nuanced collocations, idioms, topical societal debates, technology, professional fields, abstract reasoning.",
    },
    "C1": {
        "name": "Effective Operational Proficiency",
        "writing_min_words": 120,
        "writing_max_words": 170,
        "reading_min_words": 180,
        "reading_max_words": 240,
        "reading_descriptors": "Long, complex texts appreciating subtle distinctions of style and implicit as well as explicit meaning; analytical essays, literary criticism, academic reviews.",
        "listening_min_words": 130,
        "listening_max_words": 180,
        "listening_duration": "60-85 seconds",
        "listening_descriptors": "Rich, authentic natural speech, lectures, symposiums, or unscripted discussions featuring idiomatic expressions, cultural references, and implicit attitudes.",
        "speaking_min_seconds": 60,
        "speaking_max_seconds": 90,
        "speaking_limit_seconds": 100,
        "speaking_descriptors": (
            "Table 3 (C1): Range: Broad range of language allowing clear, well-structured speech on complex subjects. "
            "Accuracy: Consistently maintains high degree of grammatical accuracy; errors are rare and difficult to spot. "
            "Fluency: Can express self fluently and spontaneously, almost effortlessly; only a conceptually difficult subject can hinder smooth flow. "
            "Coherence: Full mastery of cohesive devices and discourse markers, creating well-structured, seamless discourse."
        ),
        "grammar_topics": "Subjunctive constructions, cleft sentences ('What impressed me was...', 'It was by chance that...'), participle clauses, fronting for emphasis, subtle modal nuances.",
        "vocabulary_topics": "Sophisticated academic/literary vocabulary, subtle connotations, register shifts, irony, complex metaphors.",
    },
    "C2": {
        "name": "Mastery",
        "writing_min_words": 150,
        "writing_max_words": 220,
        "reading_min_words": 220,
        "reading_max_words": 280,
        "reading_descriptors": "Dense, highly conceptual texts, critical philosophical debates, subtle satire, or advanced scholarly writing with complex register shifts.",
        "listening_min_words": 160,
        "listening_max_words": 220,
        "listening_duration": "75-100 seconds",
        "listening_descriptors": "Fast, unscripted native discourse, multi-speaker debates with overlapping turns, rapid colloquiums, and complex implicit reasoning.",
        "speaking_min_seconds": 75,
        "speaking_max_seconds": 110,
        "speaking_limit_seconds": 120,
        "speaking_descriptors": (
            "Table 3 (C2): Range: Shows great flexibility reformulating ideas in fully differentiated forms to convey finer shades of meaning. "
            "Accuracy: Consistently correct and appropriate use of language across all registers. "
            "Fluency: Can express self naturally, smoothly and spontaneously with effortless colloquial or academic precision. "
            "Coherence: Creates fully coherent and cohesive discourse making full, appropriate, and flexible use of a variety of organizational patterns."
        ),
        "grammar_topics": "Total grammatical flexibility, nominalisation, elliptical constructions, nuanced idiom, flawless register adaptation.",
        "vocabulary_topics": "Extensive idiomatic command, cultural allusions, stylistic precision, razor-sharp lexical distinctions.",
    },
}


def get_cefr_level_specs(level: str) -> Dict[str, Any]:
    """Retorna os parâmetros e diretrizes do nível CEFR solicitado."""
    lvl = (level or "A1").strip().upper()
    return CEFR_LEVEL_SPECS.get(lvl, CEFR_LEVEL_SPECS["A1"])


def get_dynamic_themes() -> List[str]:
    """Carrega temas dinâmicos a partir de backend/ai/prompts/exam_dynamic_themes.md."""
    themes = PromptManager.get_list("exam_dynamic_themes", section="Themes")
    if themes:
        return themes
    return [
        "Sustainable architectural design and eco-friendly urban micro-apartments",
        "Marine biodiversity conservation in coastal coral reefs and kelp forests",
        "The evolution of train travel from steam locomotives to high-speed rail",
    ]


DYNAMIC_THEMES = get_dynamic_themes()


def is_user_authorized(user_or_username: Any) -> bool:
    """Verifica se o usuário tem acesso permitido aos testes trimestrais."""
    if not user_or_username:
        return False

    if EXAMS_FOR_ALL:
        return True

    # Se já for instância de User (evita consulta extra ao banco de dados)
    if isinstance(user_or_username, User):
        if (
            getattr(user_or_username, "is_staff", False)
            or getattr(user_or_username, "is_superuser", False)
            or getattr(user_or_username, "is_teacher", False)
            or getattr(user_or_username, "is_programmer", False)
        ):
            return True
        role = str(getattr(user_or_username, "role", "")).strip().lower()
        if role in ("programador", "professor", "professora", "teacher", "admin"):
            return True
        uname = str(getattr(user_or_username, "username", "")).strip().lower()
        if uname in ALLOWED_USERNAMES:
            return True
        try:
            if TrimestralExam.objects.filter(username__iexact=uname).exists():
                return True
        except Exception:
            pass
        return False

    uname = str(user_or_username).strip().lower()
    if uname in ALLOWED_USERNAMES:
        return True
    try:
        if TrimestralExam.objects.filter(username__iexact=uname).exists():
            return True
        user = User.objects.filter(username__iexact=uname).only("role").first()
        if user and (
            getattr(user, "is_staff", False)
            or getattr(user, "is_superuser", False)
            or getattr(user, "is_teacher", False)
            or getattr(user, "is_programmer", False)
            or str(getattr(user, "role", "")).strip().lower()
            in (
                UserRole.PROGRAMADOR,
                UserRole.PROFESSOR,
                "admin",
                "professor",
                "professora",
                "teacher",
                "programador",
            )
        ):
            return True
    except Exception:
        pass
    return False
