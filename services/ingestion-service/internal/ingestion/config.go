package ingestion

import (
	"fmt"
	"net/url"
	"os"
	"strings"
)

type Config struct {
	RabbitMQURL string
	MinIOURL    *url.URL
	AccessKey   string
	SecretKey   string
	Bucket      string
}

func LoadConfig() (Config, error) {
	config := Config{
		RabbitMQURL: envOrDefault("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5672/%2F"),
		AccessKey:   envOrDefault("MINIO_ROOT_USER", "invoice_guard"),
		SecretKey:   envOrDefault("MINIO_ROOT_PASSWORD", "dev_minio_change_me"),
		Bucket:      envOrDefault("MINIO_BUCKET", "invoice-files"),
	}

	endpoint, err := url.Parse(envOrDefault("MINIO_ENDPOINT_URL", "http://127.0.0.1:9000"))
	if err != nil || (endpoint.Scheme != "http" && endpoint.Scheme != "https") || endpoint.Host == "" {
		return Config{}, fmt.Errorf("MINIO_ENDPOINT_URL must be an absolute http(s) URL")
	}
	if strings.TrimSpace(config.RabbitMQURL) == "" || config.AccessKey == "" || config.SecretKey == "" || config.Bucket == "" {
		return Config{}, fmt.Errorf("RabbitMQ and MinIO settings must not be empty")
	}
	config.MinIOURL = endpoint
	return config, nil
}

func envOrDefault(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}
