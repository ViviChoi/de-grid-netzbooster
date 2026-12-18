PYTHON ?= .venv/bin/python
UV ?= PATH="/opt/homebrew/bin:$$PATH" uv

.PHONY: install smoke test all app check-app-env

install:
	$(UV) venv --allow-existing .venv --python /opt/homebrew/bin/python3.11
	$(UV) pip install --python $(PYTHON) -r requirements-pipeline.txt -e .

smoke:
	$(PYTHON) -m de_grid.smoke_check

test:
	$(PYTHON) -m pytest -v

all:
	$(PYTHON) -m de_grid.pipeline

app:
	.venv/bin/streamlit run app/Home.py

check-app-env:
	$(PYTHON) -c "import pathlib, re; reqs = pathlib.Path('requirements.txt').read_text().splitlines(); pkgs = [re.split(r'[=<>~!]', r.strip())[0].lower() for r in reqs if r.strip() and not r.strip().startswith('#')]; forbidden = {'simbench','pypsa','pandapower','highspy','scipy','pytest'}; bad = set(pkgs) & forbidden; assert not bad, f'Forbidden deps in requirements.txt: {bad}'; print('requirements.txt clean:', pkgs)"
