"""The HTML placeholder attribute on a text box is dropped before the stub check; the check itself
still rejects the word everywhere else."""
import textwrap

import pytest

from architect.builder import strip_html_placeholder_attrs, validate_generated_code, run_build

PY_PKG = textwrap.dedent("""
    metadata:
      name: retry-app
      max_parallelism: 1
    spec:
      tech_stack:
        - "Python 3.12"
    dag:
      thing-service:
        type: service
        wave: 0
        constraints: []
        prompt: "p"
""")


class _ScriptedOllama:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        return self.outputs.pop(0)


def _run(tmp_path, ollama):
    pkg = tmp_path / "pkg.yaml"
    pkg.write_text(PY_PKG)
    ws = tmp_path / "ws"
    ws.mkdir()
    events = []
    run_build(package_path=str(pkg), workspace=str(ws), ollama=ollama,
              emit=lambda e, p: events.append((e, p)))
    return ws, events


@pytest.mark.parametrize("before, after", [
    ('<input name="city" placeholder="Enter city">', '<input name="city">'),
    ("<input name='city' placeholder='Enter city'>", "<input name='city'>"),
    ('<input placeholder="Enter city" name="city">', '<input name="city">'),
    ('<input name=\\"city\\" placeholder=\\"Enter city\\">', '<input name=\\"city\\">'),
    ('<textarea rows="3" placeholder="Notes"></textarea>', '<textarea rows="3"></textarea>'),
    ('<INPUT NAME="city" PLACEHOLDER="City">', '<INPUT NAME="city">'),
    ('<input\n  name="city"\n  placeholder="Enter city"\n>', '<input\n  name="city"\n>'),
    ('<input name="a" placeholder="A"><input name="b" placeholder="B">', '<input name="a"><input name="b">'),
    ('<input name="city" placeholder="{hint}">', '<input name="city">'),
])
def test_strips_attribute(before, after):
    assert strip_html_placeholder_attrs(before) == after


@pytest.mark.parametrize("text", [
    '# a placeholder function\nx = 1\n',
    'placeholder = "x"\n',
    'el.placeholder = "City";',
    '<div>placeholder</div>',
    '<input name="city" value="Boston">',
    'import os\n',
])
def test_leaves_other_text_alone(text):
    assert strip_html_placeholder_attrs(text) == text


def test_stub_check_still_rejects_the_word():
    reason = validate_generated_code('# a placeholder function\nx = 1\n', 'python')
    assert reason is not None
    assert "placeholder" in reason


def test_build_accepts_a_page_with_an_input_hint(tmp_path):
    ollama = _ScriptedOllama(['import os\nPAGE = \'<input name="city" placeholder="Enter city">\'\n'])
    ws, events = _run(tmp_path, ollama)
    assert len(ollama.prompts) == 1
    done = [p for e, p in events if e == "build:component:done"]
    assert len(done) == 1
    assert done[0]["attempts"] == 1
    assert [p for e, p in events if e == "build:component:error"] == []
    text = (ws / done[0]["file_path"]).read_text()
    assert '<input name="city">' in text
    assert "placeholder" not in text
