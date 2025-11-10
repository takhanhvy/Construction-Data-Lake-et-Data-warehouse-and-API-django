import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.conf import settings
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AccessRight

User = get_user_model()


class AccessRightModelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="admin", email="admin@example.com", password="pwd")
        self.admin.is_staff = True
        self.admin.save()
        self.alice = User.objects.create_user(username="alice", email="alice@example.com", password="pwd")

    def test_user_has_access_on_subpath(self):
        AccessRight.objects.create(
            user=self.alice,
            resource_path="streams/transaction_stream",
            permission=AccessRight.READ,
            granted_by=self.admin,
        )
        allowed = AccessRight.user_has_access(self.alice, "streams/transaction_stream/year=2025", AccessRight.READ)
        self.assertTrue(allowed)

    def test_revoke_marks_inactive(self):
        right = AccessRight.objects.create(
            user=self.alice,
            resource_path="tables/user_summary",
            permission=AccessRight.WRITE,
            granted_by=self.admin,
        )
        right.revoke()
        self.assertFalse(right.is_active)


class DataEndpointsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="owner", email="owner@example.com", password="pwd", is_staff=True)
        self.user = User.objects.create_user(username="bob", email="bob@example.com", password="pwd")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        AccessRight.objects.create(
            user=self.user,
            resource_path="streams/test_stream",
            permission=AccessRight.READ,
            granted_by=self.admin,
        )
        base = Path(settings.DATA_LAKE_ROOT) / "streams" / "test_stream" / "year=2025" / "month=01" / "day=01"
        base.mkdir(parents=True, exist_ok=True)
        data = [
            {
                "transaction_id": f"tx_{i}",
                "user_id": i,
                "amount": 10 + i,
                "payment_method": "card",
                "country": "FR",
                "timestamp": timezone.now().isoformat(),
            }
            for i in range(15)
        ]
        with (base / "data.jsonl").open("w", encoding="utf-8") as fh:
            for row in data:
                fh.write(json.dumps(row) + "\n")

    def test_records_endpoint_enforces_pagination(self):
        response = self.client.get("/api/data/streams/test_stream/records/?page_size=50")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["page_size"], 10)
        self.assertEqual(len(payload["records"]), 10)

    def test_metrics_last5min(self):
        response = self.client.get("/api/data/streams/test_stream/metrics/last5min/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("amount", payload)
