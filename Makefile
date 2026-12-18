PYTHON ?= .venv/bin/python
BOOTSTRAP_PYTHON ?= $(shell command -v python3.11 || echo /opt/homebrew/bin/python3.11)
UV ?= $(shell command -v uv || echo /opt/homebrew/bin/uv)

.PHONY: install smoke test all app check-app-env

install:
	"$(UV)" venv --allow-existing .venv --python "$(BOOTSTRAP_PYTHON)"
	"$(UV)" pip install --python "$(PYTHON)" -r requirements-pipeline.txt -e .

smoke:
	"$(PYTHON)" -m de_grid.smoke_check

test:
	"$(PYTHON)" -m pytest -v

all:
	"$(PYTHON)" -m de_grid.pipeline

app:
	"$(PYTHON)" -m streamlit run app/Home.py

check-app-env:
	"$(PYTHON)" -c "import pathlib, re; allowed = {'streamlit', 'pandas', 'pyarrow', 'plotly', 'numpy'}; pkgs = []; [pkgs.append(re.split(r'[=<>~!;\[\s@]', line, maxsplit=1)[0].lower()) for raw in pathlib.Path('requirements.txt').read_text().splitlines() for line in (raw.split('#', 1)[0].strip(),) if line and (not line.startswith('-') or (_ for _ in ()).throw(AssertionError(f'Disallowed pip directive in requirements.txt: {line}')))]; extra = set(pkgs) - allowed; assert pkgs, 'requirements.txt is empty'; assert not extra, f'Unexpected deps in requirements.txt: {extra}'; print('requirements.txt clean:', pkgs)"
