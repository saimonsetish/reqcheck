PY ?= python
IN ?= docs/requirements.md
OUT ?= sample_output/report.md

run:
	$(PY) -m reqcheck $(IN) $(OUT)
test:
	$(PY) -m pytest -q
eval:
	$(PY) -m eval.run

demo:
	$(PY) -m reqcheck sample_input/sample_spec.md sample_output/demo_report.md
mock:
	$(PY) -m reqcheck sample_input/sample_spec.md /tmp/mock_report.md --provider mock --no-cache
fast:
	$(PY) -m reqcheck $(IN) $(OUT) --fast
