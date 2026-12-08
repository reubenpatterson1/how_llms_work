"""Builder self-check: a string formatted with the % operator must not hold a literal % that is not a
valid format specifier (HTML/CSS/JS such as '100%'); Python raises at request time. Flagged output gets the one F2 retry."""
import ast

from architect.builder import find_bad_percent_format, validate_generated_code

BAD = (
    'def page(options_html):\n'
    '    return """<html><select>%s</select>\n'
    '<script>el.textContent = data.humidity + \'%\';</script>\n'
    '</html>""" % options_html\n'
)
GOOD = 'def count(n):\n    return "%s items" % n\n'


def test_bad_shape_flagged_with_line():
    binop = next(n for n in ast.walk(ast.parse(BAD)) if isinstance(n, ast.BinOp))
    assert binop.lineno == 2
    assert find_bad_percent_format(BAD) == [2]


def test_good_cases_not_flagged():
    for src in [
        '"%s items" % n',
        '"100%% done %s" % x',
        '"%(a)s and %(b)d" % {"a": 1, "b": 2}',
        "x = 5 % 3",
        's = "a % b"',
        'f"{x}%"',
        '"{}%".format(x)',
        "def f(:",
    ]:
        assert find_bad_percent_format(src) == [], src


def test_bad_cases_flagged():
    assert find_bad_percent_format('"width: 100%;" % ()') == [1]
    assert find_bad_percent_format('"%s: 50%" % v') == [1]


def test_validate_rejects_bad_percent_format():
    msg = validate_generated_code(BAD, "python")
    assert isinstance(msg, str)
    assert "Line " in msg
    assert "__OPTIONS__" in msg
    assert ".replace(" in msg
    assert "placeholder" not in msg.lower()
    assert "TODO" not in msg


def test_validate_accepts_good_module():
    assert validate_generated_code(GOOD, "python") is None
