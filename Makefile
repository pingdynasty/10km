# Tests for 10km. See the Testing section of docs/contributing.md.
IMAGE ?= 10km

.PHONY: test test-all agent-test conformance scenarios smoke smoke-host

# The quick set: unit, script and fake-agent tests except the slow ones
# (testenv.slow, or SLOW = True in a module), in parallel (JOBS=N; default: CPU
# count). Run before every commit.
JOBS ?=
test:
	python3 tests/run.py $(if $(JOBS),-j $(JOBS))

# Everything: the quick set and the slow tests (end to end, scenarios, full
# curation passes). CI runs it; run it before a pull request.
test-all:
	python3 tests/run.py --all $(if $(JOBS),-j $(JOBS))

# The official MCP SDK's client against `10km mcp` (M107). MCP_SDK_PYTHON: the
# Python of a virtualenv with the SDK (test-only, no network).
conformance:
	@if [ -z "$(MCP_SDK_PYTHON)" ]; then \
	  echo "make conformance: MCP_SDK_PYTHON is not set; set it to the Python of a virtualenv with the official MCP SDK (mcp 2.3.0+, MCP 2026-07-28)" >&2; exit 2; fi
	"$(MCP_SDK_PYTHON)" tests/sdk_conformance.py

# Opt-in tests that run a real agent harness and spend credits (tests/agent/).
agent-test:
	python3 tests/run.py --agent $(if $(JOBS),-j $(JOBS))

# End-to-end scenarios with the fake agent, on this host.
scenarios:
	python3 -m unittest -v tests/test_scenarios.py

# End-to-end smoke test and scenarios in the container.
smoke:
	docker build -t $(IMAGE) .
	docker run --rm $(IMAGE) sh -c '/opt/10km/tests/smoke.sh && cd /opt/10km && python3 -m unittest -v tests/test_scenarios.py'

# End-to-end smoke test on this host (needs bash, git, jq and python3).
smoke-host:
	tests/smoke.sh
