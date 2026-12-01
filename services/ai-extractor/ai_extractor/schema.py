from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


_DECIMAL_3 = r"^\d+(?:\.\d{1,3})?$"
_DECIMAL_2 = r"^\d+(?:\.\d{1,2})?$"

EXTRACTION_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "vendor_name": {"type": ["string", "null"]},
        "invoice_number": {"type": ["string", "null"]},
        "currency": {"type": ["string", "null"], "pattern": "^[A-Z]{3}$"},
        "total_amount": {
            "type": ["string", "null"],
            "pattern": _DECIMAL_2,
            "description": "Invoice total as a decimal string without a currency symbol.",
        },
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "quantity": {"type": "string", "pattern": _DECIMAL_3},
                    "unit_price": {"type": "string", "pattern": _DECIMAL_2},
                    "tax_amount": {"type": "string", "pattern": _DECIMAL_2},
                    "total_price": {"type": "string", "pattern": _DECIMAL_2},
                },
                "required": [
                    "description",
                    "quantity",
                    "unit_price",
                    "tax_amount",
                    "total_price",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["vendor_name", "invoice_number", "currency", "total_amount", "items"],
    "additionalProperties": False,
}


class ExtractedLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=500)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    tax_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    total_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class InvoiceExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_name: str | None
    invoice_number: str | None
    currency: str | None = Field(pattern=r"^[A-Z]{3}$")
    total_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    items: list[ExtractedLineItem] = Field(max_length=1000)
