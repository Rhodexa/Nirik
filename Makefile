EXT_DIR := $(HOME)/.config/blender/5.2/extensions/user_default

.PHONY: test link unlink

test:            ## the growing math, no Blender
	python3 -m pytest tests -q

link:            ## make Nirik appear in Blender's add-ons (then tick it in Preferences)
	mkdir -p $(EXT_DIR)
	ln -sfn $(CURDIR)/nirik $(EXT_DIR)/nirik

unlink:
	rm -f $(EXT_DIR)/nirik
