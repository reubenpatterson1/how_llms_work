import React, { useState } from "react";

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

const font = "'IBM Plex Sans', sans-serif";

const happyPathTests = [
  { id: 1, label: "GET /api/weather?city=Austin&units=metric returns 200" },
  { id: 2, label: "Response includes a temp field" },
  { id: 3, label: "Response echoes units: metric" },
  { id: 4, label: "Request without units returns 200" },
  { id: 5, label: "Page has a °F/°C toggle button" },
];

const edgeCases = [
  {
    id: 6,
    label: "units=kelvin",
    expected: "400 {\"error\": \"units must be imperial or metric\"} and no upstream call",
    actual: "If untested: the value can be forwarded upstream unchecked, and the page labels whatever number comes back as °F",
    why: "LLM test suites exercise the values the feature was built for. An unsupported value is outside the prompt, so it is outside the tests.",
  },
  {
    id: 7,
    label: "units=Metric (wrong case)",
    expected: "400: the spec makes units case-sensitive",
    actual: "If untested: a lenient lower() slips in, and the API silently accepts values the spec rejects",
    why: "Models often 'helpfully' normalize input. Only a test written from the spec notices that the contract changed.",
  },
  {
    id: 8,
    label: "units= (present but empty)",
    expected: "400, the same as any other invalid value",
    actual: "If untested: an empty string is treated like a missing parameter and defaults to imperial",
    why: "Absent and empty look alike in generated code. The spec separates them; a happy-path suite never sends either.",
  },
  {
    id: 9,
    label: "Kelvin conversion left in place",
    expected: "Server returns OpenWeather's value in the requested unit, rounded to 1 decimal",
    actual: "If untested: units=metric is sent upstream AND the old Kelvin-to-°F formula still runs, so every temperature is wrong",
    why: "The model adds the new parameter but keeps the old code path. Asserting the exact returned number for a known mocked input catches it.",
  },
  {
    id: 10,
    label: "Page still reads data.temp_f",
    expected: "Page reads data.temp and picks the symbol from data.units",
    actual: "If untested: the page shows 'Temperature: undefined°F' because temp_f no longer exists",
    why: "Server and page change together in Path B. A suite that tests only the API never loads the page.",
  },
  {
    id: 11,
    label: "Page converts the number itself",
    expected: "No conversion math in the page: the server's number plus a symbol",
    actual: "If untested: the page multiplies by 1.8 and adds 32 on top of a server value that is already converted (Part 4's run-4 bug)",
    why: "Client-side conversion is a very common tutorial pattern, so models reach for it even when the server already did the work.",
  },
  {
    id: 12,
    label: "units not passed upstream",
    expected: "The upstream call's params include units",
    actual: "If untested: the response says metric while the number is in another unit",
    why: "Echoing units back is visible in the response; forgetting to send it upstream is not. Only an assertion on the mock's call arguments sees it.",
  },
  {
    id: 13,
    label: "Empty city with units=metric",
    expected: "400 {\"error\": \"city is required\"}: city is validated first",
    actual: "If untested: the new units check runs first and returns the wrong error message",
    why: "Validation order is a design decision. LLMs insert new checks wherever is convenient unless the spec fixes the order.",
  },
  {
    id: 14,
    label: "Unknown city (upstream 404)",
    expected: "404 {\"error\": \"city not found\"}, unchanged by the units change",
    actual: "If untested: a refactor of the response code drops the 404 branch, and an unknown city returns 502",
    why: "Unchanged behavior is invisible in a diff review. Only a regression test keeps it unchanged.",
  },
  {
    id: 15,
    label: "Upstream timeout",
    expected: "502 {\"error\": \"weather service unavailable\"}, with timeout=5 kept",
    actual: "If untested: the timeout argument is lost in the rewrite and a slow upstream hangs the request",
    why: "Mocked calls return instantly, so a missing timeout never shows up in a happy-path run.",
  },
];

function CheckIcon() {
  return (
    <span style={{ color: C.green, fontWeight: 700, fontSize: 16, marginRight: 8, flexShrink: 0 }}>
      ✓
    </span>
  );
}

function XIcon() {
  return (
    <span style={{ color: C.red, fontWeight: 700, fontSize: 16, marginRight: 8, flexShrink: 0 }}>
      ✗
    </span>
  );
}

function TestRow({ label, passing }) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "flex-start",
        padding: "8px 12px",
        borderRadius: 6,
        backgroundColor: passing ? C.greenGlow : "transparent",
        marginBottom: 4,
        fontFamily: font,
        fontSize: 14,
        color: C.text,
        lineHeight: 1.5,
      }}
    >
      <CheckIcon />
      <span>{label}</span>
    </div>
  );
}

function EdgeCaseRow({ item, expanded, onToggle }) {
  const isExpanded = expanded === item.id;

  return (
    <div
      style={{
        marginBottom: 4,
        borderRadius: 6,
        border: isExpanded ? `2px solid ${C.orange}` : `1px solid transparent`,
        backgroundColor: isExpanded ? "rgba(249,115,22,0.08)" : "transparent",
        transition: "all 0.2s ease",
      }}
    >
      <div
        onClick={() => onToggle(isExpanded ? null : item.id)}
        style={{
          display: "flex",
          alignItems: "flex-start",
          padding: "8px 12px",
          cursor: "pointer",
          fontFamily: font,
          fontSize: 14,
          color: C.text,
          lineHeight: 1.5,
          userSelect: "none",
        }}
      >
        <XIcon />
        <span style={{ flex: 1 }}>{item.label}</span>
        <span
          style={{
            color: C.textDim,
            fontSize: 12,
            marginLeft: 8,
            flexShrink: 0,
            transform: isExpanded ? "rotate(180deg)" : "rotate(0deg)",
            transition: "transform 0.2s ease",
          }}
        >
          ▼
        </span>
      </div>
      {isExpanded && (
        <div
          style={{
            padding: "4px 12px 12px 36px",
            fontFamily: font,
            fontSize: 13,
            lineHeight: 1.6,
          }}
        >
          <div style={{ marginBottom: 8 }}>
            <span style={{ color: C.green, fontWeight: 600 }}>Expected: </span>
            <span style={{ color: C.textDim }}>{item.expected}</span>
          </div>
          <div style={{ marginBottom: 8 }}>
            <span style={{ color: C.red, fontWeight: 600 }}>Actual: </span>
            <span style={{ color: C.textDim }}>{item.actual}</span>
          </div>
          <div
            style={{
              padding: "8px 12px",
              borderRadius: 6,
              backgroundColor: C.accentGlow,
              borderLeft: `3px solid ${C.accent}`,
            }}
          >
            <span style={{ color: C.accent, fontWeight: 600, fontSize: 12, textTransform: "uppercase", letterSpacing: 0.5 }}>
              Why the LLM missed it
            </span>
            <div style={{ color: C.textDim, marginTop: 4 }}>{item.why}</div>
          </div>
        </div>
      )}
    </div>
  );
}

function CoverageMeter({ label, percent, color, description }) {
  return (
    <div style={{ marginBottom: 16 }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
          marginBottom: 6,
          fontFamily: font,
        }}
      >
        <span style={{ color: C.text, fontWeight: 600, fontSize: 14 }}>{label}</span>
        <span style={{ color, fontWeight: 700, fontSize: 18 }}>{percent}%</span>
      </div>
      <div
        style={{
          width: "100%",
          height: 12,
          borderRadius: 6,
          backgroundColor: C.border,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            width: `${percent}%`,
            height: "100%",
            borderRadius: 6,
            backgroundColor: color,
            transition: "width 0.6s ease",
            boxShadow: `0 0 12px ${color}44`,
          }}
        />
      </div>
      <div style={{ color: C.textDim, fontSize: 12, marginTop: 4, fontFamily: font }}>
        {description}
      </div>
    </div>
  );
}

export default function HappyPathFallacy() {
  const [expanded, setExpanded] = useState(null);

  return (
    <div
      style={{
        backgroundColor: C.bg,
        minHeight: "100vh",
        padding: 32,
        fontFamily: font,
        color: C.text,
        boxSizing: "border-box",
      }}
    >
      <div style={{ maxWidth: 1200, margin: "0 auto" }}>
        {/* Header */}
        <h1
          style={{
            fontSize: 28,
            fontWeight: 700,
            color: C.text,
            marginBottom: 4,
            fontFamily: font,
          }}
        >
          The Happy Path Fallacy
        </h1>
        <p
          style={{
            fontSize: 15,
            color: C.textDim,
            marginTop: 0,
            marginBottom: 32,
            fontFamily: font,
          }}
        >
          What LLMs test vs. what production needs: applied to the Path B units change
        </p>

        {/* Two Columns */}
        <div style={{ display: "flex", gap: 24, marginBottom: 32, alignItems: "flex-start" }}>
          {/* Left Column: LLM-Generated Tests */}
          <div
            style={{
              flex: 1,
              backgroundColor: C.surface,
              borderRadius: 12,
              border: `1px solid ${C.border}`,
              padding: 20,
              minWidth: 0,
            }}
          >
            <h2
              style={{
                fontSize: 16,
                fontWeight: 700,
                color: C.green,
                marginTop: 0,
                marginBottom: 16,
                fontFamily: font,
                display: "flex",
                alignItems: "center",
                gap: 8,
              }}
            >
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: "50%",
                  backgroundColor: C.green,
                  display: "inline-block",
                  boxShadow: `0 0 8px ${C.green}66`,
                }}
              />
              LLM-Generated Tests
            </h2>

            {happyPathTests.map((t) => (
              <TestRow key={t.id} label={t.label} passing />
            ))}

            <div
              style={{
                marginTop: 16,
                padding: "10px 14px",
                borderRadius: 8,
                backgroundColor: C.greenGlow,
                textAlign: "center",
                fontFamily: font,
                fontSize: 14,
                fontWeight: 600,
                color: C.green,
              }}
            >
              5/5 passing: every test the LLM wrote is green
            </div>
          </div>

          {/* Right Column: Production Scenarios */}
          <div
            style={{
              flex: 1,
              backgroundColor: C.surface,
              borderRadius: 12,
              border: `1px solid ${C.border}`,
              padding: 20,
              minWidth: 0,
            }}
          >
            <h2
              style={{
                fontSize: 16,
                fontWeight: 700,
                background: `linear-gradient(90deg, ${C.red}, ${C.orange})`,
                WebkitBackgroundClip: "text",
                WebkitTextFillColor: "transparent",
                marginTop: 0,
                marginBottom: 16,
                fontFamily: font,
                display: "flex",
                alignItems: "center",
                gap: 8,
              }}
            >
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: "50%",
                  backgroundColor: C.orange,
                  display: "inline-block",
                  boxShadow: `0 0 8px ${C.orange}66`,
                  flexShrink: 0,
                }}
              />
              <span
                style={{
                  background: `linear-gradient(90deg, ${C.red}, ${C.orange})`,
                  WebkitBackgroundClip: "text",
                  WebkitTextFillColor: "transparent",
                }}
              >
                Production Scenarios
              </span>
            </h2>

            {/* Happy path subset */}
            <div style={{ marginBottom: 8 }}>
              <div
                style={{
                  fontSize: 11,
                  fontWeight: 600,
                  color: C.textDim,
                  textTransform: "uppercase",
                  letterSpacing: 1,
                  marginBottom: 6,
                  paddingLeft: 12,
                  fontFamily: font,
                }}
              >
                Happy Path (covered)
              </div>
              {happyPathTests.map((t) => (
                <TestRow key={t.id} label={t.label} passing />
              ))}
            </div>

            {/* Edge cases */}
            <div>
              <div
                style={{
                  fontSize: 11,
                  fontWeight: 600,
                  color: C.red,
                  textTransform: "uppercase",
                  letterSpacing: 1,
                  marginBottom: 6,
                  marginTop: 12,
                  paddingLeft: 12,
                  fontFamily: font,
                }}
              >
                Edge Cases (missed by LLM)
              </div>
              {edgeCases.map((item) => (
                <EdgeCaseRow
                  key={item.id}
                  item={item}
                  expanded={expanded}
                  onToggle={setExpanded}
                />
              ))}
            </div>
          </div>
        </div>

        {/* Coverage Illusion Meter */}
        <div
          style={{
            backgroundColor: C.surface,
            borderRadius: 12,
            border: `1px solid ${C.border}`,
            padding: 24,
          }}
        >
          <h2
            style={{
              fontSize: 16,
              fontWeight: 700,
              color: C.text,
              marginTop: 0,
              marginBottom: 20,
              fontFamily: font,
            }}
          >
            Coverage Illusion Meter
          </h2>

          <CoverageMeter
            label="Tests Passing"
            percent={100}
            color={C.green}
            description="5/5 passing: every test the LLM wrote is green"
          />

          <CoverageMeter
            label="Scenario Coverage"
            percent={33}
            color={C.red}
            description="Only 5 of 15 real-world scenarios are tested"
          />

          <div
            style={{
              marginTop: 20,
              padding: "16px 20px",
              borderRadius: 8,
              backgroundColor: "rgba(234,179,8,0.08)",
              border: `1px solid ${C.yellow}33`,
              textAlign: "center",
              fontFamily: font,
            }}
          >
            <div
              style={{
                fontSize: 20,
                fontWeight: 700,
                color: C.yellow,
                marginBottom: 4,
              }}
            >
              The Coverage Illusion
            </div>
            <div style={{ fontSize: 15, color: C.textDim }}>
              5/5 passing masks <span style={{ color: C.red, fontWeight: 700 }}>67% scenario blindness</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
