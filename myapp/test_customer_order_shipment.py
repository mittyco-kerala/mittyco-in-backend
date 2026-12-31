from django.test import override_settings
from django.utils import timezone
from unittest.mock import patch
from rest_framework.test import APITestCase

from myapp.models import Order, User


@override_settings(SECURE_SSL_REDIRECT=False)
class CustomerOrderShipmentTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(email="buyer@example.invalid", password="BuyerPass123!")
        self.other = User.objects.create_user(email="other@example.invalid", password="OtherPass123!")
        self.client.force_authenticate(user=self.customer)

    def test_booked_tracking_is_visible_only_to_order_owner(self):
        order = Order.objects.create(
            user=self.customer,
            status="Processing",
            fulfillment_provider="india_post",
            india_post_booking_status="Booked",
            india_post_barcode="CX477490394IN",
            india_post_tracking_status="Item dispatched",
            india_post_tracking_events=[{
                "event": "Item dispatched",
                "office": "Kannur SO",
                "date": "2026-12-20",
                "time": "10:00",
                "remarks": "Private provider note",
            }],
            india_post_last_error="Internal API error",
        )
        Order.objects.create(user=self.other, fulfillment_provider="india_post")

        response = self.client.get("/my-orders/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], order.id)
        self.assertEqual(response.data[0]["status"], "Processing")
        self.assertEqual(response.data[0]["shipment"]["tracking_number"], "CX477490394IN")
        self.assertEqual(response.data[0]["shipment"]["latest_event"]["event"], "Item dispatched")
        self.assertNotIn("remarks", response.data[0]["shipment"]["latest_event"])
        self.assertNotIn("india_post_last_error", response.data[0])

    def test_reserved_barcode_is_hidden_until_booking_is_confirmed(self):
        Order.objects.create(
            user=self.customer,
            fulfillment_provider="india_post",
            india_post_booking_status="Rejected",
            india_post_barcode="CX477490394IN",
            india_post_tracking_status="Unverified",
        )

        shipment = self.client.get("/my-orders/").data[0]["shipment"]

        self.assertFalse(shipment["booking_confirmed"])
        self.assertIsNone(shipment["tracking_number"])
        self.assertIsNone(shipment["tracking_status"])

    def test_missing_provider_update_uses_order_progress_instead(self):
        Order.objects.create(
            user=self.customer,
            status="Processing",
            fulfillment_provider="india_post",
            india_post_booking_status="Booked",
            india_post_tracking_status="Not available",
        )

        shipment = self.client.get("/my-orders/").data[0]["shipment"]

        self.assertTrue(shipment["booking_confirmed"])
        self.assertIsNone(shipment["tracking_status"])

    @patch("myapp.delhivery.refresh_tracking")
    def test_customer_refreshes_only_their_delhivery_tracking(self, refresh):
        order = Order.objects.create(
            user=self.customer,
            status="Processing",
            fulfillment_provider="delhivery",
            delhivery_booking_status="Booked",
            delhivery_waybill="123456789012",
        )
        refresh.side_effect = lambda order_id: Order.objects.filter(pk=order_id).update(
            status="Shipped",
            delhivery_tracking_status="In Transit",
            delhivery_tracking_last_synced_at=timezone.now(),
            delhivery_tracking_events=[{
                "event": "Package dispatched",
                "office": "Kannur",
                "date": "2026-12-21 11:00:00",
                "private_note": "Must not be exposed",
            }],
        )

        response = self.client.post(f"/my-orders/{order.id}/refresh-tracking/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "Shipped")
        self.assertEqual(response.data["shipment"]["tracking_number"], "123456789012")
        self.assertEqual(response.data["shipment"]["tracking_events"][0]["event"], "Package dispatched")
        self.assertNotIn("private_note", response.data["shipment"]["tracking_events"][0])
        refresh.assert_called_once_with(order.id)

        cached = self.client.post(f"/my-orders/{order.id}/refresh-tracking/")
        self.assertEqual(cached.status_code, 200)
        refresh.assert_called_once_with(order.id)

        self.client.force_authenticate(user=self.other)
        denied = self.client.post(f"/my-orders/{order.id}/refresh-tracking/")
        self.assertEqual(denied.status_code, 403)
        refresh.assert_called_once_with(order.id)
