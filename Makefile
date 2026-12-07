.PHONY: dev web web-watch test lint fmt check docs docs-watch sheet deb image version facts outdated upgrade t2s t2s-deb t2s-test

# t2s, the Go client: the platforms it is built for (Go's names; darwin is macOS), each a
# file of its own in dist/.
T2S_TARGETS = linux/amd64 linux/arm64 darwin/amd64 darwin/arm64 windows/amd64 windows/arm64

dev:            ## run the server with the current build of the UI
	TEXAS2STEP_CLIENTS_FILE=texas2step-clients.db uv run texas2step serve --host 127.0.0.1 --port 8080

web:            ## typecheck and bundle the TypeScript UI into src/texas2step/static
	cd web && npm ci && npm run check

web-watch:      ## rebuild the UI on change (unminified, with source maps)
	cd web && npm run watch

# pytest on 8 workers. Tests that use the same fixed ports share an xdist_group, and they
# run one at a time (tests/conftest.py).
test:
	uv run pytest -n 8 --dist loadgroup

lint:
	uv run ruff check src tests scripts packaging deploy hatch_build.py
	uv run ruff format --check src tests scripts packaging deploy hatch_build.py
	uv run ty check src tests scripts packaging deploy hatch_build.py
	cd web && npx tsc --noEmit

fmt:
	uv run ruff format src tests scripts packaging deploy hatch_build.py
	uv run ruff check --fix src tests scripts packaging deploy hatch_build.py

check: lint test t2s-test

docs:           ## render every .md file into the static site in html/
	uv run python scripts/build_docs.py

docs-watch:     ## re-render html/ whenever a .md file changes
	uv run python scripts/build_docs.py --watch

sheet:          ## print the one-page sheet on US Letter and A4 (docs/at-a-glance*.pdf) with Playwright's Chromium
	uv run --with playwright python scripts/build_sheet.py

deb:            ## build dist/texas2step-<version>-1-amd64.deb and dist/texas2step-setup (Ubuntu 26.04)
	packaging/build-deb.sh

outdated:       ## list what has a newer stable release: Python, packages, modules, pins, tools
	uv run python scripts/upgrade.py --check

upgrade:        ## move every component to its newest stable release, then rebuild the UI
	uv run python scripts/upgrade.py
	uv sync
	$(MAKE) web

# The image takes every file in src/ that .dockerignore doesn't list, even one git
# ignores, so the build stops first when git doesn't track one. The --exclude patterns
# are .dockerignore's own: keep the two in step.
image:          ## build the container image texas2step:<version> for this machine (docs/container.md)
	@untracked=$$(git ls-files --others --exclude='__pycache__/' --exclude='*.py[cod]' \
	    --exclude='*.db' --exclude='*.db-shm' --exclude='*.db-wal' src) || exit 1; \
	if [ -n "$$untracked" ]; then \
	    printf 'error: git does not track these files, and the image would take them:\n%s\n' \
	        "$$untracked" >&2; \
	    echo "Commit, move or delete them, then build again." >&2; \
	    exit 1; \
	fi
	@v=$$($(MAKE) -s version); docker build -t texas2step:$$v --build-arg VERSION=$$v .

version:        ## print the version; it is set only in src/texas2step/__init__.py
	@sed -n 's/^__version__ = "\(.*\)"$$/\1/p' src/texas2step/__init__.py

facts:          ## print the release notes' Versions and Lines of code, after make deb and make t2s
	@uv run python scripts/release_facts.py

t2s:            ## build t2s for Linux, macOS and Windows into dist/: t2s-linux-amd64, t2s-macos-arm64, ...
	@v=$$($(MAKE) -s version); cd t2s && for target in $(T2S_TARGETS); do \
	    os=$${target%/*}; arch=$${target#*/}; name=$$os; ext=; \
	    [ $$os = darwin ] && name=macos; [ $$os = windows ] && ext=.exe; \
	    echo "t2s $$v for $$name/$$arch"; \
	    CGO_ENABLED=0 GOOS=$$os GOARCH=$$arch go build -trimpath \
	        -ldflags "-s -w -X main.version=$$v" -o ../dist/t2s-$$name-$$arch$$ext . || exit 1; \
	done

t2s-deb:        ## build the t2s package from make t2s's files: dist/t2s_<version>-1_amd64.deb and _arm64.deb
	packaging/build-t2s-deb.sh

t2s-test:       ## gofmt, go vet (Linux, macOS and Windows) and go test for t2s
	@cd t2s && test -z "$$(gofmt -l .)" || { echo "gofmt would change:"; gofmt -l .; exit 1; }
	cd t2s && go vet ./... && GOOS=darwin go vet ./... && GOOS=windows go vet ./...
	cd t2s && go test ./...
