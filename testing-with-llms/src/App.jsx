import { useState, useEffect, useCallback } from "react";
import FunctionalTestViz from "./components/FunctionalTestViz";
import UnitTestExplorer from "./components/UnitTestExplorer";
import HappyPathFallacy from "./components/HappyPathFallacy";
import CheckpointPipeline from "./components/CheckpointPipeline";
import OwnershipModel from "./components/OwnershipModel";
import TestingQuiz from "./components/TestingQuiz";
import weatherAppLive from "./assets/screenshots/weather-app-live.png";

const SLIDES = [
  {
    id: "p5-title",
    type: "text",
    title: "Testing & CI/CD with LLMs",
    subtitle: "Change it, test it, ship it through staging",
    body: "In Part 4 you built and deployed one weather app from a spec. In Part 5 you change that app with an LLM, prove the change with tests you designed, and send it through a pull request into a staging branch, where a merge deploys it. Status, stated plainly: the tests in this part were run locally against a copy of the Part 4 app, with the weather service mocked. The pull request, the workflow, the deploy and the live check have not run yet. They are shown as a design preview, and every such slide is labelled Design preview.",
    keyTakeaway: "Each slide says whether it shows something that ran or a design that has not run yet. Keep that distinction in your own work too.",
  },
  {
    id: "p5-where",
    type: "text",
    title: "Where You Left Off",
    subtitle: "The Part 4 app, live",
    body: "This is the worked example from Part 4 (run 5): one Flask app with a page at / and a JSON route GET /api/weather?city=<name>, deployed to the training namespace. The page shows city, temperature in °F and a description. The server converts OpenWeather's Kelvin reading to °F and returns it as temp_f; the page only adds the °F symbol. Part 5 changes this app.",
    image: weatherAppLive,
    imageCaption: "Worked example from Part 4: the run-5 app live at https://app-bd56da-training.tools.fubotv.net/",
    keyTakeaway: "You are changing code an LLM wrote. Read it before you change it.",
  },
  {
    id: "p5-loop",
    type: "text",
    title: "Design preview: The Loop",
    subtitle: "Change → test → pull request → merge → deploy → verify",
    body: "Part 5 is one loop. Each step below says whether it has run.",
    bullets: [
      { label: "1. Change", desc: "Write a change-spec and let the LLM implement it in a local copy. Ran locally." },
      { label: "2. Test", desc: "Positive and negative tests with the weather service mocked, run with python -m pytest -q. Ran locally." },
      { label: "3. Pull request", desc: "Push a branch and open a pull request into staging; the workflow's test job is the gate. Design preview." },
      { label: "4. Merge", desc: "Merging pushes to staging; the deploy job builds, pushes and applies the new image. Design preview." },
      { label: "5. Verify", desc: "Confirm the cluster runs your commit's image and the live route behaves as specified. Design preview." },
    ],
    keyTakeaway: "Tests gate the merge, the merge triggers the deploy, and verification closes the loop. Skip a step and green stops meaning working.",
  },
  {
    id: "p5-green-not-working",
    type: "text",
    title: "Green Is Not the Same as Working",
    subtitle: "A real case from Part 4",
    body: "In Part 4, run 4, the build, the deploy and the page load all succeeded. The page still showed 12 °F while the API returned 53.11, because the model wrote page JavaScript that converted an already-Fahrenheit value a second time. Nothing failed, so nothing turned red. A pipeline reports only what it was told to check. In Part 5 you decide what it checks: the tests you write gate the merge, and a deploy is not done until the cluster runs the image you pushed and the live route answers as specified.",
    keyTakeaway: "A green check means the checks you wrote passed. Write checks for the behavior you need.",
  },
  {
    id: "p5-happy-path-demo",
    type: "component",
    component: "HappyPathFallacy",
    instructions: "Illustrative: the left column is the kind of suite an LLM tends to write for the units change; the right column adds the cases it tends to skip. Click a red case to see the expected behavior and why it gets missed. The meter counts the scenarios on this slide; it is not a measurement.",
  },
  {
    id: "p5-choose-change",
    type: "text",
    title: "Pick One Change",
    subtitle: "Two change-specs for the same app",
    body: "Path A is a one-line change. Path B changes the API contract and the page together. Both specs were run locally against a copy of the Part 4 app with the weather service mocked: Path A's tests gave 2 passed, Path B's gave 4 passed.",
    code: `Path A: default city (trivial)
  file    src/healthz-handler.py, one line in the page HTML
  change  <input id="city" type="text" value="New York">
      ->  <input id="city" type="text" value="<YOUR_CITY>">
  tests   test_page_prefills_new_default_city   (positive)
          test_empty_city_still_returns_400     (negative)
  local   2 passed

Path B: °F/°C units toggle
  route   GET /api/weather?city=<name>&units=imperial|metric   (default imperial)
  200     {"city", "temp", "units", "description"}   (temp_f removed)
  400     {"error": "units must be imperial or metric"}   (no upstream call)
  server  passes units to OpenWeather; Kelvin-to-°F conversion deleted
  page    "Switch to °C" button refetches; shows data.temp + unit, no math
  tests   metric echoed (positive) · kelvin -> 400 (negative)
          default is imperial · page toggle with no client conversion
  local   4 passed`,
    keyTakeaway: "Path B removes temp_f from the response. A breaking change is fine when the page that reads it changes in the same commit and a test guards both.",
  },
  {
    id: "p5-spec-the-change",
    type: "text",
    title: "Spec the Change Before You Prompt",
    subtitle: "Read the code first, then write the contract",
    body: "Reading the real app before writing the spec turned up two facts that an unread prompt would have missed. First, three files define the same / and /api/weather routes. The app shell registers them in sorted filename order, so src/healthz-handler.py serves both routes despite its name, and src/weather-handler.py and src/root-page-handler.py are shadowed copies that never run. An LLM told to edit weather-handler.py would change dead code. Second, the app's own src/test-suite.py is not collected by pytest (no tests ran, exit code 5), and its tests exercise a stub instead of the app, so no existing test covered the app. The spec therefore names the exact file, the request and response contract, the validation order (city, then units, then the key check), every test name and assertion, and what must not change.",
    keyTakeaway: "The spec is where you, not the LLM, decide the contract. Tests written from the spec check that decision.",
  },
  {
    id: "p5-unit",
    type: "text",
    title: "Unit Test: The Positive and the Negative",
    subtitle: "Run locally · upstream mocked · 4 passed",
    body: "These are two of Path B's four tests, as written and run locally. requests.get is patched, so no test calls OpenWeather and none needs a key; the test fixture sets the key variable to the literal string dummy. The positive test checks the response and exactly what was sent upstream. The negative test sends units=kelvin and checks two things: the 400 with its exact error text, and that nothing was sent upstream.",
    code: `# tests/test_units.py (excerpt: 2 of 4 tests)
from unittest.mock import MagicMock, patch


def _upstream(temp):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"name": "Austin", "main": {"temp": temp}, "weather": [{"description": "clear sky"}]}
    return resp


def test_units_metric_passed_upstream_and_echoed(client):
    with patch("requests.get", return_value=_upstream(21.5)) as mock_get:
        r = client.get("/api/weather?city=Austin&units=metric")
        assert r.status_code == 200
        assert r.get_json() == {"city": "Austin", "temp": 21.5, "units": "metric", "description": "clear sky"}
        assert mock_get.call_count == 1
        assert mock_get.call_args.kwargs["params"]["units"] == "metric"
        assert mock_get.call_args.kwargs["params"]["q"] == "Austin"
        assert mock_get.call_args.kwargs["timeout"] == 5


def test_units_invalid_returns_400(client):
    with patch("requests.get") as mock_get:
        r = client.get("/api/weather?city=Austin&units=kelvin")
        assert r.status_code == 400
        assert r.get_json() == {"error": "units must be imperial or metric"}
        mock_get.assert_not_called()

# Run locally (app dir, venv active), all 4 tests in the file:
$ python -m pytest -q
....                                                                     [100%]
4 passed in 0.01s`,
    keyTakeaway: "A negative test asserts what must NOT happen. assert_not_called() proves bad input never reaches the upstream service.",
  },
  {
    id: "p5-unit-demo",
    type: "component",
    component: "UnitTestExplorer",
    instructions: "Illustrative: the code is the real Path B handler from src/healthz-handler.py. The test lists and their pass marks are simulated, not a real run; the real local run is the 4 tests on the previous slide. Toggle LLM-Generated Tests and Complete Tests, then click Run Tests to compare.",
  },
  {
    id: "p5-functional",
    type: "text",
    title: "Functional Test: What the User Gets",
    subtitle: "Run locally · Flask test client · upstream mocked",
    body: "Functional tests check behavior a user can see, through the app's real routes. The first block is Path B's page test: the toggle exists, the request carries the unit, and the page shows the server's number with no conversion math of its own, which guards against the Part 4 run-4 failure. The second block is a local demo through Flask's test client. The weather service was mocked to return Chicago, clear sky and a fixed temperature, so 21.5 and 71.6 come from mocked inputs, not real Chicago weather. What the demo does show is real: the unit is echoed, the default is imperial, and kelvin is refused with no upstream call.",
    code: `# tests/test_units.py (excerpt)
def test_page_has_units_toggle_and_no_client_side_conversion(client):
    html = client.get("/").get_data(as_text=True)
    assert 'id="units_toggle"' in html
    assert "'&units=' + units" in html
    assert "data.temp +" in html
    assert "°C" in html
    assert "°F" in html
    assert "data.temp_f" not in html
    assert "273.15" not in html
    assert "9/5" not in html
    assert "1.8" not in html

# Run locally, mocked upstream (Flask test client; the mock returned Chicago, clear sky)
?city=Chicago&units=metric 200 {"city": "Chicago", "description": "clear sky", "temp": 21.5, "units": "metric"} upstream_calls=1
?city=Chicago 200 {"city": "Chicago", "description": "clear sky", "temp": 71.6, "units": "imperial"} upstream_calls=1
?city=Chicago&units=kelvin 400 {"error": "units must be imperial or metric"} upstream_calls=0`,
    keyTakeaway: "Mocking makes a test deterministic and key-free. It also means the test proves your code's handling, not the real service. The live check comes after the deploy.",
  },
  {
    id: "p5-functional-demo",
    type: "component",
    component: "FunctionalTestViz",
    instructions: "Illustrative: each requirement from the Path B spec, linked to the real local tests that check it. Click a requirement. Red marks behavior the spec says must not change but no Path B test checks: the upstream 404 and 502 paths.",
  },
  {
    id: "p5-not-running",
    type: "text",
    title: "What Has Not Run Yet",
    subtitle: "Read this before the next slides",
    body: "Everything so far ran on a laptop. The rest of Part 5 is a design preview. No rehearsal repository exists yet, no pull request has been opened, and no merge has triggered a deploy. The blocker is access: the workflow needs an AWS role it can assume from GitHub. The shared role, Github-Actions-OIDC-Policy, cannot be used, because its trust policy is an allowlist of repositories and learner repositories named llm-wx-* are not on it. A dedicated training role has been requested and does not exist yet. Until it does, the next slides show the intended design and what it is meant to do, not what it did. These results would prove the design:",
    bullets: [
      { label: "PR run", desc: "test green, deploy skipped" },
      { label: "Failing PR", desc: "a deliberately failing test turns the check red and deploy never runs" },
      { label: "Merge run", desc: "deploy green, last line deployed=…:<app-name>-<short-sha> matching the merge commit" },
      { label: "Live route", desc: "units=metric echoed with a real temperature; units=kelvin returns 400" },
    ],
    keyTakeaway: "A design that has not run is a hypothesis. Label it as one, and list exactly what would prove it.",
  },
  {
    id: "p5-branch-pr",
    type: "text",
    title: "Design preview: Branch and Pull Request",
    subtitle: "Not run yet: no rehearsal repository exists",
    body: "Intended flow: work on a branch in your own repository, fubotv/llm-wx-<your-login>, and open a pull request into staging. The pull request triggers the workflow's test job, which installs requirements.txt plus pytest and runs python -m pytest -q, the same command you ran locally. The deploy job is skipped on pull requests. If a test fails, the check goes red. Branch protection on staging, with the test check required, turns 'should not merge' into 'cannot merge'.",
    code: `git switch -c path-b-units
git add src/healthz-handler.py tests/conftest.py tests/test_units.py
git commit -m "Path B: °F/°C units toggle"
git push -u origin path-b-units
gh pr create --base staging --title "Path B: units toggle" --body "Path B change-spec, 4 tests"`,
    keyTakeaway: "The pull request is the gate: tests run before anything reaches staging.",
  },
  {
    id: "p5-workflow",
    type: "text",
    title: "Design preview: The Workflow File",
    subtitle: "Intended design, not yet run · .github/workflows/deploy.yml",
    body: "One self-contained workflow in your own repository. On a pull request into staging it runs only the test job. On a push to staging (a merge) it runs test, then deploy. Deploy signs in to AWS through OIDC, logs in to ECR, builds and pushes the image tagged <app-name>-<short-sha>, applies deploy/app.yaml (the Part 4 Application manifest with __APP_NAME__, __IMAGE__ and __HOST__ placeholders), waits for the operator to move the Deployment to that image, and fails unless the deployed image equals the pushed one. <TRAINING_ROLE_ARN> is a literal placeholder because the role does not exist yet. The workflow never reads or writes the OpenWeather key: the manifest only references your app's own Secret by name, as in Part 4. Prerequisites that do not exist for learners yet: a repository named llm-wx-<github-login> (lowercase) and its Secret <repo-name>-openweather in the training namespace.",
    code: `# .github/workflows/deploy.yml  (INTENDED DESIGN: has not run yet)
name: deploy
on:
  pull_request: { branches: [staging] }   # PR gate: test job only
  push: { branches: [staging] }           # merge: test, then deploy
permissions: { contents: read }
env: { AWS_REGION: us-east-1, EKS_CLUSTER: vat-development-blue, NAMESPACE: training }
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - { uses: actions/setup-python@v5, with: { python-version: "3.12" } }
      - run: pip install -r requirements.txt pytest
      - run: python -m pytest -q
  deploy:
    needs: test
    if: github.event_name == 'push' && github.ref == 'refs/heads/staging'
    concurrency:
      group: deploy-staging
      cancel-in-progress: false
    permissions:
      id-token: write
      contents: read
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: aws-actions/configure-aws-credentials@v4   # OIDC: no stored keys
        with: { role-to-assume: \${{ vars.TRAINING_ROLE_ARN }}, aws-region: \${{ env.AWS_REGION }} }
      - { id: ecr, uses: aws-actions/amazon-ecr-login@v2 }
      - name: Build and push image
        run: |
          APP=$(echo "\${{ github.event.repository.name }}" | tr '[:upper:]' '[:lower:]')
          IMAGE="\${{ steps.ecr.outputs.registry }}/architect-builds/app:$APP-\${GITHUB_SHA::7}"
          echo "APP=$APP" >> "$GITHUB_ENV"; echo "IMAGE=$IMAGE" >> "$GITHUB_ENV"
          docker buildx build --platform linux/amd64 -t "$IMAGE" --push .
      - name: Apply app manifest
        run: |
          aws eks update-kubeconfig --name "$EKS_CLUSTER" --region "$AWS_REGION"
          sed -e "s|__APP_NAME__|$APP|g" -e "s|__IMAGE__|$IMAGE|g" -e "s|__HOST__|$APP-training.tools.fubotv.net|g" deploy/app.yaml | kubectl apply -f -
      - name: Wait for operator, then assert deployed image
        run: |
          GET='{.spec.template.spec.containers[0].image}'
          for i in $(seq 1 36); do
            CUR=$(kubectl get deployment "$APP" -n "$NAMESPACE" -o jsonpath="$GET" || true)
            echo "attempt $i: deployment image=\${CUR:-<none>}"; [ "$CUR" = "$IMAGE" ] && break; sleep 5
          done
          kubectl rollout status "deployment/$APP" -n "$NAMESPACE" --timeout=180s
          DEPLOYED=$(kubectl get deployment "$APP" -n "$NAMESPACE" -o jsonpath="$GET")
          echo "deployed=$DEPLOYED"; [ "$DEPLOYED" = "$IMAGE" ]`,
    keyTakeaway: "The if: condition keeps a pull request from deploying. needs: test keeps a failing commit from deploying.",
  },
  {
    id: "p5-oidc",
    type: "text",
    title: "Design preview: OIDC and the Training Role",
    subtitle: "Not run yet: the role is requested, not created",
    body: "permissions: id-token: write lets the job ask GitHub for a short-lived signed token that names the repository and the branch or pull request. configure-aws-credentials hands that token to AWS, which returns temporary credentials for the role only if the role's trust policy accepts that repository. No AWS access key is stored in the repository, its secrets or the workflow, so there is nothing long-lived to leak. Why a dedicated role: the shared Github-Actions-OIDC-Policy trusts an allowlist of repositories that excludes llm-wx-*, and widening it would hand every learner repository whatever that shared role is allowed to do. The training role is scoped to this course:",
    bullets: [
      { label: "Trusts", desc: "repo:fubotv/llm-wx-*:ref:refs/heads/staging (learner repositories, staging branch only)" },
      { label: "Caveat", desc: "Caveat: the role does not exist yet, and this is the intended design, not an enforced one. A trust pattern ending in :* would accept tokens from any branch and from pull-request runs, and the if: on the deploy job is a convention the learner can edit. The request to the platform team narrows trust to repo:fubotv/llm-wx-*:ref:refs/heads/staging with aud sts.amazonaws.com. The training namespace is shared, so one learner's workflow could overwrite another learner's app; that limit is accepted for the class." },
      { label: "May push", desc: "images to the ECR repository architect-builds/app" },
      { label: "May change", desc: "resources in the EKS namespace training, and nowhere else" },
      { label: "Status", desc: "requested, not created; the workflow shows <TRAINING_ROLE_ARN> until it exists" },
    ],
    keyTakeaway: "Short-lived credentials plus a narrow role: a mistake in a learner repository is intended to reach one ECR repository and one namespace, nothing more.",
  },
  {
    id: "p5-checkpoint-demo",
    type: "component",
    component: "CheckpointPipeline",
    instructions: "Illustrative: a simulated run of the intended staging workflow (design preview, not a real log). Pick a failure point and click Run Pipeline to see which stages get blocked. Test is the gate on both pull requests and merges; the other four stages run only after a merge.",
  },
  {
    id: "p5-merge-run",
    type: "text",
    title: "Design preview: What the Merge Run Should Do",
    subtitle: "Not run yet: no merge has triggered a deploy",
    body: "When the pull request merges, the push to staging starts the workflow again. The test job runs first, on the merged code. If it passes, the deploy job runs these steps in order, and any failure stops the run before the next step:",
    bullets: [
      { label: "OIDC sign-in", desc: "assume <TRAINING_ROLE_ARN> with the job's token" },
      { label: "ECR login", desc: "short-lived registry login from the same credentials" },
      { label: "Build & push", desc: "image architect-builds/app:<app-name>-<short-sha>" },
      { label: "Apply", desc: "render deploy/app.yaml and kubectl apply it into namespace training" },
      { label: "Wait & assert", desc: "poll until the Deployment's image is the pushed tag, wait for the rollout, then fail if deployed differs from pushed" },
    ],
    keyTakeaway: "Intended success signal: the run's last line reads deployed=…:<app-name>-<short-sha>, with your merge commit's short SHA.",
  },
  {
    id: "p5-verify",
    type: "text",
    title: "Design preview: Verify the Live Change",
    subtitle: "Live check not run yet · the output below ran locally, mocked upstream",
    body: "Two checks, both intended for after the merge run. First, the image: the deployed tag must end in your merge commit's short SHA, and the workflow prints it as deployed=. Second, the behavior: call the live route with units=metric and with units=kelvin and compare the answers with the contract. The output at the bottom is the same requests made locally through Flask's test client with the weather service mocked; the live answers should have the same shape and status codes, with real temperatures. Then open the page, press Switch to °C, and check that the page shows the API's number with the right symbol. None of this needs a key.",
    code: `# Intended live check (design preview: not run yet)
git fetch origin && git rev-parse --short=7 origin/staging    # your merge commit
# the deploy run's last line should read deployed=...:<app-name>-<that sha>
curl -s "https://<app-name>-training.tools.fubotv.net/api/weather?city=Chicago&units=metric"
curl -s "https://<app-name>-training.tools.fubotv.net/api/weather?city=Chicago&units=kelvin"

# Run locally, mocked upstream (Flask test client, not the live app)
?city=Chicago&units=metric 200 {"city": "Chicago", "description": "clear sky", "temp": 21.5, "units": "metric"} upstream_calls=1
?city=Chicago 200 {"city": "Chicago", "description": "clear sky", "temp": 71.6, "units": "imperial"} upstream_calls=1
?city=Chicago&units=kelvin 400 {"error": "units must be imperial or metric"} upstream_calls=0`,
    keyTakeaway: "Verify the version, then the behavior. A 200 from /healthz proves only that a pod is up.",
  },
  {
    id: "p5-stale",
    type: "text",
    title: "Design preview: Why Green Can Still Be Stale",
    subtitle: "The operator gap",
    body: "On this platform you do not apply a Deployment directly. You apply a fubo Application resource, and an operator in the cluster turns it into a Deployment shortly afterwards. A workflow that runs kubectl rollout status straight after the apply can watch the old Deployment, report success and finish while the cluster still runs the previous image; on a first deploy it can find no Deployment at all. That is why the intended workflow first polls until the Deployment's image equals the tag it just pushed, then waits for the rollout, then compares deployed with pushed one last time and fails on any difference. This is a design response to a known risk of operator-driven deploys. It has not been exercised in a real run yet.",
    keyTakeaway: "Assert the thing you care about, the running image, not a proxy for it such as a finished rollout.",
  },
  {
    id: "p5-ownership-demo",
    type: "component",
    component: "OwnershipModel",
    instructions: "Map the grid to this loop. You own your repository: the code, the tests, deploy.yml and the app manifest. The platform team owns the cluster, the training namespace and the training IAM role. In the Deployment row, set Developer to R and Platform to C (you run the deploy; they own what it runs on and with), then load a scenario to compare.",
  },
  {
    id: "p5-lab",
    type: "text",
    title: "Design preview: The Lab",
    subtitle: "Opens when the training role exists",
    body: "Not open yet: the lab needs the training role, which has not been created. When it opens, the lab is the full loop on your own app. Your checklist:",
    bullets: [
      { label: "1. Pick", desc: "Path A (default city) or Path B (units toggle)" },
      { label: "2. Spec", desc: "Name the file, the contract, the tests and what must not change" },
      { label: "3. Implement", desc: "Have your LLM make the change in a local copy, then review the diff" },
      { label: "4. Test", desc: "python -m pytest -q passes, including one negative test, with requests.get mocked" },
      { label: "5. Pull request", desc: "Open a pull request into staging and confirm the test check is green" },
      { label: "6. Merge", desc: "Merge and watch the deploy job end with deployed=…:<app-name>-<short-sha>" },
      { label: "7. Verify", desc: "Match the tag to your merge commit, then curl the live route and check the page" },
      { label: "Never", desc: "Paste a key into a prompt, a file or a commit. Nothing in this loop needs one." },
    ],
    keyTakeaway: "You are done when the live app shows your change and the deployed tag matches your commit, not when a check turns green.",
  },
  {
    id: "p5-takeaways",
    type: "text",
    title: "Key Takeaways",
    bullets: [
      { label: "Read, then spec", desc: "The file that serves the route was healthz-handler.py. Specs come from the code as it is." },
      { label: "Test the negative", desc: "kelvin returns 400 and nothing goes upstream. Prove what must not happen." },
      { label: "Mock, then go live", desc: "Mocks make tests fast and key-free; they do not prove the real service. Check live after the deploy." },
      { label: "PR gates, merge deploys", desc: "Tests run on the pull request; In the intended workflow, only a push to staging deploys, and only after tests pass." },
      { label: "No stored keys", desc: "In the intended workflow, OIDC gives the workflow short-lived credentials for a narrow, namespace-scoped role." },
      { label: "Assert the image", desc: "Done means the cluster runs your commit's tag and the route behaves as specified." },
      { label: "Label what ran", desc: "Run locally or design preview: never present a design as a result." },
    ],
  },
  {
    id: "quiz-intro",
    type: "text",
    title: "Engineering Professional Assessment",
    subtitle: "15 Questions · 3 Sections · Certificate on Completion",
    body: "Each question tests a concept from this part: testing an LLM-made change with positive and negative tests and a mocked upstream, the staging workflow that gates and deploys it, and how to verify and own the result. No question asks you to recall a live run result, because the live loop has not run yet.",
    keyTakeaway: "Pass threshold: 11 / 15 (73%). A personalised certificate is generated on completion regardless of outcome.",
  },
  {
    id: "quiz",
    type: "component",
    component: "TestingQuiz",
    instructions: "Answer all 15 questions across 3 sections. Select an answer, then click Reveal to see the explanation before advancing.",
  },
  {
    id: "p5-end",
    type: "text",
    title: "Course Complete",
    subtitle: "From how LLMs work to a change you can ship",
    body: "You have finished the course. Part 5 ran its tests for real on a local copy of the Part 4 app and showed the staging loop as a design preview. When the training role exists, the lab opens and the same loop runs on your own app: change, test, pull request, merge, deploy, verify.",
    keyTakeaway: "Trust the checks you designed, verify what actually runs, and say plainly what has and has not been proven.",
  },
];

const C = {
  bg: "#0B1120",
  surface: "#131B2E",
  border: "#1E293B",
  text: "#E2E8F0",
  textDim: "#94A3B8",
  accent: "#3B82F6",
  accentGlow: "rgba(59,130,246,0.15)",
  green: "#22C55E",
  greenGlow: "rgba(34,197,94,0.15)",
};

function TextSlide({ slide }) {
  const hasImage = !!slide.image;
  return (
    <div style={{
      maxWidth: hasImage ? 1200 : 900, margin: "0 auto", padding: "48px 40px",
      display: hasImage ? "grid" : "block",
      gridTemplateColumns: hasImage ? "1fr 1fr" : undefined,
      gap: hasImage ? 40 : undefined,
      alignItems: "start",
    }}>
      <div>
        <h1 style={{ fontSize: hasImage ? 34 : 42, fontWeight: 700, color: C.text, marginBottom: 12,
          fontFamily: "'IBM Plex Sans', sans-serif" }}>
          {slide.title}
        </h1>
        {slide.subtitle && (
          <p style={{ fontSize: hasImage ? 17 : 20, color: C.accent, marginBottom: 24,
            fontFamily: "'IBM Plex Sans', sans-serif" }}>
            {slide.subtitle}
          </p>
        )}
        {slide.body && (
          <p style={{ fontSize: hasImage ? 15 : 18, lineHeight: 1.7, color: C.textDim, marginBottom: 24,
            fontFamily: "'IBM Plex Sans', sans-serif" }}>
            {slide.body}
          </p>
        )}
        {slide.code && (
          <pre data-testid="slide-code" style={{ fontFamily: "'IBM Plex Mono', monospace", fontSize: 13, lineHeight: 1.5, color: C.text, background: C.surface, border: `1px solid ${C.border}`, borderRadius: 8, padding: "16px 20px", margin: "0 0 24px 0", whiteSpace: "pre", overflowX: "auto" }}>{slide.code}</pre>
        )}
        {slide.bullets && (
          <ul style={{ listStyle: "none", padding: 0, margin: "0 0 24px 0" }}>
            {slide.bullets.map((b, i) => (
              <li key={i} style={{ display: "flex", gap: 12, marginBottom: 16, alignItems: "baseline" }}>
                <span style={{ color: C.accent, fontWeight: 700, fontSize: 16, minWidth: 180,
                  fontFamily: "'IBM Plex Mono', monospace" }}>
                  {b.label}
                </span>
                <span style={{ color: C.textDim, fontSize: 16, lineHeight: 1.5,
                  fontFamily: "'IBM Plex Sans', sans-serif" }}>
                  {b.desc}
                </span>
              </li>
            ))}
          </ul>
        )}
        {slide.keyTakeaway && (
          <div style={{ background: C.accentGlow, border: `1px solid ${C.accent}33`,
            borderRadius: 8, padding: "16px 20px", marginTop: 16 }}>
            <p style={{ fontSize: 14, color: C.accent, margin: 0, lineHeight: 1.6,
              fontFamily: "'IBM Plex Sans', sans-serif" }}>
              <strong>Key Takeaway:</strong> {slide.keyTakeaway}
            </p>
          </div>
        )}
        {slide.nextModuleUrl && (
          <button onClick={() => window.open(slide.nextModuleUrl, '_blank')}
            style={{
              marginTop: 24, padding: "14px 32px", borderRadius: 8,
              border: `2px solid ${C.accent}`, background: C.accentGlow,
              color: C.accent, fontSize: 16, fontWeight: 600,
              cursor: "pointer", fontFamily: "'IBM Plex Sans', sans-serif",
            }}>
            Launch Next Module →
          </button>
        )}
      </div>
      {hasImage && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{
            borderRadius: 12, overflow: "hidden",
            border: `1px solid ${C.border}`,
            boxShadow: "0 8px 32px rgba(0,0,0,0.4)",
          }}>
            <img src={slide.image} alt={slide.imageCaption || ""}
              style={{ width: "100%", display: "block" }} />
          </div>
          {slide.imageCaption && (
            <p style={{ fontSize: 12, color: C.textDim, textAlign: "center", margin: 0,
              fontFamily: "'IBM Plex Sans', sans-serif", fontStyle: "italic" }}>
              {slide.imageCaption}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

const COMPONENT_MAP = {
  FunctionalTestViz,
  UnitTestExplorer,
  HappyPathFallacy,
  CheckpointPipeline,
  OwnershipModel,
  TestingQuiz,
};

function ComponentSlide({ slide }) {
  const Comp = COMPONENT_MAP[slide.component];
  if (!Comp) return <div style={{ color: "red" }}>Component not found: {slide.component}</div>;
  return (
    <div style={{ position: "relative", width: "100%", height: "100%" }}>
      {slide.instructions && (
        <div style={{
          position: "sticky", top: 0, zIndex: 20, background: `${C.surface}ee`,
          borderBottom: `1px solid ${C.border}`, padding: "8px 20px",
          backdropFilter: "blur(8px)",
        }}>
          <p style={{ margin: 0, fontSize: 13, color: C.textDim,
            fontFamily: "'IBM Plex Sans', sans-serif" }}>
            {slide.instructions}
          </p>
        </div>
      )}
      <Comp />
    </div>
  );
}

function markPartComplete() {
  try {
    const raw = localStorage.getItem('llm_course_progress')
    const progress = raw ? JSON.parse(raw) : {}
    progress.__v = 2
    progress.part5 = true
    localStorage.setItem('llm_course_progress', JSON.stringify(progress))
  } catch {
    // ignore storage errors (private mode, etc.)
  }
}

export default function App() {
  const [idx, setIdx] = useState(0);
  const slide = SLIDES[idx];

  const go = useCallback((dir) => {
    setIdx((i) => {
      const next = Math.max(0, Math.min(SLIDES.length - 1, i + dir))
      if (next === SLIDES.length - 1 && i !== next) {
        markPartComplete()
        window.__LLM_AT_LAST_SLIDE__ = true
      }
      return next
    });
  }, []);

  useEffect(() => {
    const handler = (e) => {
      const t = e.composedPath ? e.composedPath()[0] : e.target;
      if (e.target && e.target.closest && e.target.closest("#llm-ask-host") && !(t && t.dataset && t.dataset.ask === "open")) return;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") go(1);
      if (e.key === "ArrowLeft" || e.key === "ArrowUp") go(-1);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [go]);

  // Ask the instructor: keep this hook, the key guard below and the loader in index.html through the deck rewrite.
  useEffect(() => {
    const info = { id: SLIDES[idx].id, index: idx, total: SLIDES.length };
    window.__LLM_SLIDE__ = info;
    window.dispatchEvent(new CustomEvent('llm:slide-change', { detail: info }));
  }, [idx]);

  useEffect(() => {
    const onGoto = (e) => {
      const i = SLIDES.findIndex((s) => s.id === (e.detail && e.detail.id));
      if (i >= 0) setIdx(i);
    };
    window.addEventListener('llm:goto-slide', onGoto);
    return () => window.removeEventListener('llm:goto-slide', onGoto);
  }, []);

  useEffect(() => {
    const isLastSlide = idx === SLIDES.length - 1;
    window.__LLM_AT_LAST_SLIDE__ = isLastSlide;
    if (isLastSlide) {
      window.__LLM_MODULE_LAST_SLIDE__ = true;
      markPartComplete();
    }
  }, [idx]);

  return (
    <div style={{ minHeight: "100vh", background: C.bg, color: C.text, display: "flex",
      flexDirection: "column", fontFamily: "'IBM Plex Sans', sans-serif" }}>
      <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet" />

      <div style={{ flex: 1, overflow: "auto" }}>
        {slide.type === "text" ? <TextSlide slide={slide} /> : <ComponentSlide slide={slide} />}
      </div>

      <div style={{
        display: "flex", alignItems: "center", justifyContent: "center", gap: 16,
        padding: "12px 20px", borderTop: `1px solid ${C.border}`, background: C.surface,
      }}>
        <button onClick={() => go(-1)} disabled={idx === 0}
          style={{
            background: "none", border: `1px solid ${C.border}`, color: idx === 0 ? C.textDim : C.text,
            padding: "6px 16px", borderRadius: 6, cursor: idx === 0 ? "default" : "pointer",
            fontFamily: "'IBM Plex Sans', sans-serif", fontSize: 13,
          }}>
          Previous
        </button>
        <div style={{ display: "flex", gap: 6 }}>
          {SLIDES.map((s, i) => (
            <div key={s.id} onClick={() => setIdx(i)}
              style={{
                width: 8, height: 8, borderRadius: "50%", cursor: "pointer",
                background: i === idx ? C.accent : s.type === "component" ? C.accent + "66" : C.border,
                transition: "background 0.2s",
              }}
            />
          ))}
        </div>
        <button onClick={() => go(1)} disabled={idx === SLIDES.length - 1}
          style={{
            background: "none", border: `1px solid ${C.border}`,
            color: idx === SLIDES.length - 1 ? C.textDim : C.text,
            padding: "6px 16px", borderRadius: 6,
            cursor: idx === SLIDES.length - 1 ? "default" : "pointer",
            fontFamily: "'IBM Plex Sans', sans-serif", fontSize: 13,
          }}>
          Next
        </button>
        <span style={{ fontSize: 12, color: C.textDim, marginLeft: 8 }}>
          {idx + 1} / {SLIDES.length}
        </span>
      </div>
    </div>
  );
}
