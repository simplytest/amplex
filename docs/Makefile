# Minimal-Makefile für die Doku (Sphinx).
# Nutzung (aus `docs/`):   make html      -> _build/html/index.html
SPHINXBUILD ?= ../.venv/bin/sphinx-build
SOURCEDIR   = .
BUILDDIR    = _build

.PHONY: help html clean livehtml

help:
	@echo "make html      HTML nach $(BUILDDIR)/html bauen"
	@echo "make clean     Build-Verzeichnis löschen"
	@echo "make livehtml  Autobuild-Server (sphinx-autobuild, optional)"

html:
	@$(SPHINXBUILD) -b html "$(SOURCEDIR)" "$(BUILDDIR)/html"

clean:
	@rm -rf "$(BUILDDIR)"

livehtml:
	@$(SPHINXBUILD) -M html "$(SOURCEDIR)" "$(BUILDDIR)" -a
