from django.contrib import admin

from .models import AccessLog, AccessRight, ModelTrainingJob, ReplayJob


@admin.register(AccessRight)
class AccessRightAdmin(admin.ModelAdmin):
    list_display = ("user", "resource_path", "permission", "is_active", "expires_at", "granted_by")
    list_filter = ("permission", "is_active")
    search_fields = ("user__email", "resource_path")
    ordering = ("user__email",)


@admin.register(AccessLog)
class AccessLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "method", "path", "status_code")
    search_fields = ("user__email", "path", "method")
    list_filter = ("status_code", "method")


@admin.register(ModelTrainingJob)
class ModelTrainingJobAdmin(admin.ModelAdmin):
    list_display = ("job_id", "resource_path", "status", "created_at")
    search_fields = ("job_id", "resource_path")
    list_filter = ("status",)


@admin.register(ReplayJob)
class ReplayJobAdmin(admin.ModelAdmin):
    list_display = ("job_id", "resource_path", "topic", "status", "created_at")
    search_fields = ("job_id", "transaction_id", "resource_path")
    list_filter = ("status", "topic")
