from __future__ import annotations

from django.contrib.auth import get_user_model
from rest_framework import serializers

from .models import AccessRight

User = get_user_model()


def sanitize_resource_path(value: str) -> str:
    normalized = AccessRight.normalize_path(value)
    if ".." in normalized.split("/"):
        raise serializers.ValidationError("Le chemin est invalide.")
    if not normalized:
        raise serializers.ValidationError("Le chemin ne peut pas être vide.")
    return normalized


class AccessRightSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source="user.email", read_only=True)
    granted_by_email = serializers.EmailField(source="granted_by.email", read_only=True)

    class Meta:
        model = AccessRight
        fields = [
            "id",
            "user_email",
            "resource_path",
            "permission",
            "granted_by_email",
            "granted_at",
            "expires_at",
            "is_active",
            "revoked_at",
        ]


class GrantAccessSerializer(serializers.Serializer):
    email = serializers.EmailField()
    resource_path = serializers.CharField(max_length=255)
    permission = serializers.ChoiceField(choices=AccessRight.PERMISSION_CHOICES, default=AccessRight.READ)
    expires_at = serializers.DateField(required=False, allow_null=True)

    def validate_resource_path(self, value: str) -> str:
        return sanitize_resource_path(value)

    def save(self, granted_by: User) -> AccessRight:
        email = self.validated_data["email"].lower()
        resource_path = self.validated_data["resource_path"]
        permission = self.validated_data["permission"]
        expires_at = self.validated_data.get("expires_at")

        try:
            target_user = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            raise serializers.ValidationError({"email": "Utilisateur introuvable. Créez-le avant d'accorder des droits."})

        right, _created = AccessRight.objects.update_or_create(
            user=target_user,
            resource_path=resource_path,
            permission=permission,
            defaults={
                "granted_by": granted_by,
                "expires_at": expires_at,
                "is_active": True,
                "revoked_at": None,
            },
        )
        return right


class RevokeAccessSerializer(serializers.Serializer):
    email = serializers.EmailField()
    resource_path = serializers.CharField(max_length=255)
    permission = serializers.ChoiceField(choices=AccessRight.PERMISSION_CHOICES, default=AccessRight.READ)

    def validate_resource_path(self, value):
        return sanitize_resource_path(value)

    def save(self):
        email = self.validated_data["email"].lower()
        resource_path = self.validated_data["resource_path"]
        permission = self.validated_data["permission"]
        try:
            target_user = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            raise serializers.ValidationError({"email": "Utilisateur introuvable."})
        try:
            right = AccessRight.objects.get(
                user=target_user,
                resource_path=resource_path,
                permission=permission,
            )
        except AccessRight.DoesNotExist:
            raise serializers.ValidationError("Aucun droit correspondant à révoquer.")
        right.revoke()
        return right


class AccessCheckSerializer(serializers.Serializer):
    resource_path = serializers.CharField(max_length=255)
    required_level = serializers.ChoiceField(
        choices=AccessRight.PERMISSION_CHOICES, default=AccessRight.READ
    )

    def validate_resource_path(self, value):
        return sanitize_resource_path(value)
