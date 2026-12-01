import base64

from openai import OpenAI

from .config import OPENAI_API_KEY, OPENAI_MODEL
from .schema import EXTRACTION_JSON_SCHEMA, InvoiceExtraction

SUPPORTED_MIME_TYPES = {"application/pdf", "image/jpeg", "image/png"}


def extract_document(document, mime_type, filename):
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is required to extract invoice documents.")
    if mime_type not in SUPPORTED_MIME_TYPES:
        raise ValueError(f"Unsupported document MIME type: {mime_type}")

    encoded_document = base64.b64encode(document).decode("ascii")
    if mime_type == "application/pdf":
        file_input = {
            "type": "input_file",
            "filename": filename,
            "file_data": f"data:{mime_type};base64,{encoded_document}",
        }
    else:
        file_input = {
            "type": "input_image",
            "image_url": f"data:{mime_type};base64,{encoded_document}",
        }

    client = OpenAI(api_key=OPENAI_API_KEY, max_retries=0, timeout=90)
    response = client.responses.create(
        model=OPENAI_MODEL,
        input=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": (
                            "Extract the supplier invoice's line items. Return decimal quantities and "
                            "amounts as strings without currency symbols. Use the printed line total; "
                            "do not invent missing values. Use null for unknown invoice-level values "
                            "and zero tax when no tax is shown. Preserve each description as written."
                        ),
                    },
                    file_input,
                ],
            }
        ],
        text={
            "format": {
                "type": "json_schema",
                "name": "invoice_extraction",
                "strict": True,
                "schema": EXTRACTION_JSON_SCHEMA,
            }
        },
    )
    if not response.output_text:
        raise ValueError("The extraction provider returned no structured output.")
    return InvoiceExtraction.model_validate_json(response.output_text)
