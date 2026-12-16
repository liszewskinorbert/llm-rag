from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig


class DepartmentAdminSite(AdminSite):
    def has_permission(self, request):
        return request.user.is_active and request.user.is_superuser


class DepartmentAdminConfig(AdminConfig):
    default_site = "knowledge.department_admin.DepartmentAdminSite"
