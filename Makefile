.PHONY: data mock-llm reset run-batch1 run-batch2 test

data:
	python3 scripts/gen_data.py --rows 200000 --seed 7

mock-llm:
	python3 vendor/mock_llm/server.py

reset:
	curl -s -X POST localhost:8099/admin/reset
	rm -rf state out

run-batch1:
	python3 -m src.main --input data/raw/batch1

run-batch2:
	python3 -m src.main --input data/raw/batch2

test:
	python3 -m pytest -q
