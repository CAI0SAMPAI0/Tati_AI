from .content_admin import ContentAdminDashboardMixin
from .datetime_utils import (
    EXCLUDED_USERS,
    SP_TZ,
    _notify_dashboard_section,
    format_sp_date,
    format_sp_datetime,
    format_sp_time,
    parse_dt_to_sp,
)
from .metrics import MetricsDashboardMixin
from .student_insights import StudentInsightsDashboardMixin
from .student_nudge import StudentNudgeDashboardMixin
from .students import StudentsDashboardMixin


class DashboardService(
    MetricsDashboardMixin,
    StudentsDashboardMixin,
    StudentInsightsDashboardMixin,
    StudentNudgeDashboardMixin,
    ContentAdminDashboardMixin,
):
    """Fachada unificada de serviços do Dashboard (composta por mixins de domínio)."""


__all__ = [
    "DashboardService",
    "EXCLUDED_USERS",
    "SP_TZ",
    "parse_dt_to_sp",
    "format_sp_datetime",
    "format_sp_date",
    "format_sp_time",
    "_notify_dashboard_section",
    "MetricsDashboardMixin",
    "StudentsDashboardMixin",
    "StudentInsightsDashboardMixin",
    "StudentNudgeDashboardMixin",
    "ContentAdminDashboardMixin",
]
