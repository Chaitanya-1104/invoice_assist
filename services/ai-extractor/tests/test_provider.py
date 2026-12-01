import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from ai_extractor import provider
from ai_extractor.schema import InvoiceExtraction


VALID_RESPONSE = {
    "vendor_name": "Fresh Foods",
    "invoice_number": "INV-12",
    "currency": "USD",
    "total_amount": "12.50",
    "items": [
        {
            "description": "Apples",
            "quantity": "2",
            "unit_price": "5.00",
            "tax_amount": "0.50",
            "total_price": "10.50",
        }
    ],
}


class ExtractionSchemaTests(unittest.TestCase):
    def test_schema_parses_decimal_strings_and_rejects_invalid_quantity(self):
        parsed = InvoiceExtraction.model_validate(VALID_RESPONSE)
        self.assertEqual(str(parsed.items[0].quantity), "2")
        self.assertEqual(str(parsed.total_amount), "12.50")

        invalid = {**VALID_RESPONSE, "items": [{**VALID_RESPONSE["items"][0], "quantity": "0"}]}
        with self.assertRaises(ValidationError):
            InvoiceExtraction.model_validate(invalid)

    @patch.object(provider, "OpenAI")
    def test_pdf_request_uses_strict_schema_and_returns_validated_data(self, openai):
        openai.return_value.responses.create.return_value = SimpleNamespace(
            output_text=json.dumps(VALID_RESPONSE)
        )
        with patch.object(provider, "OPENAI_API_KEY", "test-key"):
            result = provider.extract_document(b"%PDF-test", "application/pdf", "invoice.pdf")

        self.assertEqual(result.invoice_number, "INV-12")
        request = openai.return_value.responses.create.call_args.kwargs
        self.assertTrue(request["text"]["format"]["strict"])
        self.assertEqual(request["input"][0]["content"][1]["type"], "input_file")
        self.assertTrue(
            request["input"][0]["content"][1]["file_data"].startswith("data:application/pdf;base64,")
        )

    @patch.object(provider, "OpenAI")
    def test_image_request_uses_inline_image_input(self, openai):
        openai.return_value.responses.create.return_value = SimpleNamespace(
            output_text=json.dumps(VALID_RESPONSE)
        )
        with patch.object(provider, "OPENAI_API_KEY", "test-key"):
            provider.extract_document(b"\x89PNG", "image/png", "invoice.png")

        self.assertEqual(
            openai.return_value.responses.create.call_args.kwargs["input"][0]["content"][1]["type"],
            "input_image",
        )

    def test_missing_api_key_is_reported(self):
        with patch.object(provider, "OPENAI_API_KEY", ""):
            with self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY"):
                provider.extract_document(b"invoice", "application/pdf", "invoice.pdf")


if __name__ == "__main__":
    unittest.main()
