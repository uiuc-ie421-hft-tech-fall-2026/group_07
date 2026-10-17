# Compiler settings
CXX      := g++
CC       := gcc

# Receive buffers stay small; image uploads are drained to disk on each read.
MG_FLAGS := -DMG_IO_SIZE=65536 -DMG_MAX_RECV_SIZE=262144 -D_FILE_OFFSET_BITS=64

INCLUDES := -I./src -I./src/vendor

CXXFLAGS := -std=c++17 -Wall -O2 $(INCLUDES) $(MG_FLAGS) -Wno-unknown-pragmas
CFLAGS   := -Wall -O2 -I./src/vendor $(MG_FLAGS)
LDFLAGS  := -pthread -lm

# Project details
TARGET_BIN := kvm-web
BUILD_DIR  := build
SRC_DIR    := src

# Source files
SRCS_CPP := $(SRC_DIR)/main.cpp \
			$(SRC_DIR)/kvm_server.cpp \
			$(SRC_DIR)/upload_handler.cpp \
			$(SRC_DIR)/upload_worker.cpp \
			$(SRC_DIR)/upload_storage.cpp

SRCS_C   := $(SRC_DIR)/vendor/mongoose.c \
            $(SRC_DIR)/vendor/cJSON.c

# Object files
OBJS_CPP := $(SRCS_CPP:%.cpp=$(BUILD_DIR)/%.o)
OBJS_C   := $(SRCS_C:%.c=$(BUILD_DIR)/%.o)
OBJS     := $(OBJS_CPP) $(OBJS_C)

.PHONY: all clean directories test-upload

all: directories $(BUILD_DIR)/$(TARGET_BIN)

directories:
	@mkdir -p $(dir $(OBJS))

$(BUILD_DIR)/$(TARGET_BIN): $(OBJS)
	@echo "Linking $@"
	@$(CXX) $(OBJS) -o $@ $(LDFLAGS)

$(BUILD_DIR)/%.o: %.cpp
	@echo "Compiling $<"
	@mkdir -p $(dir $@)
	@$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD_DIR)/%.o: %.c
	@echo "Compiling $<"
	@mkdir -p $(dir $@)
	@$(CC) $(CFLAGS) -c $< -o $@

# The upload harness uses the production HTTP parser/handler without Pi devices.
# Its shorter timeout keeps failure-path tests fast; production stays at 30s.
PYTHON ?= python3
STRESS_MIB ?= 0
UPLOAD_TEST_BIN := $(BUILD_DIR)/tests/upload-server
UPLOAD_LIMIT_TEST_BIN := $(BUILD_DIR)/tests/upload-server-small-limit

UPLOAD_TEST_SOURCES := tests/upload_server.cpp src/upload_handler.cpp src/upload_worker.cpp src/upload_storage.cpp
UPLOAD_TEST_HEADERS := src/upload_handler.hpp src/upload_worker.hpp src/upload_storage.hpp src/vendor/mongoose.h

$(UPLOAD_TEST_BIN): $(UPLOAD_TEST_SOURCES) $(UPLOAD_TEST_HEADERS) $(BUILD_DIR)/src/vendor/mongoose.o Makefile
	@mkdir -p $(dir $@)
	@$(CXX) $(CXXFLAGS) -DUPLOAD_TEST_IO -DUPLOAD_IDLE_TIMEOUT_MS=2000 $(UPLOAD_TEST_SOURCES) $(BUILD_DIR)/src/vendor/mongoose.o -o $@ $(LDFLAGS)

$(UPLOAD_LIMIT_TEST_BIN): $(UPLOAD_TEST_SOURCES) $(UPLOAD_TEST_HEADERS) $(BUILD_DIR)/src/vendor/mongoose.o Makefile
	@mkdir -p $(dir $@)
	@$(CXX) $(CXXFLAGS) -DUPLOAD_TEST_IO -DUPLOAD_IDLE_TIMEOUT_MS=2000 -DUPLOAD_MAX_FILE_BYTES=4096 $(UPLOAD_TEST_SOURCES) $(BUILD_DIR)/src/vendor/mongoose.o -o $@ $(LDFLAGS)

test-upload: $(UPLOAD_TEST_BIN) $(UPLOAD_LIMIT_TEST_BIN)
	$(PYTHON) tests/test_upload.py --server $(UPLOAD_TEST_BIN) --small-limit-server $(UPLOAD_LIMIT_TEST_BIN) --stress-mib $(STRESS_MIB)
	$(PYTHON) tests/auth_adapter/test_adapter.py

# Rebuild when the shared receive-buffer limits or upload interface changes.
$(OBJS): Makefile
$(BUILD_DIR)/src/main.o $(BUILD_DIR)/src/upload_handler.o: src/upload_handler.hpp
$(BUILD_DIR)/src/main.o: src/upload_access.hpp $(wildcard src/auth.hpp src/audit.hpp)
$(BUILD_DIR)/src/main.o $(BUILD_DIR)/src/upload_storage.o: src/upload_storage.hpp
$(BUILD_DIR)/src/upload_handler.o $(BUILD_DIR)/src/upload_worker.o: src/upload_worker.hpp

clean:
	@echo "Cleaning build directory..."
	@rm -rf $(BUILD_DIR)
