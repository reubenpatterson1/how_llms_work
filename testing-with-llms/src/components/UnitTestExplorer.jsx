import React, { useState, useCallback } from "react";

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
  red: "#EF4444",
  yellow: "#EAB308",
  orange: "#F97316",
};

const font = "'IBM Plex Sans', system-ui, sans-serif";
const mono = "'IBM Plex Mono', 'Fira Code', monospace";

const codeLines = [
  { tokens: [{ text: "@bp.get", color: C.yellow }, { text: "(", color: C.textDim }, { text: "'/api/weather'", color: C.green }, { text: ")", color: C.textDim }] },
  { tokens: [{ text: "def ", color: C.accent }, { text: "get_weather", color: C.yellow }, { text: "():", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "city ", color: C.text }, { text: "= ", color: C.textDim }, { text: "request", color: C.text }, { text: ".", color: C.textDim }, { text: "args", color: C.text }, { text: ".", color: C.textDim }, { text: "get", color: C.yellow }, { text: "(", color: C.textDim }, { text: "'city'", color: C.green }, { text: ", ", color: C.textDim }, { text: "''", color: C.green }, { text: ").", color: C.textDim }, { text: "strip", color: C.yellow }, { text: "()", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "if not ", color: C.accent }, { text: "city", color: C.text }, { text: ":", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }, { text: "'error'", color: C.green }, { text: ": ", color: C.textDim }, { text: "'city is required'", color: C.green }, { text: "}), ", color: C.textDim }, { text: "400", color: C.orange }] },
  { tokens: [{ text: "", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "units ", color: C.text }, { text: "= ", color: C.textDim }, { text: "request", color: C.text }, { text: ".", color: C.textDim }, { text: "args", color: C.text }, { text: ".", color: C.textDim }, { text: "get", color: C.yellow }, { text: "(", color: C.textDim }, { text: "'units'", color: C.green }, { text: ", ", color: C.textDim }, { text: "'imperial'", color: C.green }, { text: ")", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "if ", color: C.accent }, { text: "units ", color: C.text }, { text: "not in ", color: C.accent }, { text: "(", color: C.textDim }, { text: "'imperial'", color: C.green }, { text: ", ", color: C.textDim }, { text: "'metric'", color: C.green }, { text: "):", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }, { text: "'error'", color: C.green }, { text: ": ", color: C.textDim }, { text: "'units must be imperial or metric'", color: C.green }, { text: "}), ", color: C.textDim }, { text: "400", color: C.orange }] },
  { tokens: [{ text: "", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "api_key ", color: C.text }, { text: "= ", color: C.textDim }, { text: "os", color: C.text }, { text: ".", color: C.textDim }, { text: "environ", color: C.text }, { text: ".", color: C.textDim }, { text: "get", color: C.yellow }, { text: "(", color: C.textDim }, { text: "'OPENWEATHER_API_KEY'", color: C.green }, { text: ")", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "if not ", color: C.accent }, { text: "api_key", color: C.text }, { text: ":", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }, { text: "'error'", color: C.green }, { text: ": ", color: C.textDim }, { text: "'OPENWEATHER_API_KEY not set'", color: C.green }, { text: "}), ", color: C.textDim }, { text: "500", color: C.orange }] },
  { tokens: [{ text: "", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "params ", color: C.text }, { text: "= {", color: C.textDim }, { text: "'q'", color: C.green }, { text: ": ", color: C.textDim }, { text: "city", color: C.text }, { text: ", ", color: C.textDim }, { text: "'appid'", color: C.green }, { text: ": ", color: C.textDim }, { text: "api_key", color: C.text }, { text: ", ", color: C.textDim }, { text: "'units'", color: C.green }, { text: ": ", color: C.textDim }, { text: "units", color: C.text }, { text: "}", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "try", color: C.accent }, { text: ":", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "upstream ", color: C.text }, { text: "= ", color: C.textDim }, { text: "requests", color: C.text }, { text: ".", color: C.textDim }, { text: "get", color: C.yellow }, { text: "(", color: C.textDim }, { text: "UPSTREAM_URL", color: C.text }, { text: ", ", color: C.textDim }, { text: "params", color: C.text }, { text: "=", color: C.textDim }, { text: "params", color: C.text }, { text: ", ", color: C.textDim }, { text: "timeout", color: C.text }, { text: "=", color: C.textDim }, { text: "5", color: C.orange }, { text: ")", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "except ", color: C.accent }, { text: "requests", color: C.text }, { text: ".", color: C.textDim }, { text: "RequestException", color: C.text }, { text: ":", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }, { text: "'error'", color: C.green }, { text: ": ", color: C.textDim }, { text: "'weather service unavailable'", color: C.green }, { text: "}), ", color: C.textDim }, { text: "502", color: C.orange }] },
  { tokens: [{ text: "", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "if ", color: C.accent }, { text: "upstream", color: C.text }, { text: ".", color: C.textDim }, { text: "status_code ", color: C.text }, { text: "== ", color: C.textDim }, { text: "404", color: C.orange }, { text: ":", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }, { text: "'error'", color: C.green }, { text: ": ", color: C.textDim }, { text: "'city not found'", color: C.green }, { text: "}), ", color: C.textDim }, { text: "404", color: C.orange }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "if ", color: C.accent }, { text: "upstream", color: C.text }, { text: ".", color: C.textDim }, { text: "status_code ", color: C.text }, { text: "!= ", color: C.textDim }, { text: "200", color: C.orange }, { text: ":", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }, { text: "'error'", color: C.green }, { text: ": ", color: C.textDim }, { text: "'weather service unavailable'", color: C.green }, { text: "}), ", color: C.textDim }, { text: "502", color: C.orange }] },
  { tokens: [{ text: "", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "data ", color: C.text }, { text: "= ", color: C.textDim }, { text: "upstream", color: C.text }, { text: ".", color: C.textDim }, { text: "json", color: C.yellow }, { text: "()", color: C.textDim }] },
  { tokens: [{ text: "    ", color: C.textDim }, { text: "return ", color: C.accent }, { text: "jsonify", color: C.yellow }, { text: "({", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "'city'", color: C.green }, { text: ": ", color: C.textDim }, { text: "data", color: C.text }, { text: "[", color: C.textDim }, { text: "'name'", color: C.green }, { text: "],", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "'temp'", color: C.green }, { text: ": ", color: C.textDim }, { text: "round", color: C.yellow }, { text: "(", color: C.textDim }, { text: "data", color: C.text }, { text: "[", color: C.textDim }, { text: "'main'", color: C.green }, { text: "][", color: C.textDim }, { text: "'temp'", color: C.green }, { text: "], ", color: C.textDim }, { text: "1", color: C.orange }, { text: "),", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "'units'", color: C.green }, { text: ": ", color: C.textDim }, { text: "units", color: C.text }, { text: ",", color: C.textDim }] },
  { tokens: [{ text: "        ", color: C.textDim }, { text: "'description'", color: C.green }, { text: ": ", color: C.textDim }, { text: "data", color: C.text }, { text: "[", color: C.textDim }, { text: "'weather'", color: C.green }, { text: "][", color: C.textDim }, { text: "0", color: C.orange }, { text: "][", color: C.textDim }, { text: "'description'", color: C.green }, { text: "]", color: C.textDim }] },
  { tokens: [{ text: "    }), ", color: C.textDim }, { text: "200", color: C.orange }] },
];

const llmTests = [
  { name: "units=metric returns 200", result: "pass" },
  { name: "response has a temp field", result: "pass" },
  { name: "response units equals 'metric'", result: "pass" },
];

const completeTests = [
  { name: "units=metric returns 200", result: "pass" },
  { name: "response has a temp field", result: "pass" },
  { name: "response units equals 'metric'", result: "pass" },
  { name: "units=kelvin returns 400 with no upstream call", result: "pass" },
  { name: "units=Metric (wrong case) returns 400", result: "pass" },
  { name: "units= (empty) returns 400", result: "pass" },
  { name: "empty city with units=metric returns 400 'city is required'", result: "pass" },
  { name: "upstream 404 returns 404 'city not found'", result: "pass" },
  { name: "upstream timeout returns 502", result: "pass" },
  { name: "upstream 500 returns 502 'weather service unavailable'", result: "pass" },
];

function Spinner() {
  return (
    <span
      style={{
        display: "inline-block",
        width: 16,
        height: 16,
        border: `2px solid ${C.border}`,
        borderTop: `2px solid ${C.accent}`,
        borderRadius: "50%",
        animation: "uteSpin 0.6s linear infinite",
      }}
    />
  );
}

function CheckIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
      <circle cx="8" cy="8" r="7" fill={C.greenGlow} stroke={C.green} strokeWidth="1" />
      <path d="M5 8l2 2 4-4" stroke={C.green} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function FailIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
      <circle cx="8" cy="8" r="7" fill="rgba(239,68,68,0.15)" stroke={C.red} strokeWidth="1" />
      <path d="M5.5 5.5l5 5M10.5 5.5l-5 5" stroke={C.red} strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

function PendingIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
      <circle cx="8" cy="8" r="7" fill="none" stroke={C.border} strokeWidth="1" />
      <circle cx="8" cy="8" r="2" fill={C.textDim} />
    </svg>
  );
}

function TestCard({ test, status }) {
  const bgMap = {
    pending: "transparent",
    running: C.accentGlow,
    passed: C.greenGlow,
    failed: "rgba(239,68,68,0.1)",
  };
  const borderMap = {
    pending: C.border,
    running: C.accent,
    passed: C.green,
    failed: C.red,
  };

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 10,
        padding: "8px 12px",
        borderRadius: 6,
        border: `1px solid ${borderMap[status]}`,
        background: bgMap[status],
        transition: "all 0.3s ease",
        fontFamily: font,
        fontSize: 13,
      }}
    >
      <div style={{ flexShrink: 0, width: 16, height: 16, display: "flex", alignItems: "center", justifyContent: "center" }}>
        {status === "pending" && <PendingIcon />}
        {status === "running" && <Spinner />}
        {status === "passed" && <CheckIcon />}
        {status === "failed" && <FailIcon />}
      </div>
      <span style={{ color: status === "pending" ? C.textDim : C.text }}>
        {test.name}
      </span>
      {status !== "pending" && status !== "running" && (
        <span
          style={{
            marginLeft: "auto",
            fontSize: 11,
            fontWeight: 600,
            textTransform: "uppercase",
            letterSpacing: "0.05em",
            color: status === "passed" ? C.green : C.red,
          }}
        >
          {status}
        </span>
      )}
    </div>
  );
}

export default function UnitTestExplorer() {
  const [activeTab, setActiveTab] = useState("llm");
  const [testStatuses, setTestStatuses] = useState(null);
  const [running, setRunning] = useState(false);
  const [hasRun, setHasRun] = useState(false);

  const tests = activeTab === "llm" ? llmTests : completeTests;

  const selectTab = (tab) => { setActiveTab(tab); setTestStatuses(null); setRunning(false); setHasRun(false); };

  const runTests = useCallback(() => {
    if (running) return;
    setRunning(true);
    setHasRun(true);
    const initialStatuses = tests.map(() => "pending");
    setTestStatuses(initialStatuses);

    tests.forEach((test, i) => {
      setTimeout(() => {
        setTestStatuses((prev) => {
          if (!prev) return prev;
          const next = [...prev];
          next[i] = "running";
          return next;
        });
      }, i * 200);

      setTimeout(() => {
        setTestStatuses((prev) => {
          if (!prev) return prev;
          const next = [...prev];
          next[i] = test.result === "pass" ? "passed" : "failed";
          return next;
        });
        if (i === tests.length - 1) {
          setRunning(false);
        }
      }, i * 200 + 400);
    });
  }, [tests, running]);

  const allDone = hasRun && !running;

  const llmCoverage = { tests: 3, errorReturns: "0 of 6" };
  const completeCoverage = { tests: 10, errorReturns: "5 of 6" };

  return (
    <div
      style={{
        background: C.bg,
        color: C.text,
        fontFamily: font,
        padding: 24,
        borderRadius: 12,
        maxWidth: 780,
        margin: "0 auto",
        display: "flex",
        flexDirection: "column",
        gap: 20,
      }}
    >
      <style>{`
        @keyframes uteSpin {
          0% { transform: rotate(0deg); }
          100% { transform: rotate(360deg); }
        }
      `}</style>

      {/* Code Panel */}
      <div
        style={{
          background: C.surface,
          border: `1px solid ${C.border}`,
          borderRadius: 8,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            padding: "8px 14px",
            borderBottom: `1px solid ${C.border}`,
            display: "flex",
            alignItems: "center",
            gap: 8,
          }}
        >
          <div style={{ width: 10, height: 10, borderRadius: "50%", background: "#EF4444" }} />
          <div style={{ width: 10, height: 10, borderRadius: "50%", background: "#EAB308" }} />
          <div style={{ width: 10, height: 10, borderRadius: "50%", background: "#22C55E" }} />
          <span style={{ marginLeft: 8, fontSize: 12, color: C.textDim, fontFamily: mono }}>
            src/healthz-handler.py
          </span>
        </div>
        <pre
          style={{
            margin: 0,
            padding: "14px 16px",
            fontFamily: mono,
            fontSize: 12,
            lineHeight: 1.6,
            overflowX: "auto",
          }}
        >
          {codeLines.map((line, li) => (
            <div key={li} style={{ display: "flex" }}>
              <span
                style={{
                  display: "inline-block",
                  width: 28,
                  textAlign: "right",
                  marginRight: 14,
                  color: C.textDim,
                  opacity: 0.4,
                  userSelect: "none",
                  flexShrink: 0,
                }}
              >
                {li + 1}
              </span>
              <span>
                {line.tokens.map((tok, ti) => (
                  <span key={ti} style={{ color: tok.color }}>
                    {tok.text}
                  </span>
                ))}
              </span>
            </div>
          ))}
        </pre>
      </div>

      {/* Toggle */}
      <div style={{ display: "flex", gap: 0, borderRadius: 8, overflow: "hidden", border: `1px solid ${C.border}` }}>
        {[
          { key: "llm", label: "LLM-Generated Tests" },
          { key: "complete", label: "Complete Tests" },
        ].map((tab) => (
          <button
            key={tab.key}
            onClick={() => selectTab(tab.key)}
            style={{
              flex: 1,
              padding: "10px 16px",
              fontFamily: font,
              fontSize: 13,
              fontWeight: 600,
              border: "none",
              cursor: "pointer",
              transition: "all 0.2s ease",
              background: activeTab === tab.key ? C.accent : C.surface,
              color: activeTab === tab.key ? "#fff" : C.textDim,
            }}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Test List */}
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {tests.map((test, i) => (
          <TestCard
            key={`${activeTab}-${i}`}
            test={test}
            status={testStatuses ? testStatuses[i] || "pending" : "pending"}
          />
        ))}
      </div>

      {/* Run Tests Button */}
      <button
        onClick={runTests}
        disabled={running}
        style={{
          padding: "10px 24px",
          fontFamily: font,
          fontSize: 14,
          fontWeight: 600,
          border: "none",
          borderRadius: 8,
          cursor: running ? "not-allowed" : "pointer",
          background: running ? C.border : C.accent,
          color: running ? C.textDim : "#fff",
          transition: "all 0.2s ease",
          alignSelf: "center",
        }}
      >
        {running ? "Running..." : "Run Tests"}
      </button>

      {/* Coverage Comparison */}
      {allDone && (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 10,
            padding: 16,
            borderRadius: 8,
            background: C.surface,
            border: `1px solid ${C.border}`,
          }}
        >
          <div style={{ fontSize: 13, fontWeight: 600, color: C.textDim, textTransform: "uppercase", letterSpacing: "0.05em" }}>
            Coverage Report
          </div>

          {/* LLM row */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 12,
              padding: "8px 12px",
              borderRadius: 6,
              background: activeTab === "llm" ? C.accentGlow : "transparent",
              border: `1px solid ${activeTab === "llm" ? C.accent : C.border}`,
            }}
          >
            <span style={{ fontWeight: 600, fontSize: 13, color: C.text, minWidth: 140 }}>
              LLM-Generated
            </span>
            <CoverageChip label={`${llmCoverage.tests} tests`} color={C.textDim} />
            <CoverageChip label={`error returns hit: ${llmCoverage.errorReturns}`} color={C.red} />
          </div>

          {/* Complete row */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 12,
              padding: "8px 12px",
              borderRadius: 6,
              background: activeTab === "complete" ? C.accentGlow : "transparent",
              border: `1px solid ${activeTab === "complete" ? C.accent : C.border}`,
            }}
          >
            <span style={{ fontWeight: 600, fontSize: 13, color: C.text, minWidth: 140 }}>
              Complete Suite
            </span>
            <CoverageChip label={`${completeCoverage.tests} tests`} color={C.textDim} />
            <CoverageChip label={`error returns hit: ${completeCoverage.errorReturns}`} color={C.green} />
          </div>

          {/* Insight */}
          <div
            style={{
              marginTop: 4,
              padding: "10px 14px",
              borderRadius: 6,
              background: "rgba(234,179,8,0.08)",
              border: `1px solid rgba(234,179,8,0.3)`,
              fontSize: 13,
              fontWeight: 600,
              color: C.yellow,
              textAlign: "center",
            }}
          >
            Same green check, very different reliability. The complete suite still leaves the missing-key 500 untested.
          </div>
        </div>
      )}
    </div>
  );
}

function CoverageChip({ label, color }) {
  return (
    <span
      style={{
        fontSize: 11,
        fontWeight: 600,
        padding: "3px 8px",
        borderRadius: 4,
        color,
        background: color === C.textDim ? C.border : `${color}18`,
        whiteSpace: "nowrap",
      }}
    >
      {label}
    </span>
  );
}
