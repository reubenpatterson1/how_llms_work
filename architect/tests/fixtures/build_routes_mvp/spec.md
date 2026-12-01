# Dense Architecture Specification
# Density Score: 0.500

## Purpose
# Resolution: 60.0%

- simple weather web app for a training demo
- user picks one of 10 major cities from a dropdown
- PoC scope — success = working demo, formal metrics at MVP
- sees the current temperature, conditions, humidity and wind

## Data Model
# Resolution: 76.7%

- PoC scope — basic relationships, normalize at MVP
- PoC scope — cardinality deferred to MVP
- PoC scope — default indexes only, optimize at MVP

## API
# Resolution: 50.0%

- /healthz endpoint
- PoC scope — no versioning needed
- PoC scope — defer real-time to MVP unless core to concept

## Tech Stack
# Resolution: 60.0%

- Python
- Secret env var: OPENWEATHER_API_KEY (read the credential from this environment variable; never hard-code it)
- Flask
- No database

## Auth
# Resolution: 50.0%

- no login

## Deployment
# Resolution: 30.0%

- should run on one container

## Implementation Rules

- Every architectural decision MUST trace to a constraint above
