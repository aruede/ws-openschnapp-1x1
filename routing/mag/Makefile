PROJECT_NAME ?= analog_shim
MAGIC_RC := .magicrc

.PHONY: gds

../gds/$(PROJECT_NAME).gds:
	mkdir -p ../gds ../lef
	magic -rcfile $(MAGIC_RC) -noconsole -dnull tcl/update_gds_lef.tcl $(PROJECT_NAME)

gds:  ../gds/$(PROJECT_NAME).gds

cleangds:
	rm -f ../gds/$(PROJECT_NAME).gds
	rm -f ../lef/$(PROJECT_NAME).lef

