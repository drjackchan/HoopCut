import { ArrowRight, CircleAlert, Film, Sparkles, UploadCloud, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { effectsReturnPath, rememberEffectsTask } from '../activeTask'
import { formats, getHighlights, maxFileSize, RequestError, startEffects } from '../api'
import type { HighlightChoice } from '../api'
import { useLocale } from '../locale'

type UploadIssue = { kind: 'formatError' | 'sizeError' | 'connectionError' | 'processingError' | 'effectChoice'; detail?: string }

export function Effects() {
  const { locale, t } = useLocale()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [highlights, setHighlights] = useState<HighlightChoice[]>([])
  const [selected, setSelected] = useState(params.get('job') ?? '')
  const [dragging, setDragging] = useState(false)
  const [busy, setBusy] = useState(false)
  const [percent, setPercent] = useState(0)
  const [error, setError] = useState<UploadIssue | null>(null)
  const [ready, setReady] = useState(false)
  const chosen = highlights.find((item) => item.taskId === selected)

  useEffect(() => {
    const controller = new AbortController()
    effectsReturnPath(controller.signal).then((path) => {
      if (controller.signal.aborted) return
      if (path) navigate(path, { replace: true })
      else setReady(true)
    }).catch(() => {
      if (!controller.signal.aborted) setReady(true)
    })
    getHighlights(controller.signal).then(setHighlights).catch(() => undefined)
    return () => controller.abort()
  }, [navigate])

  function choose(next?: File) {
    if (!next || busy) return
    const extension = next.name.split('.').pop()?.toLowerCase()
    if (!formats.some((format) => format === extension) || !next.name.includes('.')) {
      setError({ kind: 'formatError' })
    } else if (next.size === 0 || next.size > maxFileSize) {
      setError({ kind: 'sizeError' })
    } else {
      setFile(next)
      setSelected('')
      setError(null)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || (!file && !chosen)) return
    const values = new FormData(event.currentTarget)
    const settings = {
      makeCaption: values.has('makeCaption'),
      runningScore: values.has('runningScore'),
      statsCard: values.has('statsCard'),
      glowTrail: values.has('glowTrail'),
      language: locale,
      attempts: values.get('attempts') ? Number(values.get('attempts')) : undefined,
      makes: values.get('makes') ? Number(values.get('makes')) : undefined,
    }
    if (!settings.makeCaption && !settings.runningScore && !settings.statsCard && !settings.glowTrail) {
      setError({ kind: 'effectChoice' })
      return
    }
    setBusy(true)
    setError(null)
    setPercent(0)
    try {
      const task = await startEffects(chosen ? { taskId: chosen.taskId } : { file: file! }, settings, setPercent)
      rememberEffectsTask(task)
      navigate(`/progress/${task}`)
    } catch (issue) {
      const status = issue instanceof RequestError ? issue.status : 0
      const kind = status === 413 ? 'sizeError' : status === 0 || status >= 500 ? 'connectionError' : 'processingError'
      setError({ kind, detail: issue instanceof RequestError ? issue.message : undefined })
      setBusy(false)
    }
  }

  if (!ready) {
    return <section className="panel empty-panel" aria-live="polite"><h1>{t.loadingEffects}</h1></section>
  }

  return (
    <>
      <section className="page-intro compact">
        <div className="eyebrow"><Sparkles size={15} /> {t.effects}</div>
        <h1>{t.effectsTitle}</h1>
        <p>{t.effectsDetail}</p>
      </section>
      <form className="panel upload-panel effects-panel" onSubmit={(event) => void submit(event)}>
        <div className="panel-heading">
          <h2>{t.effectsSource}</h2>
          <p>{t.effectsSourceDetail}</p>
        </div>
        {highlights.length > 0 && (
          <label className="effect-pick">
            {t.recentHighlight}
            <select value={selected} disabled={busy} onChange={(event) => { setSelected(event.target.value); setFile(null); setError(null) }}>
              <option value="">{t.uploadInstead}</option>
              {highlights.map((item) => (
                <option key={item.taskId} value={item.taskId}>{item.filename} · {item.madeShots}/{item.totalShots}</option>
              ))}
            </select>
          </label>
        )}
        {!chosen && (
          <div
            className={`dropzone ${dragging ? 'is-dragging' : ''} ${file ? 'has-file' : ''}`}
            onDragOver={(event) => { event.preventDefault(); if (!busy) setDragging(true) }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => { event.preventDefault(); setDragging(false); choose(event.dataTransfer.files[0]) }}
          >
            <input ref={input} type="file" hidden aria-label={t.selectFile} accept={formats.map((format) => `.${format}`).join(',')} onChange={(event) => {
              choose(event.currentTarget.files?.[0])
              event.currentTarget.value = ''
            }} />
            {file ? (
              <div className="selected-file">
                <span className="upload-icon"><Film size={23} /></span>
                <span className="file-info"><strong title={file.name}>{file.name}</strong><small>{(file.size / 1024 ** 2).toFixed(1)} MB</small></span>
                <button className="icon-button" aria-label={t.removeFile} type="button" disabled={busy} onClick={() => { setFile(null); setError(null) }}><X size={18} /></button>
              </div>
            ) : (
              <button className="choose-file" type="button" disabled={busy} onClick={() => input.current?.click()}>
                <span className="upload-icon"><UploadCloud size={23} /></span>
                <strong>{t.dropEdited}</strong>
                <small>{t.formats}</small>
              </button>
            )}
          </div>
        )}
        {chosen && <p className="effect-note">{t.knownStats(chosen.madeShots, chosen.totalShots)}</p>}
        <fieldset disabled={busy}>
          <legend><Sparkles size={15} /> {t.effectSettings}</legend>
          <label className="toggle-row"><input type="checkbox" name="makeCaption" defaultChecked /><span className="switch" /><span>{t.makeCaption}</span></label>
          <label className="toggle-row"><input type="checkbox" name="runningScore" defaultChecked /><span className="switch" /><span>{t.runningScore}</span></label>
          <label className="toggle-row"><input type="checkbox" name="statsCard" defaultChecked /><span className="switch" /><span>{t.statsCard}</span></label>
          <label className="toggle-row"><input type="checkbox" name="glowTrail" defaultChecked /><span className="switch" /><span>{t.glowTrail}</span></label>
          {!chosen && (
            <div className="fields effect-counts">
              <label>{t.attemptsOverride}<div><input name="attempts" type="number" min={0} step={1} placeholder={t.detectAgain} /></div></label>
              <label>{t.makesOverride}<div><input name="makes" type="number" min={0} step={1} placeholder={t.detectAgain} /></div></label>
            </div>
          )}
        </fieldset>
        {!chosen && <p className="effect-note">{t.effectsDetectNote}</p>}
        {error && <div role="alert" className="notice"><CircleAlert size={17} />{(locale === 'zh-CN' && error.detail) || t[error.kind]}</div>}
        {busy && <progress className="upload-progress" value={percent} max={100} aria-label={t.uploadProgress} />}
        <button type="submit" className="primary-button" disabled={busy || (!file && !chosen)}>
          {busy ? (percent < 100 ? t.uploading(percent) : t.startingEffects) : t.addEffects}
          <ArrowRight size={19} />
        </button>
      </form>
    </>
  )
}
