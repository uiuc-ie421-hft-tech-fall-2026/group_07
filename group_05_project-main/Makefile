# Compiler settings
CXX      := g++
CC       := gcc

MG_FLAGS := -DMG_IO_SIZE=65536 -DMG_MAX_RECV_SIZE=1073741824 -DMG_MAX_HTTP_SIZE=1073741824

INCLUDES := -I./src -I./src/vendor

CXXFLAGS := -std=c++17 -Wall -O2 $(INCLUDES) $(MG_FLAGS) -Wno-unknown-pragmas
# 64KB chunks for faster uploads
CFLAGS   := -Wall -O2 -I./src/vendor -DMG_IO_SIZE=65536 -DMG_MAX_RECV_SIZE=10737418240  -DMG_MAX_HTTP_SIZE=10737418240 
LDFLAGS  := -pthread -lm -largon2

# Project details
TARGET_BIN := kvm-web
BUILD_DIR  := build
SRC_DIR    := src

# Source files
SRCS_CPP := $(SRC_DIR)/main.cpp \
			$(SRC_DIR)/kvm_server.cpp \
			$(SRC_DIR)/auth.cpp \
			$(SRC_DIR)/audit.cpp \
			$(SRC_DIR)/gpio.cpp

SRCS_C   := $(SRC_DIR)/vendor/mongoose.c \
            $(SRC_DIR)/vendor/cJSON.c

# Object files
OBJS_CPP := $(SRCS_CPP:%.cpp=$(BUILD_DIR)/%.o)
OBJS_C   := $(SRCS_C:%.c=$(BUILD_DIR)/%.o)
OBJS     := $(OBJS_CPP) $(OBJS_C)

.PHONY: all clean directories

all: directories $(BUILD_DIR)/$(TARGET_BIN)

directories:
	@mkdir -p $(dir $(OBJS))

$(BUILD_DIR)/$(TARGET_BIN): $(OBJS)
	@echo "Linking $@"
	@$(CXX) $(OBJS) -o $@ $(LDFLAGS)

$(BUILD_DIR)/%.o: %.cpp
	@echo "Compiling $<"
	@$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD_DIR)/%.o: %.c
	@echo "Compiling $<"
	@$(CC) $(CFLAGS) -c $< -o $@

clean:
	@echo "Cleaning build directory..."
	@rm -rf $(BUILD_DIR)