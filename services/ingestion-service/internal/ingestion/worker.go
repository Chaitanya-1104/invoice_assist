package ingestion

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"time"

	"github.com/minio/minio-go/v7"
	"github.com/minio/minio-go/v7/pkg/credentials"
	amqp "github.com/rabbitmq/amqp091-go"
)

type Worker struct {
	config      Config
	objectStore *minio.Client
}

func NewWorker(config Config) (*Worker, error) {
	client, err := minio.New(config.MinIOURL.Host, &minio.Options{
		Creds:  credentials.NewStaticV4(config.AccessKey, config.SecretKey, ""),
		Secure: config.MinIOURL.Scheme == "https",
		Region: "us-east-1",
	})
	if err != nil {
		return nil, fmt.Errorf("configure MinIO client: %w", err)
	}
	return &Worker{config: config, objectStore: client}, nil
}

func (w *Worker) Run(ctx context.Context) error {
	connection, err := amqp.Dial(w.config.RabbitMQURL)
	if err != nil {
		return fmt.Errorf("connect to RabbitMQ: %w", err)
	}
	defer connection.Close()

	consumer, err := connection.Channel()
	if err != nil {
		return fmt.Errorf("open RabbitMQ consumer channel: %w", err)
	}
	defer consumer.Close()

	publisher, err := connection.Channel()
	if err != nil {
		return fmt.Errorf("open RabbitMQ publisher channel: %w", err)
	}
	defer publisher.Close()

	if err := declareTopology(consumer); err != nil {
		return fmt.Errorf("declare RabbitMQ topology: %w", err)
	}
	if err := publisher.Confirm(false); err != nil {
		return fmt.Errorf("enable RabbitMQ publisher confirms: %w", err)
	}
	confirms := publisher.NotifyPublish(make(chan amqp.Confirmation, 1))

	if err := consumer.Qos(1, 0, false); err != nil {
		return fmt.Errorf("configure RabbitMQ prefetch: %w", err)
	}
	deliveries, err := consumer.Consume(verificationQueue, "", false, false, false, false, nil)
	if err != nil {
		return fmt.Errorf("consume invoice.uploaded events: %w", err)
	}
	log.Printf("consuming invoice.uploaded events from %s", verificationQueue)

	for {
		select {
		case <-ctx.Done():
			return nil
		case delivery, ok := <-deliveries:
			if !ok {
				return fmt.Errorf("RabbitMQ delivery channel closed")
			}
			w.handleDelivery(ctx, publisher, confirms, delivery)
		}
	}
}

func (w *Worker) handleDelivery(
	ctx context.Context,
	publisher *amqp.Channel,
	confirms <-chan amqp.Confirmation,
	delivery amqp.Delivery,
) {
	event, err := parseUploadedEvent(delivery.Body)
	if err != nil {
		log.Printf("reject malformed invoice event: %v", err)
		if rejectErr := delivery.Reject(false); rejectErr != nil {
			log.Printf("reject invoice event: %v", rejectErr)
		}
		return
	}

	mimeType, err := w.verifyObject(ctx, event)
	eventType := "invoice.verified"
	reason := ""
	if err != nil {
		var rejection *VerificationRejection
		if !errors.As(err, &rejection) {
			log.Printf("temporary verification failure for invoice %d: %v", event.InvoiceID, err)
			if retryErr := publishRetry(ctx, publisher, confirms, delivery); retryErr != nil {
				log.Printf("schedule invoice retry: %v", retryErr)
				if nackErr := delivery.Nack(false, true); nackErr != nil {
					log.Printf("requeue invoice event: %v", nackErr)
				}
			} else if ackErr := delivery.Ack(false); ackErr != nil {
				log.Printf("acknowledge invoice %d after retry scheduling: %v", event.InvoiceID, ackErr)
			}
			return
		}
		eventType = "invoice.rejected"
		reason = rejection.Reason
	}

	result, err := resultEvent(event, eventType, mimeType, reason)
	if err == nil {
		err = publishResult(ctx, publisher, confirms, result)
	}
	if err != nil {
		log.Printf("publish result for invoice %d: %v", event.InvoiceID, err)
		if nackErr := delivery.Nack(false, true); nackErr != nil {
			log.Printf("requeue invoice event: %v", nackErr)
		}
		return
	}

	if err := delivery.Ack(false); err != nil {
		log.Printf("acknowledge invoice %d: %v", event.InvoiceID, err)
	}
}

func (w *Worker) verifyObject(ctx context.Context, event UploadedEvent) (string, error) {
	object, err := w.objectStore.GetObject(ctx, w.config.Bucket, event.FileName, minio.GetObjectOptions{})
	if err != nil {
		return "", fmt.Errorf("get invoice object: %w", err)
	}
	defer object.Close()

	info, err := object.Stat()
	if err != nil {
		response := minio.ToErrorResponse(err)
		if response.Code == "NoSuchKey" || response.Code == "NoSuchBucket" {
			return "", &VerificationRejection{Reason: "invoice object is missing"}
		}
		return "", fmt.Errorf("stat invoice object: %w", err)
	}
	if info.Size == 0 {
		return "", &VerificationRejection{Reason: "invoice file is empty"}
	}

	header := make([]byte, 512)
	n, err := io.ReadFull(object, header)
	if err != nil && !errors.Is(err, io.EOF) && !errors.Is(err, io.ErrUnexpectedEOF) {
		return "", fmt.Errorf("read invoice header: %w", err)
	}
	mimeType := http.DetectContentType(header[:n])
	if !supportedMIMEType(mimeType) {
		return mimeType, &VerificationRejection{Reason: "unsupported invoice MIME type: " + mimeType}
	}

	digest := sha256.New()
	if _, err := digest.Write(header[:n]); err != nil {
		return "", fmt.Errorf("hash invoice header: %w", err)
	}
	if _, err := io.Copy(digest, object); err != nil {
		return "", fmt.Errorf("hash invoice object: %w", err)
	}
	if hex.EncodeToString(digest.Sum(nil)) != event.FileHash {
		return mimeType, &VerificationRejection{Reason: "invoice file checksum mismatch"}
	}
	return mimeType, nil
}

func publishResult(
	ctx context.Context,
	channel *amqp.Channel,
	confirms <-chan amqp.Confirmation,
	event ResultEvent,
) error {
	body, err := json.Marshal(event)
	if err != nil {
		return fmt.Errorf("encode invoice result: %w", err)
	}
	return publishConfirmed(ctx, channel, confirms, eventExchange, event.EventType, true, amqp.Publishing{
		ContentType:  "application/json",
		DeliveryMode: amqp.Persistent,
		MessageId:    event.EventID,
		Type:         event.EventType,
		Body:         body,
	})
}

func publishRetry(
	ctx context.Context,
	channel *amqp.Channel,
	confirms <-chan amqp.Confirmation,
	delivery amqp.Delivery,
) error {
	return publishConfirmed(ctx, channel, confirms, "", retryQueue, true, amqp.Publishing{
		ContentType:  delivery.ContentType,
		DeliveryMode: amqp.Persistent,
		Headers:      delivery.Headers,
		MessageId:    delivery.MessageId,
		Type:         delivery.Type,
		Body:         delivery.Body,
	})
}

func publishConfirmed(
	ctx context.Context,
	channel *amqp.Channel,
	confirms <-chan amqp.Confirmation,
	exchange string,
	routingKey string,
	mandatory bool,
	message amqp.Publishing,
) error {
	publishCtx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	if err := channel.PublishWithContext(publishCtx, exchange, routingKey, mandatory, false, message); err != nil {
		return fmt.Errorf("publish %s: %w", routingKey, err)
	}
	select {
	case confirmation, ok := <-confirms:
		if !ok {
			return fmt.Errorf("publisher confirmation channel closed")
		}
		if !confirmation.Ack {
			return fmt.Errorf("RabbitMQ rejected publication to %s", routingKey)
		}
	case <-publishCtx.Done():
		return fmt.Errorf("wait for RabbitMQ publisher confirmation: %w", publishCtx.Err())
	}
	return nil
}

func declareTopology(channel *amqp.Channel) error {
	if err := channel.ExchangeDeclare(eventExchange, "topic", true, false, false, false, nil); err != nil {
		return err
	}
	bindings := []struct {
		queue      string
		routingKey string
	}{
		{verificationQueue, "invoice.uploaded"},
		{extractionQueue, "invoice.verified"},
		{statusQueue, "invoice.verified"},
		{statusQueue, "invoice.rejected"},
	}
	for _, binding := range bindings {
		if _, err := channel.QueueDeclare(binding.queue, true, false, false, false, nil); err != nil {
			return err
		}
		if err := channel.QueueBind(binding.queue, binding.routingKey, eventExchange, false, nil); err != nil {
			return err
		}
	}
	_, err := channel.QueueDeclare(retryQueue, true, false, false, false, amqp.Table{
		"x-message-ttl":             int32(5000),
		"x-dead-letter-exchange":    eventExchange,
		"x-dead-letter-routing-key": "invoice.uploaded",
	})
	if err != nil {
		return err
	}
	return nil
}

func newEventID() (string, error) {
	bytes := make([]byte, 16)
	if _, err := rand.Read(bytes); err != nil {
		return "", err
	}
	return hex.EncodeToString(bytes), nil
}

func supportedMIMEType(mimeType string) bool {
	return mimeType == "application/pdf" || mimeType == "image/jpeg" || mimeType == "image/png"
}
