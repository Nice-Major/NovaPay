.PHONY: test run image ci sam docker-check

test:
	python -m unittest discover -s tests -v

run:
	python app.py

image:
	docker build -t novapay-wallet:local .

sam:
	sam validate --template-file template.yaml --lint

ci:
	powershell -ExecutionPolicy Bypass -File .\scripts\local_ci.ps1

docker-check:
	docker build -t novapay-wallet:local .
	docker run --rm novapay-wallet:local id
