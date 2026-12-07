import logging
from typing import List, Optional
from django.contrib.auth import get_user_model
from django.http import HttpRequest

from apps.authentication.security import auth_optional
from ..schemas import RankingUserOut, TrophyOut
from ..services import RankingService, TrophyService
from .routers import activities_router

logger = logging.getLogger(__name__)
User = get_user_model()


@activities_router.get("/ranking", response=List[RankingUserOut], auth=auth_optional)
def get_ranking(
    request: HttpRequest,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    """
    Retorna a tabela de líderes semanal ou mensal com base no XP acumulado.
    """
    user = request.auth or User(username="aluno", role="student")
    return RankingService.get_ranking(user, year=year, month=month)


@activities_router.get("/trophies", response=List[TrophyOut], auth=auth_optional)
@activities_router.get("/achievements", response=List[TrophyOut], auth=auth_optional)
@activities_router.get("/trophies/my", response=List[TrophyOut], auth=auth_optional)
@activities_router.get("/achievements/my", response=List[TrophyOut], auth=auth_optional)
def get_trophies(request: HttpRequest):
    """
    Lista todos os troféus e medalhas pedagógicas conquistadas pelo aluno.
    """
    user = request.auth if isinstance(request.auth, User) else None
    if not user:
        user = User(username="aluno", role="student")
    return TrophyService.get_trophies(user)


@activities_router.get("/weekly-goal", auth=auth_optional)
def get_weekly_goal(request: HttpRequest):
    """
    Retorna o Objetivo da Semana (8 categorias obrigatórias, reset aos domingos e bônus multiplicador).
    """
    from apps.users.services import GoalService
    user = request.auth if isinstance(request.auth, User) else None
    if not user:
        return {
            "week_start": None,
            "total_categories": 8,
            "completed_categories": 0,
            "is_completed": False,
            "multiplier": 1,
            "categories": {
                c: {"name": c.capitalize(), "target": 1, "progress": 0, "is_completed": False}
                for c in ["grammar", "vocabulary", "listening", "reading", "music", "flashcards", "simulations", "games"]
            },
        }
    return GoalService.get_weekly_goal_summary(user)

