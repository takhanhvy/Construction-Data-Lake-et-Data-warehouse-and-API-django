from rest_framework.permissions import BasePermission


class IsStaffOnly(BasePermission):
    """Allows access only to staff/superusers."""

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)
