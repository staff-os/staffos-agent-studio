.PHONY: build test lint smoke image image-cn clean

BIN_DIR := bin
IMAGE   := staffos-sandbox-gateway:local

build:
	go build -o $(BIN_DIR)/staffos-sandbox-gateway ./cmd/gateway

test:
	go test ./...

# Requires golangci-lint; go vet is the floor everyone can run.
lint:
	go vet ./...

# End-to-end against a real daemon and a real sandbox image. Needs docker.
smoke:
	./scripts/smoke.sh

image:
	docker build -t $(IMAGE) .

image-cn:
	docker build -f Dockerfile.cn -t $(IMAGE)-fix .

clean:
	rm -rf $(BIN_DIR)
