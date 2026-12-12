ALU_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
export PLATFORM = ihp-sg13g2
export DESIGN_NAME = tt_um_alu_dgarciag44
export DESIGN_NICKNAME = alu
export VERILOG_FILES = $(ALU_DIR)/tt_um_alu_dgarciag44.v $(ALU_DIR)/../corrected/alu_core.v $(ALU_DIR)/../corrected/cla4.v $(ALU_DIR)/../corrected/cla8.v
export SDC_FILE = $(ALU_DIR)/../alu.sdc
export PDN_TCL = $(ALU_DIR)/../pdn.tcl
export DIE_AREA = 0 0 202.08 154.98
export CORE_AREA = 2.88 3.78 199.20 151.20
export PLACE_DENSITY = 0.60
export MAX_ROUTING_LAYER = Metal5
export USE_FILL = 1

export ABC_AREA = 1
export PLACE_DENSITY = 0.50
