.PHONY: install serve demo cli test

install:
	pip install -r requirements-dev.txt

serve:
	python -m server.app

demo:
	DEMO_MODE=true python -m server.app

cli:
	node cli/gh-metrics.js repo fastapi/fastapi

test:
	pytest -q
