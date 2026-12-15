.PHONY: run test report clean

run:
	python3 -m app.server --port 8000

test:
	python3 -m unittest discover -s tests -v

report:
	python3 tools/reconcile_report.py

bot:
	python3 -m app.server --telegram-poll

clean:
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
