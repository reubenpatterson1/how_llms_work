const log = document.getElementById("log");
const buildBtn = document.getElementById("image-build");
const pushBtn = document.getElementById("image-push");
const applyBtn = document.getElementById("apply");
const liveLink = document.getElementById("live-link");

// Prominent URL card (top of page) — wire copy button + provide setUrlState helper
const urlLabel = document.getElementById("target-url-label");
const urlLink = document.getElementById("target-url-link");
const urlCopy = document.getElementById("target-url-copy");
if (urlCopy && urlLink) {
  urlCopy.addEventListener("click", async () => {
    await navigator.clipboard.writeText(urlLink.href);
    urlCopy.textContent = "Copied ✓";
    setTimeout(() => { urlCopy.textContent = "Copy"; }, 1500);
  });
}
function setUrlState(state) {
  if (!urlLabel || !urlLink) return;
  switch (state) {
    case "deploying":
      urlLabel.textContent = "Deploying to";
      urlLabel.style.color = "#fbbf24";
      urlLink.style.color = "#fbbf24";
      break;
    case "live":
      urlLabel.textContent = "✓ Live at";
      urlLabel.style.color = "#22c55e";
      urlLink.style.color = "#22c55e";
      break;
    default:
      urlLabel.textContent = "Will deploy to";
      urlLabel.style.color = "";
      urlLink.style.color = "";
  }
}

function append(line) {
  log.textContent += line + "\n";
  log.scrollTop = log.scrollHeight;
}

// Custom-template upload: re-render auto-fields onto the user's template, then load into Monaco
const templateFile = document.getElementById("template-file");
const templateStatus = document.getElementById("template-status");
const templateMeta = document.getElementById("template-meta");
const resetTemplateBtn = document.getElementById("reset-template");

if (templateFile) {
  templateFile.addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const text = await f.text();
    append(`> render custom template: ${f.name} (${(text.length/1024).toFixed(1)}k chars)`);
    const r = await fetch(`${window.PFX || ""}/deploy/render`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({run_id: window.RUN_ID, template_text: text}),
    });
    const body = await r.json();
    if (!r.ok) {
      append(`ERROR: ${body.error}`);
      return;
    }
    if (window.EDITOR) window.EDITOR.setValue(body.yaml);
    if (templateStatus) {
      templateStatus.textContent = "custom";
      templateStatus.style.color = "#fbbf24";
    }
    if (templateMeta) templateMeta.textContent = `Loaded ${f.name} — auto-fields rendered for this run.`;
  });
}
if (resetTemplateBtn) {
  resetTemplateBtn.addEventListener("click", () => {
    if (templateFile) templateFile.value = "";
    if (window.EDITOR && window.DEFAULT_RENDERED_YAML) window.EDITOR.setValue(window.DEFAULT_RENDERED_YAML);
    if (templateStatus) {
      templateStatus.textContent = "default";
      templateStatus.style.color = "";
    }
    if (templateMeta) templateMeta.textContent = "Using built-in fubo Application template";
  });
}

// Use the server-rendered ECR image tag (full registry/repo:tag format)
// e.g. 650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:<run_short>
// The repo is shared across all builds; the <run_short> tag is what makes it unique.
const imageTag = window.IMAGE_TAG;
if (!imageTag) {
  append("ERROR: window.IMAGE_TAG not set — server rendered the deploy page without an image. Reload?");
}

function setBtnState(btn, state, label) {
  // state: 'idle' | 'running' | 'done' | 'error'
  btn.disabled = state === "running" || state === "done";
  btn.textContent = label;
  btn.dataset.state = state;
  // visual hint
  btn.style.opacity = state === "done" ? "0.7" : "";
}

// Image build and push run as server-side jobs: POST starts the job (202 {job_id}),
// then GET /deploy/job/<id> is polled. A single long request would outlive the 60s
// proxy idle timeout. Resolves to {ok: true, output} or {ok: false, error}.
const JOB_POLL_MS = 2000;
const JOB_LIMIT_MS = 20 * 60 * 1000;
const JOB_HEARTBEAT_MS = 30000;

async function runJob(path, payload) {
  const pfx = window.PFX || "";
  let r;
  try {
    r = await fetch(`${pfx}${path}`, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
  } catch (e) {
    return {ok: false, error: `could not reach the server (${e.message || e})`};
  }
  let body = {};
  try { body = await r.json(); } catch (_) { body = {}; }
  if (!r.ok) return {ok: false, error: body.error || `HTTP ${r.status}`};
  if (!body.job_id) return {ok: true, direct: body};
  const jobUrl = `${pfx}/deploy/job/${encodeURIComponent(body.job_id)}`;
  const started = Date.now();
  let lastBeat = started;
  while (true) {
    await new Promise(res => setTimeout(res, JOB_POLL_MS));
    const now = Date.now();
    if (now - started >= JOB_LIMIT_MS) {
      return {ok: false, error: "timed out waiting for the server"};
    }
    if (now - lastBeat >= JOB_HEARTBEAT_MS) {
      append("still working…");
      lastBeat = now;
    }
    let jr;
    let job;
    try {
      jr = await fetch(jobUrl, {cache: "no-store"});
      if (jr.status === 404) {
        return {ok: false, error: "the server restarted; click retry"};
      }
      if (jr.status === 401 || jr.status === 403) {
        return {ok: false, error: "your session expired; reload the page and sign in again"};
      }
      if (!jr.ok) continue;  // proxy hiccup (502/504): keep polling until the limit
      job = await jr.json();
    } catch (_) {
      continue;  // network blip or non-JSON body: keep polling until the limit
    }
    if (job.state === "done") return {ok: true, output: job.output || ""};
    if (job.state === "error") return {ok: false, error: job.error || "unknown error"};
  }
}

buildBtn.addEventListener("click", async () => {
  setBtnState(buildBtn, "running", "1. Building image…");
  append(`> docker build --platform linux/amd64 -t ${imageTag} <workspace>`);
  const res = await runJob("/deploy/image-build", {run_id: window.RUN_ID, image: imageTag});
  if (res.ok) {
    append((res.output || "").trim() || "(image built)");
    setBtnState(buildBtn, "done", "✓ 1. Image built");
    setBtnState(pushBtn, "idle", "2. Push to ECR");
  } else {
    append(`ERROR: ${res.error}`);
    setBtnState(buildBtn, "error", "1. Build Image (retry)");
  }
});

pushBtn.addEventListener("click", async () => {
  setBtnState(pushBtn, "running", "2. Pushing to ECR…");
  append(`> docker push ${imageTag}`);
  const res = await runJob("/deploy/image-push", {image: imageTag});
  if (res.ok) {
    append((res.output || "").trim() || "(pushed)");
    setBtnState(pushBtn, "done", "✓ 2. Pushed to ECR");
    setBtnState(applyBtn, "idle", "3. Apply");
  } else {
    append(`ERROR: ${res.error}`);
    setBtnState(pushBtn, "error", "2. Push to ECR (retry)");
  }
});

applyBtn.addEventListener("click", async () => {
  setBtnState(applyBtn, "running", "3. Applying + polling ingress…");
  const yamlText = window.EDITOR.getValue();
  const hostMatch = yamlText.match(/host:\s*(\S+)/);
  const pathMatch = yamlText.match(/healthcheck:\s*\n\s*path:\s*(\S+)/);
  const host = hostMatch ? hostMatch[1] : window.HOST;
  const healthcheck_path = pathMatch ? pathMatch[1] : "/";
  // Update prominent URL card to reflect the host the user is actually deploying to
  // (may differ from the page-load default if they edited metadata.name)
  if (urlLink) {
    urlLink.href = `https://${host}/`;
    urlLink.textContent = `https://${host}/`;
  }
  setUrlState("deploying");
  append(`> kubectl apply -f <rendered.yaml>`);
  const res = await runJob("/deploy/apply", {yaml: yamlText, host, healthcheck_path});
  if (!res.ok) {
    append(`ERROR: ${res.error}`);
    setBtnState(applyBtn, "error", "3. Apply (retry)");
    setUrlState("idle");
    if (String(res.error || "").includes("did not become ready")) showSecretPanel(yamlText);
    return;
  }
  if (res.direct && res.direct.kubectl_missing) {
    const body = res.direct;
    append("kubectl not available on the agent host — apply from a machine with cluster auth.");
    showApplyHandoff(body);
    setBtnState(applyBtn, "done", "3. See manual-apply panel ↓");
    return;
  }
  const body = res.output;
  append((body.applied || "").trim() || "(applied)");
  append(`Ingress ready after ${body.ingress_ready_after_s.toFixed(1)}s`);
  liveLink.innerHTML = `Live at <a href="${body.url}" target="_blank">${body.url}</a>`;
  if (typeof body.dns_note === "string") append(body.dns_note);
  setUrlState("live");
  setBtnState(applyBtn, "done", "✓ 3. Live");
  showSecretPanel(yamlText);
});

function secretRefsFromYaml(yamlText) {
  const allRefs = [...yamlText.matchAll(/secretKeyRef:\s*\n\s*name:\s*(\S+)\s*\n\s*key:\s*(\S+)/g)];
  const refs = allRefs.filter(([, secret, key]) =>
    /^[A-Za-z_][A-Za-z0-9_]*$/.test(key) && /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/.test(secret));
  return {refs, skipped: allRefs.length - refs.length};
}

function showSecretPanel(yamlText) {
  const {refs} = secretRefsFromYaml(yamlText);
  if (refs.length === 0) return;
  const nameRe = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
  const metaMatch = yamlText.match(/metadata:\s*\n((?:[ \t]+\S.*\n?)*)/);
  const metaBlock = metaMatch ? metaMatch[1] : "";
  const unquote = (v) => v.replace(/^["']|["']$/g, "");
  const nameMatch = metaBlock.match(/^[ \t]+name:\s*(\S+)/m);
  const nsMatch = metaBlock.match(/^[ \t]+namespace:\s*(\S+)/m);
  let appName = nameMatch ? unquote(nameMatch[1]) : "";
  let ns = nsMatch ? unquote(nsMatch[1]) : "training";
  if (!nameRe.test(ns)) ns = "training";
  if (!nameRe.test(appName)) appName = "";
  const lines = [];
  for (const [, secret, key] of refs) {
    lines.push(`printf "${key} value: "; read -rs ${key}; echo`);
    lines.push(`printf '%s' "$${key}" | AWS_PROFILE=fubo-tools kubectl --context vat-dev -n ${ns} create secret generic ${secret} --from-file=${key}=/dev/stdin --dry-run=client -o yaml | AWS_PROFILE=fubo-tools kubectl --context vat-dev -n ${ns} apply -f -`);
    lines.push(`unset ${key}`);
  }
  if (appName) {
    lines.push(`AWS_PROFILE=fubo-tools kubectl --context vat-dev -n ${ns} rollout restart deployment/${appName}`);
  }
  const cmd = lines.join("\n");
  let panel = document.getElementById("secret-panel");
  if (!panel) {
    panel = document.createElement("div");
    panel.id = "secret-panel";
    panel.style.cssText = "margin-top: 1rem; padding: 1rem; background: #1e293b; border: 1px solid #38bdf8; border-radius: 8px;";
    log.parentNode.insertBefore(panel, log.nextSibling);
  }
  panel.innerHTML = `
    <h3 style="margin: 0 0 .5rem; font-size: .9rem; color: #38bdf8;">Set the API key</h3>
    <p style="font-size: .8rem; color: #cbd5e1; margin-bottom: .75rem;">The app reads its API key from a Kubernetes Secret. Create it from your laptop (the key is typed hidden and never goes through the course server). You need the VPN and a current \`aws sso login --profile fubo-tools\`. Paste ONE line at a time. Running it again replaces the Secret, so a typo is fixable. Until the Secret exists and the app restarts, the app reports the key as not set.</p>
    <textarea id="secret-panel-cmd" readonly style="width: 100%; height: ${lines.length * 1.4 + 1.5}rem; font-family: 'IBM Plex Mono', monospace; font-size: .75rem; background: #020617; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; padding: .75rem; resize: vertical;"></textarea>
    <button id="copy-secret-panel-cmd" class="btn btn-ghost" style="font-size: .8rem; margin: .25rem 0 0;">Copy command</button>
  `;
  document.getElementById("secret-panel-cmd").value = cmd;
  document.getElementById("copy-secret-panel-cmd").onclick = async () => {
    await navigator.clipboard.writeText(cmd);
    document.getElementById("copy-secret-panel-cmd").textContent = "Copied ✓";
    setTimeout(() => { document.getElementById("copy-secret-panel-cmd").textContent = "Copy command"; }, 1500);
  };
}

function showApplyHandoff(body) {
  let panel = document.getElementById("manual-apply-panel");
  if (!panel) {
    panel = document.createElement("div");
    panel.id = "manual-apply-panel";
    panel.style.cssText = "margin-top: 1rem; padding: 1rem; background: #1e293b; border: 1px solid #fbbf24; border-radius: 8px;";
    log.parentNode.insertBefore(panel, log.nextSibling);
  }
  const yamlText = body.yaml || "";
  const {refs, skipped} = secretRefsFromYaml(yamlText);
  const skippedNote = skipped > 0
    ? `<p style="font-size: .8rem; color: #fbbf24;">Skipped an invalid secret reference in the YAML</p>` : "";
  const secretLines = [];
  for (const [, secret, key] of refs) {
    secretLines.push(`stty -echo; printf "${key} value: "; read -r ${key}; stty echo; echo; export ${key}; echo "len=\${#${key}}"`);
    secretLines.push(`AWS_PROFILE=fubo-tools kubectl --context vat-dev -n training create secret generic ${secret} --from-literal=${key}="$${key}"`);
  }
  const secretCmd = secretLines.join("\n");
  const secretBlock = refs.length > 0 ? `
    <p style="font-size: .8rem; color: #cbd5e1; margin-bottom: .25rem;">First, in the same shell, set each secret value and create its Kubernetes Secret (the value is typed hidden and never shown):</p>
    <textarea id="secret-cmd" readonly style="width: 100%; height: ${secretLines.length * 1.4 + 1.5}rem; font-family: 'IBM Plex Mono', monospace; font-size: .75rem; background: #020617; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; padding: .75rem; resize: vertical;"></textarea>
    <button id="copy-secret-cmd" class="btn btn-ghost" style="font-size: .8rem; margin: .25rem 0 .75rem;">Copy command</button>` : "";
  panel.innerHTML = `
    <h3 style="margin: 0 0 .5rem; font-size: .9rem; color: #fbbf24;">Manual apply needed</h3>
    <p style="font-size: .8rem; color: #cbd5e1; margin-bottom: .75rem;">
      Run these on your laptop, in order, in the same shell (AWS_PROFILE=fubo-tools and context vat-dev are set explicitly in each command, so your default kubeconfig context does not matter).
    </p>${skippedNote}${secretBlock}
    <textarea id="apply-cmd" readonly style="width: 100%; height: 14rem; font-family: 'IBM Plex Mono', monospace; font-size: .75rem; background: #020617; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; padding: .75rem; resize: vertical;"></textarea>
    <div style="margin-top: .5rem; display: flex; gap: .5rem; align-items: center;">
      <button id="copy-apply-cmd" class="btn btn-ghost" style="font-size: .8rem;">Copy command</button>
      <button id="poll-ingress-btn" class="btn btn-primary" style="font-size: .8rem;">I've applied — poll ingress</button>
      <span id="poll-status" style="font-size: .75rem; color: #94a3b8;"></span>
    </div>
    <textarea id="verify-cmd" readonly style="width: 100%; height: 2.5rem; margin-top: .75rem; font-family: 'IBM Plex Mono', monospace; font-size: .75rem; background: #020617; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; padding: .5rem .75rem; resize: vertical;"></textarea>
    <p style="font-size: .8rem; color: #cbd5e1; margin-top: .25rem;">HTTPS only: http:// returns a 404 from the shared load balancer.</p>
  `;
  const hostMatch = yamlText.match(/^\s*host:\s*(\S+)/m);
  const appHost = hostMatch ? hostMatch[1] : "<app-name>";
  if (refs.length > 0) {
    document.getElementById("secret-cmd").value = secretCmd;
    document.getElementById("copy-secret-cmd").onclick = async () => {
      await navigator.clipboard.writeText(secretCmd);
      document.getElementById("copy-secret-cmd").textContent = "Copied ✓";
      setTimeout(() => { document.getElementById("copy-secret-cmd").textContent = "Copy command"; }, 1500);
    };
  }
  document.getElementById("verify-cmd").value = `curl -sS https://${appHost}/healthz`;
  const cmd = `cat <<'EOF' | AWS_PROFILE=fubo-tools kubectl --context vat-dev apply -f -\n${body.yaml}EOF`;
  document.getElementById("apply-cmd").value = cmd;
  document.getElementById("copy-apply-cmd").onclick = async () => {
    await navigator.clipboard.writeText(cmd);
    document.getElementById("copy-apply-cmd").textContent = "Copied ✓";
    setTimeout(() => { document.getElementById("copy-apply-cmd").textContent = "Copy command"; }, 1500);
  };
  document.getElementById("poll-ingress-btn").onclick = async () => {
    const st = document.getElementById("poll-status");
    st.textContent = "polling…";
    const start = Date.now();
    const url = `https://${body.host}${body.healthcheck_path}`;
    while (Date.now() - start < 120000) {
      try {
        const r = await fetch(url, { mode: "no-cors", cache: "no-store" });
        // no-cors gives an opaque response; if fetch resolves, the host responded
        st.textContent = `responsive after ${((Date.now() - start) / 1000).toFixed(1)}s`;
        liveLink.innerHTML = `Live at <a href="${body.url}" target="_blank">${body.url}</a>`;
        if (urlLink) {
          urlLink.href = body.url;
          urlLink.textContent = body.url;
        }
        setUrlState("live");
        setBtnState(applyBtn, "done", "✓ 3. Live");
        return;
      } catch (_) {
        st.textContent = `still waiting (${((Date.now() - start) / 1000).toFixed(0)}s)…`;
      }
      await new Promise(r => setTimeout(r, 5000));
    }
    st.textContent = "timeout — check ingress / DNS";
  };
}

// ---- Publish to GitHub ----
document.getElementById("legacy-deploy").addEventListener("toggle", () => { window.EDITOR && window.EDITOR.layout(); });

function publishCommands(app, email) {
  return [
    "git clone https://github.com/fubotv/Ops_Training_Repo.git",
    "cd Ops_Training_Repo",
    `git config user.email "${email}"`,
    'git config user.name "Your Name"',
    `git switch -c add-${app}`,
    `unzip ~/Downloads/publish-${app}.zip -d .`,
    `git add apps/${app}`,
    `git commit -m "Add ${app}"`,
    `git push -u origin add-${app}`,
  ].join("\n");
}

(() => {
  const loginEl = document.getElementById("publish-login");
  const emailEl = document.getElementById("publish-email");
  const downloadBtn = document.getElementById("publish-download");
  const errorEl = document.getElementById("publish-error");
  const stepsEl = document.getElementById("publish-steps");
  const commandsEl = document.getElementById("publish-commands");
  const copyBtn = document.getElementById("publish-copy");

  downloadBtn.addEventListener("click", async () => {
    const github_login = loginEl.value.trim().toLowerCase();
    const email = emailEl.value.trim().toLowerCase();
    errorEl.textContent = "";
    downloadBtn.disabled = true;
    try {
      const r = await fetch(`${window.PFX || ""}/deploy/publish`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({run_id: window.RUN_ID, github_login, email}),
      });
      if (!r.ok) {
        let body = {};
        try { body = await r.json(); } catch (e) { body = {}; }
        errorEl.textContent = body.error || `HTTP ${r.status}`;
        return;
      }
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `publish-${window.PUBLISH_NAME}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      commandsEl.value = publishCommands(window.PUBLISH_NAME, email);
      stepsEl.hidden = false;
    } catch (e) {
      errorEl.textContent = "could not reach the server";
    } finally {
      downloadBtn.disabled = false;
    }
  });

  copyBtn.addEventListener("click", async () => {
    await navigator.clipboard.writeText(commandsEl.value);
    copyBtn.textContent = "Copied";
    setTimeout(() => { copyBtn.textContent = "Copy"; }, 1500);
  });
})();
