package ingestion

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strings"
	"time"
)

const (
	eventExchange     = "invoice.events"
	verificationQueue = "invoice.verification"
	retryQueue        = "invoice.verification.retry"
	extractionQueue   = "invoice.extraction"
	statusQueue       = "invoice.portal-status"
)

type UploadedEvent struct {
	EventID   string `json:"event_id"`
	EventType string `json:"event_type"`
	InvoiceID int64  `json:"invoice_id"`
	VendorID  int64  `json:"vendor_id"`
	FileName  string `json:"file_name"`
	FileHash  string `json:"file_hash"`
}

type ResultEvent struct {
	EventID    string `json:"event_id"`
	EventType  string `json:"event_type"`
	OccurredAt string `json:"occurred_at"`
	InvoiceID  int64  `json:"invoice_id"`
	VendorID   int64  `json:"vendor_id"`
	FileName   string `json:"file_name"`
	FileHash   string `json:"file_hash"`
	MIMEType   string `json:"mime_type,omitempty"`
	Reason     string `json:"reason,omitempty"`
}

type VerificationRejection struct {
	Reason string
}

func (e *VerificationRejection) Error() string {
	return e.Reason
}

func parseUploadedEvent(body []byte) (UploadedEvent, error) {
	var event UploadedEvent
	if err := json.Unmarshal(body, &event); err != nil {
		return UploadedEvent{}, fmt.Errorf("decode invoice event: %w", err)
	}
	if event.EventType != "invoice.uploaded" || event.InvoiceID <= 0 || event.VendorID <= 0 {
		return UploadedEvent{}, fmt.Errorf("invalid invoice.uploaded event identifiers or type")
	}
	if strings.TrimSpace(event.FileName) == "" {
		return UploadedEvent{}, fmt.Errorf("invoice event has no storage key")
	}
	if len(event.FileHash) != 64 {
		return UploadedEvent{}, fmt.Errorf("invoice event has an invalid SHA-256 hash")
	}
	if _, err := hex.DecodeString(event.FileHash); err != nil {
		return UploadedEvent{}, fmt.Errorf("invoice event has an invalid SHA-256 hash: %w", err)
	}
	return event, nil
}

func resultEvent(source UploadedEvent, eventType, mimeType, reason string) (ResultEvent, error) {
	eventID, err := newEventID()
	if err != nil {
		return ResultEvent{}, fmt.Errorf("create result event id: %w", err)
	}
	return ResultEvent{
		EventID:    eventID,
		EventType:  eventType,
		OccurredAt: time.Now().UTC().Format(time.RFC3339Nano),
		InvoiceID:  source.InvoiceID,
		VendorID:   source.VendorID,
		FileName:   source.FileName,
		FileHash:   source.FileHash,
		MIMEType:   mimeType,
		Reason:     reason,
	}, nil
}
