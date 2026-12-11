EXT_DIR := $(HOME)/.config/blender/5.2/extensions/user_default

.PHONY: test link unlink try

test:            ## the growing math, no Blender
	python3 -m pytest tests -q

link:            ## make Nirik appear in Blender's add-ons (then tick it in Preferences)
	mkdir -p $(EXT_DIR)
	ln -sfn $(CURDIR)/nirik $(EXT_DIR)/nirik

unlink:
	rm -f $(EXT_DIR)/nirik

try:             ## a fresh copy of Libre's mane with generated layers, plus before/after renders
	mkdir -p try
	cp ../Bronyversary/libre_heart/mane/mane.blend try/mane_live.blend
	blender -b try/mane_live.blend --python devtools/try_mane.py -- try
