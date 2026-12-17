.PHONY: install test lint build local deploy seed test-email jobs logs

VENV ?= .venv
PY   := $(VENV)/bin/python
STACK ?= job-alert
REGION ?= $(or $(shell aws configure get region 2>/dev/null),us-east-1)

install:            ## create venv and install dev dependencies
	python3.12 -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements-dev.txt

test:               ## unit tests (no network, no AWS)
	$(PY) -m pytest

lint:               ## validate the CloudFormation/SAM template
	$(VENV)/bin/cfn-lint template.yaml

build:              ## package the Lambda into .aws-sam/ (inside Docker, so no local Python 3.12 needed)
	sam build --use-container

local: build        ## run the real Lambda in Docker against live job boards; no DynamoDB, no email
	@test -f env.json || cp env.example.json env.json
	sam local invoke CheckerFunction -e events/scheduled.json --env-vars env.json \
		--parameter-overrides NotificationEmail=local@example.com

deploy: lint test build  ## creates/updates AWS resources (reads samconfig.toml, asks before applying)
	sam deploy

seed:               ## mark everything currently posted as seen, without emailing
	aws lambda invoke --region $(REGION) --function-name $(STACK)-checker \
		--cli-binary-format raw-in-base64-out --payload file://events/seed.json /dev/stdout

test-email:         ## email a digest of the 10 newest current matches (table untouched)
	aws lambda invoke --region $(REGION) --function-name $(STACK)-checker \
		--cli-binary-format raw-in-base64-out --payload file://events/test-email.json /dev/stdout

jobs:               ## list every job recorded in the seen-jobs table
	aws dynamodb scan --region $(REGION) --table-name $(STACK)-seen-jobs \
		--projection-expression "company, title, #u" --expression-attribute-names '{"#u":"url"}' \
		--query "Items[].[company.S, title.S, url.S]" --output text | sort

logs:               ## tail the Lambda logs
	sam logs --stack-name $(STACK) --name CheckerFunction --tail
