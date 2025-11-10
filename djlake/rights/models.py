from __future__ import annotations

import uuid
from typing import List

from django.conf import settings
from django.db import models
from django.utils import timezone

User = settings.AUTH_USER_MODEL


class AccessRight(models.Model):
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"
    PERMISSION_CHOICES = [
        (READ, "Lecture"),
        (WRITE, "Écriture"),
        (ADMIN, "Admin"),
    ]
    PERMISSION_WEIGHTS = {READ: 1, WRITE: 2, ADMIN: 3}

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="rights")
    resource_path = models.CharField(max_length=255)
    permission = models.CharField(max_length=10, choices=PERMISSION_CHOICES, default=READ)
    granted_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="granted_rights", null=True, blank=True
    )
    granted_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["user__email", "resource_path"]
        unique_together = ("user", "resource_path", "permission")

    def save(self, *args, **kwargs):
        self.resource_path = self.normalize_path(self.resource_path)
        super().save(*args, **kwargs)

    def __str__(self) -> str:  # pragma: no cover - readability helper
        return f"{self.user} -> {self.resource_path} ({self.permission})"

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at and self.expires_at < timezone.now().date())

    def revoke(self):
        self.is_active = False
        self.revoked_at = timezone.now()
        self.save(update_fields=["is_active", "revoked_at"])

    @classmethod
    def normalize_path(cls, value: str) -> str:
        return value.replace("\\", "/").strip().strip("/")

    @classmethod
    def _candidate_paths(cls, normalized_path: str) -> List[str]:
        parts = [p for p in normalized_path.split("/") if p]
        candidates = []
        for idx in range(len(parts), 0, -1):
            candidates.append("/".join(parts[:idx]))
        return candidates or [""]

    @classmethod
    def user_has_access(cls, user, resource_path: str, required_level: str = READ) -> bool:
        if user is None or not getattr(user, "is_authenticated", False):
            return False
        normalized = cls.normalize_path(resource_path)
        candidates = cls._candidate_paths(normalized)
        min_weight = cls.PERMISSION_WEIGHTS.get(required_level, 1)
        rights = (
            cls.objects.filter(
                user=user,
                resource_path__in=candidates,
                is_active=True,
            )
            .select_related("user")
            .order_by("-permission")
        )
        for right in rights:
            if right.is_expired:
                continue
            if cls.PERMISSION_WEIGHTS.get(right.permission, 0) >= min_weight:
                return True
        return False


class AccessLog(models.Model):
    request_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=255)
    query_params = models.JSONField(default=dict, blank=True)
    body = models.TextField(blank=True)
    status_code = models.PositiveIntegerField(default=0)
    remote_addr = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover
        user = self.user.email if self.user else "anonymous"
        return f"{self.created_at} - {user} {self.method} {self.path}"


class ModelTrainingJob(models.Model):
    job_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    resource_path = models.CharField(max_length=255)
    target_column = models.CharField(max_length=128, default="amount")
    features = models.JSONField(default=list, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=32, default="pending")
    artifact_path = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover
        return f"ModelTrainingJob({self.job_id})"


class ReplayJob(models.Model):
    job_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    resource_path = models.CharField(max_length=255)
    topic = models.CharField(max_length=128, default="transaction_stream")
    transaction_id = models.CharField(max_length=128, blank=True, null=True)
    total_records = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=32, default="queued")
    payload_preview = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:  # pragma: no cover
        return f"ReplayJob({self.job_id})"
