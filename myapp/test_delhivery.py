from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from .delhivery import (
    DelhiveryError,
    _request,
    _waybill_from_manifest,
    check_serviceability,
    shipping_quote,
)


@override_settings(
    DELHIVERY_ENABLED=True,
    DELHIVERY_API_TOKEN="local-test-token",
    DELHIVERY_PICKUP_LOCATION="Test Warehouse",
    DELHIVERY_BASE_URL="https://track.delhivery.com",
    DELHIVERY_TIMEOUT=2,
    DELHIVERY_SHIPPING_MODE="S",
)
class DelhiveryClientTests(SimpleTestCase):
    @patch("myapp.delhivery.requests.request")
    def test_manifest_request_keeps_token_in_header_and_form_encodes_payload(self, send):
        send.return_value = Mock(status_code=200)
        send.return_value.json.return_value = {"packages": [{"waybill": "123456789"}]}
        payload = _request("POST", "/api/cmu/create.json", data={"format": "json", "data": "{}"})
        self.assertEqual(_waybill_from_manifest(payload), "123456789")
        kwargs = send.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Authorization"], "Token local-test-token")
        self.assertEqual(kwargs["data"]["format"], "json")
        self.assertFalse(kwargs["allow_redirects"])

    @patch("myapp.delhivery.cache.get", return_value=None)
    @patch("myapp.delhivery.cache.set")
    @patch("myapp.delhivery._request")
    def test_quote_requires_serviceable_prepaid_pin_and_positive_charge(self, request, _set, _get):
        request.side_effect = [
            {"delivery_codes": [{"postal_code": {"pin": 670571, "pre_paid": "Y", "remarks": ""}}]},
            [{"total_amount": "52.75"}],
        ]
        quote = shipping_quote(origin_pin="670353", destination_pin="670571", weight_grams=500)
        self.assertEqual(quote["amount"], "52.75")
        self.assertEqual(quote["fulfillment_provider"], "delhivery")
        self.assertEqual(request.call_args.kwargs["params"]["pt"], "Pre-paid")

    @patch("myapp.delhivery.cache.get", return_value=None)
    @patch("myapp.delhivery.cache.set")
    @patch("myapp.delhivery._request")
    def test_checkout_rejects_unserviceable_pin(self, request, _set, _get):
        request.return_value = {"delivery_codes": []}
        with self.assertRaises(DelhiveryError):
            check_serviceability("670571")

    def test_manifest_without_confirmed_awb_requires_review(self):
        self.assertEqual(_waybill_from_manifest({"success": False, "packages": [{"waybill": "123"}]}), "")
        self.assertEqual(_waybill_from_manifest({"packages": []}), "")
