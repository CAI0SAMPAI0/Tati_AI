from rest_framework.permissions import BasePermission

from shared.app_config import is_plans_beta_user, is_programmer_user, is_staff_user


class IsTeacherOrStaff(BasePermission):
    message = "Acesso restrito à equipe pedagógica e administradores."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        return bool(
            user and getattr(user, "is_authenticated", False) and is_staff_user(user)
        )


class IsProgrammer(BasePermission):
    message = "Acesso restrito ao Programador / Administrador."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        return bool(
            user
            and getattr(user, "is_authenticated", False)
            and is_programmer_user(user)
        )


class IsStrictProgrammer(BasePermission):
    message = "Acesso restrito exclusivamente ao Programador."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        role_clean = str(getattr(user, "role", "") or "").lower().strip()
        return role_clean in ("programador", "programmer")


class IsPlansBetaUser(BasePermission):
    message = "Acesso aos planos disponível apenas para contas autorizadas."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        return bool(
            user
            and getattr(user, "is_authenticated", False)
            and is_plans_beta_user(user)
        )
