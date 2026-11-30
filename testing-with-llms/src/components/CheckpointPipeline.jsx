import { useState, useRef, useCallback } from 'react'

const C = {
  bg: '#0B1120', surface: '#111827', border: '#1E293B',
  text: '#E2E8F0', muted: '#94A3B8', accent: '#3B82F6',
  green: '#10B981', red: '#EF4444', yellow: '#F59E0B', grey: '#374151'
}

const STAGES = [
  {
    id: 'test', label: 'Test', runtime: '30s',
    logs: [
      'Simulated run of the intended workflow (design preview, not a real log)',
      'push to staging (merge of the units PR): job test',
      'pip install -r requirements.txt pytest',
      'python -m pytest -q',
      '....                                                                     [100%]',
      '4 passed',
    ]
  },
  {
    id: 'build', label: 'Build', runtime: '1m',
    logs: [
      'job deploy: needs test (passed), event push, ref refs/heads/staging',
      'configure-aws-credentials: assume <TRAINING_ROLE_ARN> with the job OIDC token',
      'amazon-ecr-login: logged in to <registry>',
      'docker buildx build --platform linux/amd64 -t <registry>/architect-builds/app:llm-wx-<login>-<short-sha> .',
      'image built',
    ]
  },
  {
    id: 'push', label: 'Push', runtime: '30s',
    logs: [
      'pushing <registry>/architect-builds/app:llm-wx-<login>-<short-sha>',
      'layers pushed',
      'tag llm-wx-<login>-<short-sha> is in ECR',
    ]
  },
  {
    id: 'apply', label: 'Apply', runtime: '15s',
    logs: [
      'aws eks update-kubeconfig --name vat-development-blue --region us-east-1',
      'render deploy/app.yaml: __APP_NAME__, __IMAGE__, __HOST__ replaced',
      'kubectl apply -f - (namespace: training)',
      'application.app.smo.tools.fubotv.net/llm-wx-<login> configured',
    ]
  },
  {
    id: 'rollout', label: 'Rollout check', runtime: '1m',
    logs: [
      'attempt 1: deployment image=<registry>/architect-builds/app:llm-wx-<login>-<previous-sha>',
      'attempt 2: deployment image=<registry>/architect-builds/app:llm-wx-<login>-<short-sha>',
      'deployment "llm-wx-<login>" successfully rolled out',
      'deployed=<registry>/architect-builds/app:llm-wx-<login>-<short-sha>',
      'deployed image equals pushed image. Deploy complete.',
    ]
  }
]

const FAILURE_OPTIONS = [
  { value: 'none', label: 'No failure (success)' },
  { value: 'test', label: 'Tests fail (deploy never starts)' },
  { value: 'build', label: 'Build fails (role cannot be assumed)' },
  { value: 'push', label: 'Push fails (ECR access denied)' },
  { value: 'apply', label: 'Apply fails (wrong namespace)' },
  { value: 'rollout', label: 'Rollout check fails (stale image)' },
]

const FAILURE_LOGS = {
  test: [
    'Simulated run for illustration, not a real log.',
    'push to staging (merge of the units PR): job test',
    'python -m pytest -q',
    '.F..                                                                     [100%]',
    'FAILED tests/test_units.py::test_units_invalid_returns_400 - assert 200 == 400',
    '1 failed, 3 passed',
    'TESTS FAILED: deploy needs test, so it never starts.',
  ],
  build: [
    'job deploy: needs test (passed), event push, ref refs/heads/staging',
    'configure-aws-credentials: assume <TRAINING_ROLE_ARN> with the job OIDC token',
    'Could not assume role with OIDC: Not authorized to perform sts:AssumeRoleWithWebIdentity',
    'The role trust policy does not accept this repository.',
    'BUILD FAILED: no credentials, so nothing was built or pushed.',
  ],
  push: [
    'pushing <registry>/architect-builds/app:llm-wx-<login>-<short-sha>',
    'denied: not authorized to perform ecr:PutImage on repository architect-builds/app',
    'PUSH FAILED: the role lacks ECR push. The platform owner fixes the role; no keys go in the repo.',
  ],
  apply: [
    'aws eks update-kubeconfig --name vat-development-blue --region us-east-1',
    'render deploy/app.yaml (edited to namespace: default)',
    'Error from server (Forbidden): cannot create resource "applications" in namespace "default"',
    'APPLY FAILED: the role may change only namespace training. Fix the manifest.',
  ],
  rollout: [
    'attempt 1: deployment image=<registry>/architect-builds/app:llm-wx-<login>-<previous-sha>',
    'attempt 2: deployment image=<registry>/architect-builds/app:llm-wx-<login>-<previous-sha>',
    'attempt 36: deployment image=<registry>/architect-builds/app:llm-wx-<login>-<previous-sha>',
    'deployment "llm-wx-<login>" successfully rolled out',
    'deployed=<registry>/architect-builds/app:llm-wx-<login>-<previous-sha>',
    'ROLLOUT CHECK FAILED: rollout was green, but the cluster still runs the previous tag.',
  ]
}

export default function CheckpointPipeline() {
  const [stageStatus, setStageStatus] = useState(() =>
    Object.fromEntries(STAGES.map(s => [s.id, 'idle']))
  )
  const [logs, setLogs] = useState([])
  const [running, setRunning] = useState(false)
  const [failAt, setFailAt] = useState('none')
  const [pipelineResult, setPipelineResult] = useState(null) // 'success' | 'failed' | null
  const timerRef = useRef(null)

  const reset = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current)
    setStageStatus(Object.fromEntries(STAGES.map(s => [s.id, 'idle'])))
    setLogs([])
    setRunning(false)
    setPipelineResult(null)
  }, [])

  const runPipeline = useCallback(() => {
    reset()
    setRunning(true)

    let delay = 100
    const STEP = 600

    STAGES.forEach((stage, i) => {
      // Start stage
      timerRef.current = setTimeout(() => {
        setStageStatus(prev => ({ ...prev, [stage.id]: 'running' }))
      }, delay)
      delay += STEP

      const shouldFail = failAt === stage.id

      if (shouldFail) {
        // Show failure logs
        const failLogs = FAILURE_LOGS[stage.id] || []
        failLogs.forEach((line, li) => {
          timerRef.current = setTimeout(() => {
            setLogs(prev => [...prev, { level: li === failLogs.length - 1 ? 'error' : 'info', text: line }])
          }, delay + li * 150)
        })
        delay += failLogs.length * 150 + 200

        // Mark stage as failed, lock remaining
        timerRef.current = setTimeout(() => {
          setStageStatus(prev => {
            const next = { ...prev, [stage.id]: 'failed' }
            STAGES.slice(i + 1).forEach(s => { next[s.id] = 'locked' })
            return next
          })
          setRunning(false)
          setPipelineResult('failed')
        }, delay)
        return
      }

      // Normal stage logs
      stage.logs.forEach((line, li) => {
        timerRef.current = setTimeout(() => {
          setLogs(prev => [...prev, { level: 'info', text: line }])
        }, delay + li * 120)
      })
      delay += stage.logs.length * 120 + 200

      // Mark stage success
      timerRef.current = setTimeout(() => {
        setStageStatus(prev => ({ ...prev, [stage.id]: 'success' }))
        if (i === STAGES.length - 1) {
          setRunning(false)
          setPipelineResult('success')
        }
      }, delay)
      delay += 200
    })
  }, [failAt, reset])

  const getStageColor = (status) => {
    if (status === 'success') return C.green
    if (status === 'failed') return C.red
    if (status === 'running') return C.accent
    if (status === 'locked') return C.grey
    return C.border
  }

  const getStageTextColor = (status) => {
    if (status === 'idle' || status === 'locked') return C.muted
    return C.text
  }

  return (
    <div style={{ fontFamily: 'system-ui, sans-serif', color: C.text }}>
      <h2 style={{ fontSize: 20, fontWeight: 700, marginBottom: 6, color: C.text }}>
        Pipeline Checkpoint Visualizer
      </h2>
      <p style={{ color: C.muted, fontSize: 13, marginBottom: 20 }}>
        Watch how checkpoints gate progression. Inject a failure to see the pipeline stop and lock downstream stages.
      </p>

      {/* Controls */}
      <div style={{ display: 'flex', gap: 12, marginBottom: 24, flexWrap: 'wrap', alignItems: 'center' }}>
        <select
          value={failAt}
          onChange={e => setFailAt(e.target.value)}
          disabled={running}
          style={{
            background: C.surface, color: C.text, border: `1px solid ${C.border}`,
            borderRadius: 6, padding: '8px 12px', fontSize: 13, cursor: 'pointer'
          }}
        >
          {FAILURE_OPTIONS.map(o => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>

        <button
          onClick={runPipeline}
          disabled={running}
          style={{
            background: running ? C.grey : C.accent,
            color: '#fff', border: 'none', borderRadius: 6,
            padding: '8px 20px', fontSize: 13, fontWeight: 600,
            cursor: running ? 'not-allowed' : 'pointer'
          }}
        >
          {running ? 'Running...' : 'Run Pipeline'}
        </button>

        <button
          onClick={reset}
          style={{
            background: C.surface, color: C.muted, border: `1px solid ${C.border}`,
            borderRadius: 6, padding: '8px 16px', fontSize: 13, cursor: 'pointer'
          }}
        >
          Reset
        </button>

        {pipelineResult && (
          <span style={{
            padding: '6px 14px', borderRadius: 20,
            background: pipelineResult === 'success' ? 'rgba(16,185,129,0.15)' : 'rgba(239,68,68,0.15)',
            color: pipelineResult === 'success' ? C.green : C.red,
            fontSize: 13, fontWeight: 600, border: `1px solid ${pipelineResult === 'success' ? C.green : C.red}`
          }}>
            {pipelineResult === 'success' ? 'Pipeline Succeeded' : 'Pipeline Failed'}
          </span>
        )}
      </div>

      {/* Pipeline visualization */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 0, marginBottom: 24,
        overflowX: 'auto', paddingBottom: 8
      }}>
        {STAGES.map((stage, i) => {
          const status = stageStatus[stage.id]
          const color = getStageColor(status)
          const textColor = getStageTextColor(status)
          return (
            <div key={stage.id} style={{ display: 'flex', alignItems: 'center', flexShrink: 0 }}>
              <div style={{
                background: C.surface,
                border: `2px solid ${color}`,
                borderRadius: 10,
                padding: '14px 16px',
                minWidth: 110,
                textAlign: 'center',
                transition: 'border-color 0.3s, box-shadow 0.3s',
                boxShadow: status === 'running' ? `0 0 12px ${color}55` : 'none',
                position: 'relative'
              }}>
                {/* Status icon */}
                <div style={{ fontSize: 20, marginBottom: 6 }}>
                  {status === 'success' && '✓'}
                  {status === 'failed' && '✗'}
                  {status === 'running' && '⟳'}
                  {status === 'locked' && '🔒'}
                  {status === 'idle' && '○'}
                </div>
                <div style={{ fontSize: 13, fontWeight: 600, color: textColor, marginBottom: 4 }}>
                  {stage.label}
                </div>
                <div style={{ fontSize: 11, color: C.muted }}>{stage.runtime}</div>
              </div>
              {i < STAGES.length - 1 && (
                <div style={{
                  width: 32, height: 2,
                  background: stageStatus[STAGES[i + 1].id] === 'locked'
                    ? C.grey
                    : stageStatus[stage.id] === 'success'
                      ? C.green : C.border,
                  position: 'relative', flexShrink: 0, transition: 'background 0.3s'
                }}>
                  <div style={{
                    position: 'absolute', right: -6, top: '50%',
                    transform: 'translateY(-50%)',
                    width: 0, height: 0,
                    borderTop: '5px solid transparent',
                    borderBottom: '5px solid transparent',
                    borderLeft: `6px solid ${
                      stageStatus[STAGES[i + 1].id] === 'locked'
                        ? C.grey
                        : stageStatus[stage.id] === 'success'
                          ? C.green : C.border
                    }`,
                    transition: 'border-left-color 0.3s'
                  }} />
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Log output panel */}
      <div style={{
        background: '#050A14', border: `1px solid ${C.border}`, borderRadius: 8,
        padding: '16px', fontFamily: 'monospace', fontSize: 12,
        height: 200, overflowY: 'auto'
      }}>
        <div style={{ color: C.muted, marginBottom: 8, fontSize: 11, letterSpacing: '0.08em' }}>
          PIPELINE LOG OUTPUT
        </div>
        {logs.length === 0 ? (
          <div style={{ color: C.muted, fontStyle: 'italic' }}>
            Click &quot;Run Pipeline&quot; to start...
          </div>
        ) : (
          logs.map((log, i) => (
            <div key={i} style={{
              color: log.level === 'error' ? C.red : log.level === 'warn' ? C.yellow : '#A8C4E0',
              marginBottom: 2, lineHeight: 1.5
            }}>
              <span style={{ color: C.muted, marginRight: 8, userSelect: 'none' }}>$</span>
              {log.text}
            </div>
          ))
        )}
      </div>

      {/* Stage legend */}
      <div style={{ display: 'flex', gap: 20, marginTop: 16, flexWrap: 'wrap' }}>
        {[
          { color: C.green, label: 'Passed' },
          { color: C.red, label: 'Failed' },
          { color: C.accent, label: 'Running' },
          { color: C.grey, label: 'Locked (downstream)' },
          { color: C.border, label: 'Pending' },
        ].map(item => (
          <div key={item.label} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: C.muted }}>
            <div style={{ width: 10, height: 10, borderRadius: '50%', background: item.color }} />
            {item.label}
          </div>
        ))}
      </div>
    </div>
  )
}
