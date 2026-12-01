package main

import (
	"context"
	"log"
	"os"
	"os/signal"
	"syscall"
	"time"

	"invoice-guard/ingestion-service/internal/ingestion"
)

func main() {
	log.SetFlags(log.LstdFlags | log.LUTC)

	config, err := ingestion.LoadConfig()
	if err != nil {
		log.Fatalf("load configuration: %v", err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	backoff := time.Second
	for ctx.Err() == nil {
		worker, err := ingestion.NewWorker(config)
		if err == nil {
			err = worker.Run(ctx)
		}
		if ctx.Err() != nil {
			return
		}
		log.Printf("ingestion worker stopped: %v; reconnecting in %s", err, backoff)
		timer := time.NewTimer(backoff)
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
		}
		if backoff < 30*time.Second {
			backoff *= 2
			if backoff > 30*time.Second {
				backoff = 30 * time.Second
			}
		}
	}
}
