IMAGE := personal-finance-bot
CONTAINER := personal-finance-bot

.PHONY: build run stop rm test help

help: ## Показать список команд
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

test: ## Прогнать тесты
	uv run --group dev pytest

build: ## Собрать Docker-образ
	docker build -t $(IMAGE) .

run: build ## Запустить контейнер (нужен .env в корне проекта)
	mkdir -p data
	docker run -d --name $(CONTAINER) \
		--env-file .env \
		-e DATABASE_PATH=/app/data/finance.sqlite3 \
		-v "$(CURDIR)/data:/app/data" \
		$(IMAGE)

stop: ## Остановить контейнер
	docker stop $(CONTAINER)

rm: ## Удалить контейнер
	docker rm $(CONTAINER)
