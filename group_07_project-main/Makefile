# Compiler settings
CXX      := g++
CC       := gcc

# Receive buffers stay small; image uploads are drained to disk on each read.
MG_FLAGS := -DMG_IO_SIZE=65536 -DMG_MAX_RECV_SIZE=262144 -D_FILE_OFFSET_BITS=64 -DMG_ENABLE_IPV6=1

INCLUDES := -I./src -I./src/vendor

CXXFLAGS := -std=c++17 -Wall -O2 -pthread $(INCLUDES) $(MG_FLAGS) -Wno-unknown-pragmas
CFLAGS   := -Wall -O2 -I./src/vendor $(MG_FLAGS)
LDFLAGS  := -pthread -lm
# The compiler writes each object's header dependencies beside it (build/src/main.d), with an
# empty rule per header (-MP) so that a deleted header does not stop the next build.
DEPFLAGS := -MMD -MP
LDLIBS   := -largon2

# Project details
TARGET_BIN := kvm-web
BUILD_DIR  := build
SRC_DIR    := src

# Source files
SRCS_CPP := $(SRC_DIR)/main.cpp \
			$(SRC_DIR)/kvm_server.cpp \
			$(SRC_DIR)/upload_handler.cpp \
			$(SRC_DIR)/upload_worker.cpp \
			$(SRC_DIR)/upload_storage.cpp \
			$(SRC_DIR)/auth.cpp \
			$(SRC_DIR)/audit.cpp \
			$(SRC_DIR)/gpio.cpp \
			$(SRC_DIR)/netboot.cpp \
			$(SRC_DIR)/iscsi.cpp \
			$(SRC_DIR)/memory_findings.cpp \
			$(SRC_DIR)/bmc_proxy.cpp \
			$(SRC_DIR)/thermal_camera.cpp \
			$(SRC_DIR)/inventory.cpp \
			$(SRC_DIR)/experiment_report.cpp \
			$(SRC_DIR)/boot_report.cpp \
			$(SRC_DIR)/component_map.cpp \
			$(SRC_DIR)/hid_link.cpp \
			$(SRC_DIR)/deferred.cpp

SRCS_C   := $(SRC_DIR)/vendor/mongoose.c \
            $(SRC_DIR)/vendor/cJSON.c

# Object files
OBJS_CPP := $(SRCS_CPP:%.cpp=$(BUILD_DIR)/%.o)
OBJS_C   := $(SRCS_C:%.c=$(BUILD_DIR)/%.o)
OBJS     := $(OBJS_CPP) $(OBJS_C)

.PHONY: all clean directories test test-upload test-integration test-system test-kvm-api test-monitor test-storage-status test-netboot test-netboot-control test-netboot-toggle test-iscsi test-rescue test-bmc test-bmc-sidecar test-bmc-fans test-bmc-mcp test-bmc-video test-hub-gateway test-release-deploy test-bmc-proxy test-video-health test-video-snapshot test-agent-observation test-memory-findings test-inventory test-audit test-evaluation test-triage test-playbook test-diagnostic-run test-recovery test-routine test-jtag-probe test-pico-hid test-frontend test-scripts test-route-coverage

all: directories $(BUILD_DIR)/$(TARGET_BIN)

directories:
	@mkdir -p $(dir $(OBJS))

$(BUILD_DIR)/$(TARGET_BIN): $(OBJS)
	@echo "Linking $@"
	@$(CXX) $(OBJS) -o $@ $(LDFLAGS) $(LDLIBS)

$(BUILD_DIR)/%.o: %.cpp
	@echo "Compiling $<"
	@mkdir -p $(dir $@)
	@$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(DEPFLAGS) -c $< -o $@

$(BUILD_DIR)/%.o: %.c
	@echo "Compiling $<"
	@mkdir -p $(dir $@)
	@$(CC) $(CPPFLAGS) $(CFLAGS) $(DEPFLAGS) -c $< -o $@

# The upload harness uses the production HTTP parser/handler without Pi devices.
# Its shorter timeout keeps failure-path tests fast; production stays at 30s.
PYTHON ?= python3
STRESS_MIB ?= 0
# Server-backed Python tests default to build/kvm-web-test; point them at the
# binary this invocation built so a custom BUILD_DIR works for every target. An
# inherited KVM_TEST_BINARY is ignored: it could name a stale binary from another
# build. Override it on the command line (make KVM_TEST_BINARY=...) instead.
export KVM_TEST_BINARY := $(abspath $(BUILD_DIR)/kvm-web-test)
UPLOAD_TEST_BIN := $(BUILD_DIR)/tests/upload-server
UPLOAD_LIMIT_TEST_BIN := $(BUILD_DIR)/tests/upload-server-small-limit

UPLOAD_TEST_SOURCES := tests/upload_server.cpp src/upload_handler.cpp src/upload_worker.cpp src/upload_storage.cpp
UPLOAD_TEST_HEADERS := src/upload_handler.hpp src/upload_worker.hpp src/upload_storage.hpp src/vendor/mongoose.h

$(UPLOAD_TEST_BIN): $(UPLOAD_TEST_SOURCES) $(UPLOAD_TEST_HEADERS) $(BUILD_DIR)/src/vendor/mongoose.o Makefile
	@mkdir -p $(dir $@)
	@$(CXX) $(CPPFLAGS) $(CXXFLAGS) -DUPLOAD_TEST_IO -DUPLOAD_IDLE_TIMEOUT_MS=2000 $(UPLOAD_TEST_SOURCES) $(BUILD_DIR)/src/vendor/mongoose.o -o $@ $(LDFLAGS)

$(UPLOAD_LIMIT_TEST_BIN): $(UPLOAD_TEST_SOURCES) $(UPLOAD_TEST_HEADERS) $(BUILD_DIR)/src/vendor/mongoose.o Makefile
	@mkdir -p $(dir $@)
	@$(CXX) $(CPPFLAGS) $(CXXFLAGS) -DUPLOAD_TEST_IO -DUPLOAD_IDLE_TIMEOUT_MS=2000 -DUPLOAD_MAX_FILE_BYTES=4096 $(UPLOAD_TEST_SOURCES) $(BUILD_DIR)/src/vendor/mongoose.o -o $@ $(LDFLAGS)

test-upload: $(UPLOAD_TEST_BIN) $(UPLOAD_LIMIT_TEST_BIN)
	$(PYTHON) tests/test_upload.py --server $(UPLOAD_TEST_BIN) --small-limit-server $(UPLOAD_LIMIT_TEST_BIN) --stress-mib $(STRESS_MIB)
	$(PYTHON) tests/auth_adapter/test_adapter.py

# Real sessions and audit records connected to the streaming upload handler.
INTEGRATION_TEST_BIN := $(BUILD_DIR)/tests/integration-auth
INTEGRATION_TEST_SOURCES := tests/integration_auth/server.cpp src/auth.cpp src/audit.cpp src/deferred.cpp src/upload_handler.cpp src/upload_worker.cpp src/upload_storage.cpp
INTEGRATION_TEST_HEADERS := $(UPLOAD_TEST_HEADERS) src/upload_access.hpp src/auth.hpp src/audit.hpp

$(INTEGRATION_TEST_BIN): $(INTEGRATION_TEST_SOURCES) $(INTEGRATION_TEST_HEADERS) $(BUILD_DIR)/src/vendor/mongoose.o $(BUILD_DIR)/src/vendor/cJSON.o Makefile
	@mkdir -p $(dir $@)
	@$(CXX) $(CPPFLAGS) $(CXXFLAGS) -Wl,--wrap=time $(INTEGRATION_TEST_SOURCES) $(BUILD_DIR)/src/vendor/mongoose.o $(BUILD_DIR)/src/vendor/cJSON.o -o $@ $(LDFLAGS) $(LDLIBS)

test-integration: $(INTEGRATION_TEST_BIN)
	$(PYTHON) tests/integration_auth/test_integration.py --server $(INTEGRATION_TEST_BIN)

# Exercise the actual Linux server with temporary state and mocked GPIO only.
test-system: $(BUILD_DIR)/$(TARGET_BIN)
	$(PYTHON) tests/system/test_server.py --server $(BUILD_DIR)/$(TARGET_BIN)

# Exercise netboot APIs against the full authenticated server with the same
# hardware wrappers used by the standalone netboot branch.
$(BUILD_DIR)/tests/hardware_shim.o: tests/hardware_shim.c
	@mkdir -p $(dir $@)
	$(CC) -Wall -Wextra -O2 $(DEPFLAGS) -c $< -o $@

$(BUILD_DIR)/kvm-web-test: $(OBJS) $(BUILD_DIR)/tests/hardware_shim.o
	$(CXX) $^ -o $@ $(LDFLAGS) $(LDLIBS) -Wl,--wrap=open,--wrap=open64,--wrap=stat64,--wrap=access,--wrap=system,--wrap=ioctl,--wrap=usleep,--wrap=connect,--wrap=fsync

test-netboot: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_netboot_api test_netboot_setup test_boot_asset_server

# USB media, drive passthrough, GPIO pulse order and the input emulator link.
test-kvm-api: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_kvm_api

# Hub monitor: shared alert rules, debouncing, notification formats, and a run against kvm-web.
test-monitor: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_monitor test_grafana_dashboard

test-storage-status:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_storage_status

# The bundle builder and rescue helpers, then the hub-side T9 setup script and the rescue-to-hub data path.
test-rescue:
	$(PYTHON) -m unittest discover -s images/alpine-rescue/tests -v
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_rescue_nfs_test test_rescue_t9_pipeline

test-bmc:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bmc_probe

test-bmc-sidecar:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bmc_sidecar test_bmc_ipmi_sidecar

# Fan control: decisions, hand-back failsafes, IPMI commands and the sidecar API; auto mode end to end
# on a fake X10DRU (Redfish Thermal + X10 IPMI fan commands) and advice from IPMI SDR on a fake X9.
test-bmc-fans:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bmc_fans test_bmc_fans_e2e

# Fan tuning (D4): the rule-based suggestion, /thermal-tuning, the hub's plans, approval, apply, check, revert.
.PHONY: test-thermal-tuning
test: test-thermal-tuning
test-thermal-tuning:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_thermal_tuning test_thermal_experiment

test-bmc-mcp:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bmc_mcp test_bmc_fallbacks test_bmc_vmedia test_x10_aten_web test_kcs_ssdp_inventory test_account_lifecycle test_network_change_plan test_session_change_plan test_time_change_plan test_console_mode_change_plan test_alerting_change_plan test_ip_access_inventory test_cert_chain_probe

test-bmc-video:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bmc_video

test-hub-gateway:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_hub_gateway test_serial_api test_hosted_agent_approvals test_hub_lan_guard test_racks test_console_settings test_fan_labels test_delegation_policy test_delegation_store test_delegation_queue test_delegation_reservations test_node_metrics test_change_review test_telemetry_history

# Role/route coverage: the static matrix diff and its negative controls are platform-independent;
# the runtime probes reuse the hub gateway fixture and need the test binary for kvm-web.
.PHONY: test-route-coverage
test: test-route-coverage
test-route-coverage: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_route_coverage

test-release-deploy:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_release_deploy

# install.sh builds before it stops or replaces anything; uninstall.sh only unlinks /opt/pikvm.
# The units in system/ are checked statically.
.PHONY: test-install-scripts
test: test-install-scripts
test-install-scripts:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_install_scripts test_install_safety test_system_units

test-bmc-proxy: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bmc_proxy

test-netboot-control: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_netboot_control

test-netboot-toggle: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_netboot_toggle_api

# iSCSI LUNs: the root helper against a fake tgtadm, the kvm-web routes that run it,
# and the offline SAN-boot evidence validator.
test-iscsi: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_iscsi_luns test_iscsi_api test_iscsi_sanboot_evidence

test-video-health: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_video_health

test-video-snapshot: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_video_snapshot

# Remote capture mode: who may publish the console video to the hub and who may read it. The checks
# against the bundled MediaMTX skip where bin/mediamtx cannot run (it is built for the Pi).
.PHONY: test-capture-receiver
test: test-capture-receiver
test-capture-receiver:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_capture_receiver test_webcam_audio

test-agent-observation: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_agent_observation

test-memory-findings: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_memtest test_memory_findings test_edac_api test_clock_api

test-audit: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_audit_log

test-inventory: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_inventory_api test_rescue_inventory_import test_rescue_edac_import test_rescue_clock_import test_component_map_api test_component_map_validator

test-evaluation:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_evaluation test_fault_run test_boot_cost

test-triage:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_triage

# Input emulator firmware logic (frame parser, release on silence) on the host.
test-pico-hid:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_pico_hid_protocol

test-jtag-probe:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_jtag_probe

# Repository checks: they read files outside this directory, so a release
# copy, which has only this directory, skips them (and test_required checks
# that the commit hook, with KVM_TEST_REQUIRE=1, fails such skips instead).
.PHONY: test-repo
test: test-repo
test-repo:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_repo_hygiene test_plans_index test_required

.PHONY: test-usb-ncm
test-usb-ncm: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_usb_ncm_probe test_usb_gadget_apply test_usb_gadget_boot_profile test_usb_profile_api

# Under WSL there may be only the Windows node.exe. Without either, a run that
# includes the frontend tests stops here, before the other targets take minutes.
ifeq ($(origin NODE),undefined)
NODE := $(shell command -v node || command -v node.exe)
endif
ifneq ($(filter test test-frontend,$(MAKECMDGOALS)),)
ifeq ($(strip $(NODE)),)
$(error Node.js 18+ is needed for the frontend tests: install node, or pass NODE=/path/to/node)
endif
endif
FRONTEND_TESTS := $(wildcard tests/*.test.cjs tests/frontend/*.test.cjs)
test-frontend:
	"$(NODE)" --test $(FRONTEND_TESTS)

# The download client's sidecar manifest verifies copied inputs and artifacts without compilers.
.PHONY: test-usb-client-manifest
test: test-usb-client-manifest
test-usb-client-manifest:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_usb_client_manifest

# The native disk client's NBD handling, against temporary image files only.
.PHONY: test-usb-client
test: test-usb-client
test-usb-client:
	bash tests/native/run_client.sh

test-scripts:
	@for script in install.sh uninstall.sh scripts/*.sh tests/native/*.sh lab/*.sh; do bash -n "$$script" || exit; done

# A header change rebuilds the objects that include it (DEPFLAGS), in a build folder of its own.
.PHONY: test-build-deps
test: test-build-deps
test-build-deps:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_makefile_deps

test-playbook:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_playbook test_repair_plan

test-diagnostic-run:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_diagnostic_run

test-recovery:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_recovery

# Screen reading (S6): blank-frame checks, reply validation, cache, rate limit, providers, read_screen, routes.
.PHONY: test-screen-read
test: test-screen-read
test-screen-read:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_screen_read test_screen_replay

# The dashboard's screen snapshots (snapshots.py): rate limit, stored-frame fallback, routes, no model call.
.PHONY: test-snapshots
test: test-snapshots
test-snapshots:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_snapshots

# Power supplies and hardware profiles: IPMI and Redfish supply states, expected against detected, the
# profile store, the "info needed" questions, the model's lookup, the /hub/api/hardware routes and ai-status.
.PHONY: test-hardware-profile
test: test-hardware-profile
test-hardware-profile:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_power_supplies test_hardware_profile

# BIOS optimize mode: catalog, fake Redfish BIOS, plans, approval, apply, verify, the /hub/api/bios routes.
.PHONY: test-bios-optimize
test: test-bios-optimize
test-bios-optimize:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_bios_optimize

# The experiment loop: workload/run validation, metric extraction, noise-aware comparison,
# orchestration, no-op variance analysis, and the bench report ingestion endpoint (the latter
# needs the server binary).
.PHONY: test-experiment
test: test-experiment
test-experiment: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_experiment test_experiment_orchestrator test_experiment_report_api test_experiment_variance test_analyze_experiment_variance

# Offline administration planning models (ADM04/05/07-12): isolated previews and validators,
# with no live BMC writes or dispatch authority.
.PHONY: test-adm-plans
test: test-adm-plans
test-adm-plans:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_cert_replacement test_alert_pef_plan test_service_policy_plan test_threshold_review test_media_compat_plan test_reset_scope_plan test_backup_bundle_plan test_maintenance_decisions

# Uplink failover (S5) and NET02 role separation: rules with fake commands plus, as root,
# real traffic between disposable network namespaces.
.PHONY: test-uplink
test-uplink:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_uplink_failover test_network_separation

# The daily routine sweep and its approved event-log clear, unit and end to end on the fake X9.
test-routine:
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_routine

test: test-upload test-integration test-system test-kvm-api test-monitor test-storage-status test-netboot test-netboot-control test-netboot-toggle test-iscsi test-rescue test-bmc test-bmc-sidecar test-bmc-fans test-bmc-mcp test-bmc-video test-hub-gateway test-release-deploy test-bmc-proxy test-video-health test-video-snapshot test-agent-observation test-memory-findings test-inventory test-audit test-evaluation test-triage test-playbook test-diagnostic-run test-recovery test-routine test-jtag-probe test-pico-hid test-usb-ncm test-frontend test-scripts test-uplink

# Rebuild when the shared receive-buffer limits change, and when a header an object
# includes changes (the .d files DEPFLAGS writes; none exist before the first build).
$(OBJS): Makefile
-include $(OBJS:.o=.d) $(BUILD_DIR)/tests/hardware_shim.d

clean:
	@echo "Cleaning build directory..."
	@rm -rf $(BUILD_DIR)

# Thermal camera (S4): frames, PNG encoder, UVC parser, the sidecar with the fake camera through kvm-web
# (roles, snapshots, audit), the monitor's alerts and the agent tool.
.PHONY: test-thermal-camera
test: test-thermal-camera
test-thermal-camera: $(BUILD_DIR)/kvm-web-test
	PYTHONPATH=tests $(PYTHON) -m unittest -v test_thermal_camera
