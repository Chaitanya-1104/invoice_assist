FROM golang:1.22-alpine AS build

WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -o /out/ingestion-worker ./cmd/worker

FROM alpine:3.21
RUN apk add --no-cache ca-certificates
RUN addgroup -S app && adduser -S -G app app
COPY --from=build /out/ingestion-worker /usr/local/bin/ingestion-worker
USER app
ENTRYPOINT ["/usr/local/bin/ingestion-worker"]
