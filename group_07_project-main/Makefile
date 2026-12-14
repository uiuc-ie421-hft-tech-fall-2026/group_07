# Compiler settings
CXX      := g++
CC       := gcc

MG_FLAGS := -DMG_IO_SIZE=65536 -DMG_MAX_RECV_SIZE=1073741824 -DMG_MAX_HTTP_SIZE=1073741824

INCLUDES := -I./src -I./src/vendor

CXXFLAGS := -std=c++17 -Wall -O2 $(INCLUDES) $(MG_FLAGS) -Wno-unknown-pragmas -MMD -MP
# 64KB chunks for faster uploads
CFLAGS   := -Wall -O2 -I./src/vendor -DMG_IO_SIZE=65536 -DMG_MAX_RECV_SIZE=10737418240  -DMG_MAX_HTTP_SIZE=10737418240 -MMD -MP
LDFLAGS  := -pthread -lm

# Project details
TARGET_BIN := kvm-web
BUILD_DIR  := build
SRC_DIR    := src

# Source files
SRCS_CPP := $(SRC_DIR)/main.cpp \
			$(SRC_DIR)/kvm_server.cpp \
			$(SRC_DIR)/netboot.cpp

SRCS_C   := $(SRC_DIR)/vendor/mongoose.c \
            $(SRC_DIR)/vendor/cJSON.c

# Object files
OBJS_CPP := $(SRCS_CPP:%.cpp=$(BUILD_DIR)/%.o)
OBJS_C   := $(SRCS_C:%.c=$(BUILD_DIR)/%.o)
OBJS     := $(OBJS_CPP) $(OBJS_C)
CLIENT_OBJS := $(BUILD_DIR)/client/clientside_usb.o \
	$(BUILD_DIR)/client/vendor/mongoose.o $(BUILD_DIR)/client/vendor/cJSON.o

.DEFAULT_GOAL := all
-include $(OBJS:.o=.d) $(CLIENT_OBJS:.o=.d)

.PHONY: all clean directories test test-compile test-api test-native test-frontend test-scripts

PYTHON ?= python3
NODE ?= node
export KVM_TEST_BINARY ?= $(abspath $(BUILD_DIR)/kvm-web-test)
TEST_WRAPS := -Wl,--wrap=open,--wrap=system,--wrap=ioctl,--wrap=usleep

all: directories $(BUILD_DIR)/$(TARGET_BIN)

directories:
	@mkdir -p $(dir $(OBJS))

$(BUILD_DIR)/$(TARGET_BIN): $(OBJS)
	@echo "Linking $@"
	@$(CXX) $(OBJS) -o $@ $(LDFLAGS)

$(BUILD_DIR)/%.o: %.cpp
	@mkdir -p $(dir $@)
	@echo "Compiling $<"
	@$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD_DIR)/%.o: %.c
	@mkdir -p $(dir $@)
	@echo "Compiling $<"
	@$(CC) $(CFLAGS) -c $< -o $@

clean:
	@echo "Cleaning build directory..."
	@rm -rf $(BUILD_DIR)

# Use the production objects, replacing only Linux hardware side effects.
$(BUILD_DIR)/tests/hardware_shim.o: tests/hardware_shim.c
	@mkdir -p $(dir $@)
	$(CC) -Wall -Wextra -O2 -c $< -o $@

$(BUILD_DIR)/kvm-web-test: $(OBJS) $(BUILD_DIR)/tests/hardware_shim.o
	$(CXX) $^ -o $@ $(LDFLAGS) $(TEST_WRAPS)

$(BUILD_DIR)/client/clientside_usb.o: client/clientside_usb.cpp
	@mkdir -p $(dir $@)
	$(CXX) -std=c++17 -Wall -O2 -MMD -MP -Iclient -c $< -o $@

$(BUILD_DIR)/client/vendor/%.o: client/vendor/%.c
	@mkdir -p $(dir $@)
	$(CC) -Wall -O2 -MMD -MP -Iclient/vendor -c $< -o $@

$(BUILD_DIR)/usb_client: $(CLIENT_OBJS)
	$(CXX) $^ -o $@ $(LDFLAGS)

test: test-compile test-native test-api test-frontend test-scripts

test-compile: all $(BUILD_DIR)/usb_client

test-api: $(BUILD_DIR)/kvm-web-test
	$(PYTHON) -m unittest discover -s tests -v

test-native: all
	CC="$(CC)" CXX="$(CXX)" bash tests/native/run.sh
	CC="$(CC)" CXX="$(CXX)" bash tests/native/run_client.sh

test-frontend:
	"$(NODE)" --test tests/frontend/*.test.cjs

test-scripts:
	@for script in install.sh uninstall.sh scripts/*.sh tests/native/*.sh; do bash -n "$$script" || exit; done
