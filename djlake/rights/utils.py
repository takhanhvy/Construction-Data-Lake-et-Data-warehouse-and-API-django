from __future__ import annotations

from pathlib import Path

from django.conf import settings
from rest_framework import exceptions

from .models import AccessRight

DATA_LAKE_ROOT = Path(settings.DATA_LAKE_ROOT).resolve()


def normalize_relative_path(value: str) -> str:
    normalized = AccessRight.normalize_path(value)
    if ".." in normalized.split("/"):
        raise exceptions.ValidationError("Chemin invalide (.. non autorisé).")
    return normalized


def resolve_resource(value: str) -> Path:
    normalized = normalize_relative_path(value)
    target = (DATA_LAKE_ROOT / normalized).resolve()
    if not str(target).startswith(str(DATA_LAKE_ROOT)):
        raise exceptions.ValidationError("Chemin en dehors du data lake.")
    return target


def list_resource_contents(value: str) -> list[str]:
    target = resolve_resource(value)
    if not target.exists():
        raise exceptions.NotFound("Ressource introuvable dans le data lake.")
    if target.is_file():
        return [target.name]
    return sorted(item.name for item in target.iterdir())
