# Read the product and board makefiles without an Android build, to catch syntax errors and missing files.
# Run from the source tree: make -f lint_product.mk INFINITI_AVB_KEY=any-existing-file
# It also needs the kernel folder that apply.py makes, or INFINITI_KERNEL_DIR=another-one.
# SPDX-License-Identifier: Apache-2.0
TARGET_COPY_OUT_VENDOR := vendor
TARGET_COPY_OUT_ODM := odm
TARGET_COPY_OUT_PRODUCT := product
TARGET_COPY_OUT_SYSTEM_EXT := system_ext
TARGET_COPY_OUT_VENDOR_DLKM := vendor_dlkm
TARGET_COPY_OUT_VENDOR_RAMDISK := vendor_ramdisk
TARGET_COPY_OUT_RECOVERY := recovery
SRC_TARGET_DIR := build/make/target
TARGET_BUILD_VARIANT := user
OUT_DIR := out
PLATFORM_SECURITY_PATCH_TIMESTAMP := 1
inherit-product = $(eval QUEUE += $(strip $(1)))
inherit-product-if-exists = $(if $(wildcard $(strip $(1))),$(call inherit-product,$(1)))
soong_config_set = $(eval SC += $(strip $(strip $(1))).$(strip $(2))=$(strip $(3)))
soong_config_set_bool = $(soong_config_set)
soong_config_append = $(soong_config_set)
my-dir = $(LOCAL_PATH)
is-board-platform-in-list = $(filter $(TARGET_BOARD_PLATFORM),$(strip $(1)))
load = $(eval LOCAL_PATH := $(patsubst %/,%,$(dir $(1))))$(if $(wildcard $(1)),$(eval include $(1)),$(info NOT FOUND $(1)))
step = $(if $(QUEUE),$(eval NEXT := $(firstword $(QUEUE)))$(eval QUEUE := $(wordlist 2,999,$(QUEUE)))$(call load,$(NEXT))$(eval PRODUCT_SOONG_NAMESPACES := $(PRODUCT_SOONG_NAMESPACES))$(eval PRODUCT_COPY_FILES := $(PRODUCT_COPY_FILES))$(call step))
QUEUE := device/oneplus/infiniti/device.mk
$(call step)
PRODUCT_SOONG_NAMESPACES := $(PRODUCT_SOONG_NAMESPACES)
include device/oneplus/infiniti/BoardConfig.mk
$(foreach v,$(sort $(filter PRODUCT_% BOARD_% AB_% TARGET_% DEVICE_% ODM_% SC BUILD_%,$(.VARIABLES))),$(if $(filter-out PRODUCT_COPY_FILES PRODUCT_PACKAGES %LOAD %_MODULES,$(v)),$(info $(v)=$($(v)))))
$(foreach p,$(PRODUCT_PACKAGES),$(info PKG $(p)))
$(foreach p,$(PRODUCT_COPY_FILES),$(info COPY $(p)))
all: ; @:
