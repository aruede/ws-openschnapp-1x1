PROJECT_NAME ?= analog_shim
MAGIC_RC := .magicrc

.PHONY: gds

../gds/$(PROJECT_NAME).gds:
	mkdir -p ../gds ../lef
	magic -rcfile $(MAGIC_RC) -noconsole -dnull tcl/update_gds_lef.tcl $(PROJECT_NAME)

gds:  ../gds/$(PROJECT_NAME).gds

cleangds:
	../gds/$(PROJECT_NAME).gds
	../lef/$(PROJECT_NAME).lef

