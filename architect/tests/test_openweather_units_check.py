"""Builder self-check: code that calls OpenWeather without a units parameter returns Kelvin and m/s.
Flagged output gets the one F2 retry."""
from architect.builder import _PY_FILE_RULES, find_openweather_without_units, validate_generated_code

BAD = (
    'import requests\n'
    'def w(c, k):\n'
    '    return requests.get("https://api.openweathermap.org/data/2.5/weather", params={"q": c, "appid": k}).json()\n'
)
GOOD = (
    'import requests\n'
    'def w(c, k):\n'
    '    return requests.get("https://api.openweathermap.org/data/2.5/weather", '
    'params={"q": c, "appid": k, "units": "imperial"}).json()\n'
)


def test_missing_units_flagged():
    assert find_openweather_without_units(BAD) is True


def test_good_cases_not_flagged():
    for src in [
        GOOD,
        'import requests\nu = "https://api.openweathermap.org/data/2.5/weather?q=x&appid=y&units=imperial"\n',
        "import requests\nr = requests.get('https://api.openweathermap.org/data/2.5/weather', params={'units': 'metric'})\n",
        "import requests\nr = requests.get('https://api.openweathermap.org/data/2.5/weather', units='metric')\n",
        "x = 1\n",
    ]:
        assert find_openweather_without_units(src) is False, src


def test_validate_generated_code():
    reason = validate_generated_code(BAD, "python")
    assert isinstance(reason, str) and "units" in reason
    assert validate_generated_code(GOOD, "python") is None


def test_prompt_rule_present():
    assert "units=imperial" in _PY_FILE_RULES[-1]
