PY ?= ./.venv/bin/python3

.PHONY: help test run switcher export-public

help:
	@echo "make test           运行 149 项测试"
	@echo "make run            启动面板 :8888"
	@echo "make switcher       启动引擎切换面板 :8889"
	@echo "make export-public  导出去敏的公开快照到 /tmp/spark-monitor-public"

test:
	$(PY) -m pytest test_monitor.py -q

run:
	$(PY) monitor.py

switcher:
	$(PY) engine_switcher.py

export-public:
	$(PY) scripts/export_public.py /tmp/spark-monitor-public
