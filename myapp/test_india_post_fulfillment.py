from unittest.mock import patch
from types import SimpleNamespace

from django.test import SimpleTestCase

from .india_post_fulfillment import (
    IndiaPostDirectAPI,
    IndiaPostFulfillmentError,
    refresh_local_order_india_post_tracking,
)


class IndiaPostDirectAPITests(SimpleTestCase):
    @patch("myapp.india_post_fulfillment.requests.request")
    @patch("myapp.india_post_fulfillment.IndiaPostTariffClient._access_token", return_value="test-token")
    def test_booking_403_identifies_access_check_without_retrying(self, access_token, request):
        request.return_value.status_code = 403
        request.return_value.ok = False

        with self.assertRaises(IndiaPostFulfillmentError) as caught:
            IndiaPostDirectAPI._request_json(
                "/process-articles/1234567890",
                method="POST",
                payload={"articles": []},
                api_versioned=False,
            )

        self.assertEqual(caught.exception.status_code, 403)
        self.assertFalse(caught.exception.outcome_unknown)
        self.assertIn("server IP whitelist", str(caught.exception))
        self.assertEqual(request.call_count, 1)
        self.assertIn("/beextcustomer/process-articles/1234567890", request.call_args.args[1])

    @patch("myapp.india_post_fulfillment.requests.request")
    @patch("myapp.india_post_fulfillment.IndiaPostTariffClient._access_token", return_value="test-token")
    def test_tracking_403_identifies_tracking_access(self, access_token, request):
        request.return_value.status_code = 403
        request.return_value.ok = False

        with self.assertRaises(IndiaPostFulfillmentError) as caught:
            IndiaPostDirectAPI._request_json(
                "/tracking/bulk",
                method="POST",
                payload={"bulk": ["AA123456785IN"]},
            )

        self.assertEqual(caught.exception.status_code, 403)
        self.assertIn("tracking API access", str(caught.exception))
        self.assertEqual(request.call_count, 1)

    @patch("myapp.india_post_fulfillment.IndiaPostDirectAPI.tracking")
    @patch("myapp.india_post_fulfillment.Order.objects.get")
    def test_reserved_barcode_is_not_tracked_before_booking_confirmation(self, get_order, tracking):
        get_order.return_value = SimpleNamespace(
            fulfillment_provider="india_post",
            india_post_barcode="AA123456785IN",
            india_post_booking_status="Rejected",
        )

        with self.assertRaises(IndiaPostFulfillmentError) as caught:
            refresh_local_order_india_post_tracking(42)

        self.assertIn("not confirmed", str(caught.exception))
        tracking.assert_not_called()

    @patch.object(IndiaPostDirectAPI, "_request_json")
    def test_search_post_offices_unwraps_production_data_envelope(self, request_json):
        request_json.return_value = {
            "status_code": 200,
            "success": True,
            "message": "list retrieved successfully",
            "returned_records_count": 3,
            "data": [
                {
                    "pincode": 670353,
                    "office_name": "CRPF Camp Aravanchal SO",
                    "office_id": "22661066",
                    "office_type_code": "SPO",
                    "state_name": "Kerala",
                    "delivery_office_flag": True,
                    "city_name": "KANNUR",
                },
                {
                    "pincode": 670353,
                    "office_name": "Nhekly BO",
                    "office_id": "22102324",
                    "office_type_code": "BPO",
                    "state_name": "Kerala",
                    "delivery_office_flag": True,
                    "city_name": "KANNUR",
                },
                {
                    "pincode": 670353,
                    "office_name": "Non-delivery office",
                    "office_id": "22102325",
                    "office_type_code": "SO",
                    "state_name": "Kerala",
                    "delivery_office_flag": False,
                    "city_name": "KANNUR",
                },
            ],
        }

        offices = IndiaPostDirectAPI.search_post_offices("670353")

        self.assertEqual(
            offices,
            [
                {
                    "office_id": "22661066",
                    "office_name": "CRPF Camp Aravanchal SO",
                    "office_type_code": "SPO",
                    "pincode": "670353",
                    "state_name": "Kerala",
                    "city_name": "KANNUR",
                }
            ],
        )

    @patch.object(IndiaPostDirectAPI, "_request_json")
    def test_search_post_offices_still_accepts_a_bare_list(self, request_json):
        request_json.return_value = [
            {
                "pincode": "670306",
                "office_name": "Payyanur SO",
                "office_id": "22611000",
                "office_type_code": "SO",
                "state_name": "Kerala",
                "delivery_office_flag": True,
                "city_name": "Payyanur",
            }
        ]

        offices = IndiaPostDirectAPI.search_post_offices("670306")

        self.assertEqual(len(offices), 1)
        self.assertEqual(offices[0]["office_id"], "22611000")
