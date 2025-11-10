from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .data_access import (
    MAX_PAGE_SIZE,
    compute_spent_last_minutes,
    compute_total_per_user,
    compute_top_products,
    extract_transaction,
    full_text_search,
    get_specific_version,
    list_all_resources,
    load_dataframe,
    query_dataset,
)
from .models import AccessLog, AccessRight, ModelTrainingJob, ReplayJob
from .permissions import IsStaffOnly
from .serializers import (
    AccessCheckSerializer,
    AccessRightSerializer,
    GrantAccessSerializer,
    RevokeAccessSerializer,
)
from .utils import list_resource_contents

User = get_user_model()
logger = logging.getLogger(__name__)


def _ensure_access(user, resource_path: str, level: str = AccessRight.READ):
    if not AccessRight.user_has_access(user, resource_path, level):
        raise PermissionDenied(f"Accès interdit sur {resource_path}")


def _collect_filters(params) -> dict:
    keys = [
        "payment_method",
        "country",
        "product_category",
        "status",
        "amount_eq",
        "amount_gt",
        "amount_lt",
        "customer_rating_eq",
        "customer_rating_gt",
        "customer_rating_lt",
    ]
    return {key: params.get(key) for key in keys if params.get(key) not in {None, ""}}


class AccessRightListView(generics.ListAPIView):
    serializer_class = AccessRightSerializer

    def get_queryset(self):
        user = self.request.user
        queryset = AccessRight.objects.all()
        include_inactive = self.request.query_params.get("include_inactive", "false").lower() == "true"
        if not include_inactive:
            queryset = queryset.filter(is_active=True)
        if user.is_staff:
            return queryset
        return queryset.filter(user=user)


class GrantAccessView(APIView):
    permission_classes = [IsStaffOnly]

    def post(self, request):
        serializer = GrantAccessSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        right = serializer.save(granted_by=request.user)
        return Response(AccessRightSerializer(right).data, status=status.HTTP_201_CREATED)


class RevokeAccessView(APIView):
    permission_classes = [IsStaffOnly]

    def post(self, request):
        serializer = RevokeAccessSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        right = serializer.save()
        return Response(
            {"detail": f"Droit {right.permission} retiré pour {right.user.email}."},
            status=status.HTTP_200_OK,
        )


class AccessCheckView(APIView):
    def post(self, request):
        serializer = AccessCheckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resource = serializer.validated_data["resource_path"]
        level = serializer.validated_data["required_level"]
        allowed = AccessRight.user_has_access(request.user, resource, level)
        if not allowed:
            return Response(
                {"detail": f"Accès refusé sur {resource}."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response({"detail": "Accès autorisé."}, status=status.HTTP_200_OK)


class AccessibleResourcesView(APIView):
    def get(self, request):
        rights = AccessRight.objects.filter(user=request.user, is_active=True)
        data = []
        for right in rights:
            if right.is_expired:
                continue
            data.append(
                {
                    "resource_path": right.resource_path,
                    "permission": right.permission,
                    "expires_at": right.expires_at,
                }
            )
        return Response({"resources": data})


class BrowseResourceView(APIView):
    def get(self, request, resource_path: str):
        try:
            _ensure_access(request.user, resource_path, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        contents = list_resource_contents(resource_path)
        return Response({"resource": resource_path, "contents": contents})


class DataRecordsView(APIView):
    def get(self, request, resource_path: str):
        try:
            _ensure_access(request.user, resource_path, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            page = int(request.query_params.get("page", 1))
        except ValueError:
            page = 1
        try:
            page_size = int(request.query_params.get("page_size", MAX_PAGE_SIZE))
        except ValueError:
            page_size = MAX_PAGE_SIZE
        fields_str = request.query_params.get("fields")
        fields = [field.strip() for field in fields_str.split(",")] if fields_str else None
        filters = _collect_filters(request.query_params)
        try:
            result = query_dataset(
                resource_path,
                page=page,
                page_size=page_size,
                fields=fields,
                filters=filters,
            )
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "resource": resource_path,
                "total": result.total,
                "page": result.page,
                "page_size": result.page_size,
                "records": result.records,
            }
        )


class DataVersionView(APIView):
    def get(self, request, resource_path: str):
        version = request.query_params.get("version")
        if not version:
            return Response({"detail": "Paramètre 'version' requis."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            _ensure_access(request.user, resource_path, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            version_path = get_specific_version(resource_path, version)
            relative = version_path.relative_to(Path(settings.DATA_LAKE_ROOT)).as_posix()
            result = query_dataset(relative)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except FileNotFoundError:
            return Response({"detail": "Version introuvable."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "resource": relative,
                "version": version,
                "total": result.total,
                "records": result.records,
            }
        )


class MetricsSpentView(APIView):
    def get(self, request, resource_path: str):
        try:
            _ensure_access(request.user, resource_path, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            df = load_dataframe(resource_path)
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        metrics = compute_spent_last_minutes(df, minutes=5)
        return Response({"resource": resource_path, **metrics})


class MetricsTotalsView(APIView):
    def get(self, request, resource_path: str):
        try:
            _ensure_access(request.user, resource_path, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            df = load_dataframe(resource_path)
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        metrics = compute_total_per_user(df)
        return Response({"resource": resource_path, "results": metrics})


class MetricsTopProductsView(APIView):
    def get(self, request, resource_path: str):
        try:
            _ensure_access(request.user, resource_path, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        limit = max(1, min(int(request.query_params.get("limit", 5)), 100))
        try:
            df = load_dataframe(resource_path)
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        metrics = compute_top_products(df, limit=limit)
        return Response({"resource": resource_path, "limit": limit, "results": metrics})


class ResourceAccessAuditView(APIView):
    permission_classes = [IsStaffOnly]

    def get(self, request):
        resource = request.query_params.get("resource")
        if not resource:
            return Response({"detail": "Paramètre 'resource' requis."}, status=status.HTTP_400_BAD_REQUEST)
        logs = (
            AccessLog.objects.filter(path__icontains=resource)
            .select_related("user")
            .order_by("-created_at")[:100]
        )
        data = [
            {
                "user": log.user.email if log.user else "anonymous",
                "method": log.method,
                "path": log.path,
                "status": log.status_code,
                "created_at": log.created_at,
            }
            for log in logs
        ]
        return Response({"resource": resource, "hits": data})


class ResourceInventoryView(APIView):
    permission_classes = [IsStaffOnly]

    def get(self, request):
        resources = list_all_resources()
        return Response({"resources": resources})


class FullTextSearchView(APIView):
    def get(self, request):
        needle = request.query_params.get("text")
        if not needle:
            return Response({"detail": "Paramètre 'text' requis."}, status=status.HTTP_400_BAD_REQUEST)
        from_date = request.query_params.get("from_date")
        rights = AccessRight.objects.filter(user=request.user, is_active=True)
        resources = [right.resource_path for right in rights if not right.is_expired]
        if not resources:
            return Response({"detail": "Aucune ressource accessible."}, status=status.HTTP_403_FORBIDDEN)
        result = full_text_search(resources, needle, from_date)
        return Response(result)


class TrainModelView(APIView):
    def post(self, request):
        resource = request.data.get("resource_path")
        if not resource:
            return Response({"detail": "resource_path requis."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            _ensure_access(request.user, resource, AccessRight.READ)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        target = request.data.get("target_column", "amount")
        features = request.data.get("features", [])
        try:
            df = load_dataframe(resource)
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        if df.empty:
            return Response({"detail": "Dataset vide pour l'entraînement."}, status=status.HTTP_400_BAD_REQUEST)
        features = features if isinstance(features, list) else [item.strip() for item in str(features).split(",") if item.strip()]
        numeric_cols = df.select_dtypes(include="number").columns.tolist()
        fallback_cols = numeric_cols or df.columns.tolist()
        if not fallback_cols:
            return Response({"detail": "Impossible de déterminer une colonne cible."}, status=status.HTTP_400_BAD_REQUEST)
        amount_col = target if target in df.columns else fallback_cols[0]
        df[amount_col] = pd.to_numeric(df[amount_col], errors="coerce")
        metrics = {
            "mean": float(df[amount_col].mean()),
            "std": float(df[amount_col].std(ddof=0)),
            "records": int(len(df.index)),
        }
        artifacts_dir = Path(settings.SECURITY_DIR) / "models"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        job = ModelTrainingJob.objects.create(
            resource_path=resource,
            target_column=amount_col,
            features=features,
            status="running",
        )
        artifact_path = artifacts_dir / f"{job.job_id}.json"
        with artifact_path.open("w", encoding="utf-8") as fh:
            json.dump({"metrics": metrics, "generated_at": timezone.now().isoformat()}, fh, indent=2)
        job.status = "completed"
        job.metrics = metrics
        job.artifact_path = artifact_path.as_posix()
        job.save(update_fields=["status", "metrics", "artifact_path", "updated_at"])
        return Response(
            {
                "job_id": job.job_id,
                "status": job.status,
                "metrics": metrics,
                "artifact_path": job.artifact_path,
            },
            status=status.HTTP_201_CREATED,
        )


def _dispatch_to_pipeline(record: dict, topic: str) -> tuple[bool, str]:
    try:
        from kafka import KafkaProducer
    except Exception:
        fallback_file = Path(settings.SECURITY_DIR) / "replay_queue.jsonl"
        fallback_file.parent.mkdir(parents=True, exist_ok=True)
        with fallback_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"topic": topic, "record": record}) + "\n")
        return False, f"file:{fallback_file}"

    try:
        producer = KafkaProducer(bootstrap_servers=["localhost:9092"], value_serializer=lambda v: json.dumps(v).encode("utf-8"))
        producer.send(topic, record)
        producer.flush()
        producer.close()
        return True, "kafka"
    except Exception as exc:  # pragma: no cover - depends on Kafka availability
        logger.warning("Kafka indisponible (%s), fallback fichier", exc)
        fallback_file = Path(settings.SECURITY_DIR) / "replay_queue.jsonl"
        fallback_file.parent.mkdir(parents=True, exist_ok=True)
        with fallback_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"topic": topic, "record": record}) + "\n")
        return False, f"file:{fallback_file}"


class ReplayTransactionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        resource = request.data.get("resource_path")
        transaction_id = request.data.get("transaction_id")
        topic = request.data.get("topic", "transaction_stream")
        if not resource or not transaction_id:
            return Response({"detail": "resource_path et transaction_id requis."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            _ensure_access(request.user, resource, AccessRight.WRITE)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            df = load_dataframe(resource)
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        record = extract_transaction(df, transaction_id)
        if not record:
            return Response({"detail": "Transaction introuvable."}, status=status.HTTP_404_NOT_FOUND)
        record["timestamp"] = timezone.now().isoformat()
        success, transport = _dispatch_to_pipeline(record, topic)
        job = ReplayJob.objects.create(
            resource_path=resource,
            transaction_id=transaction_id,
            topic=topic,
            total_records=1,
            status="sent" if success else "queued",
            payload_preview=record,
        )
        return Response(
            {
                "job_id": job.job_id,
                "status": job.status,
                "transport": transport,
                "check_endpoint": f"/api/data/{resource}/records/?transaction_id={transaction_id}",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class ReplayAllView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        resource = request.data.get("resource_path")
        topic = request.data.get("topic", "transaction_stream")
        if not resource:
            return Response({"detail": "resource_path requis."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            _ensure_access(request.user, resource, AccessRight.WRITE)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            df = load_dataframe(resource)
        except FileNotFoundError:
            return Response({"detail": "Dataset introuvable."}, status=status.HTTP_404_NOT_FOUND)
        if df.empty:
            return Response({"detail": "Dataset vide."}, status=status.HTTP_400_BAD_REQUEST)
        safe_df = df.where(pd.notnull(df), None)
        records = safe_df.to_dict(orient="records")
        sent = 0
        for row in records:
            row["timestamp"] = timezone.now().isoformat()
            success, _ = _dispatch_to_pipeline(row, topic)
            if success:
                sent += 1
        job = ReplayJob.objects.create(
            resource_path=resource,
            topic=topic,
            total_records=len(records),
            status="sent" if sent == len(records) else "partial",
        )
        return Response(
            {
                "job_id": job.job_id,
                "status": job.status,
                "sent": sent,
                "total": len(records),
                "note": "Utiliser /api/data/<resource>/records/ pour valider le retraitement.",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class HealthcheckView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response({"status": "ok"})
