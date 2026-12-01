package ingestion

import (
	"encoding/json"
	"net/http"
	"testing"
)

func TestParseUploadedEvent(t *testing.T) {
	body, err := json.Marshal(UploadedEvent{
		EventType: "invoice.uploaded",
		InvoiceID: 42,
		VendorID:  7,
		FileName:  "invoices/2026/11/bill.pdf",
		FileHash:  "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
	})
	if err != nil {
		t.Fatal(err)
	}

	event, err := parseUploadedEvent(body)
	if err != nil {
		t.Fatalf("parse valid event: %v", err)
	}
	if event.InvoiceID != 42 || event.FileName != "invoices/2026/11/bill.pdf" {
		t.Fatalf("unexpected parsed event: %+v", event)
	}
}

func TestParseUploadedEventRejectsInvalidHash(t *testing.T) {
	body := []byte(`{"event_type":"invoice.uploaded","invoice_id":42,"vendor_id":7,"file_name":"bill.pdf","file_hash":"not-a-hash"}`)

	if _, err := parseUploadedEvent(body); err == nil {
		t.Fatal("expected invalid hash to be rejected")
	}
}

func TestParseUploadedEventRejectsUnexpectedEventType(t *testing.T) {
	body := []byte(`{"event_type":"invoice.verified","invoice_id":42,"vendor_id":7,"file_name":"bill.pdf","file_hash":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}`)

	if _, err := parseUploadedEvent(body); err == nil {
		t.Fatal("expected unexpected event type to be rejected")
	}
}

func TestSupportedMIMEType(t *testing.T) {
	if !supportedMIMEType(http.DetectContentType([]byte("%PDF-1.7"))) {
		t.Fatal("expected PDF to be supported")
	}
	if supportedMIMEType(http.DetectContentType([]byte("not an invoice format"))) {
		t.Fatal("expected plain text to be rejected")
	}
}
