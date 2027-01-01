import { ArrowLeft, ArrowRight, Check, CircleAlert, Clapperboard, Download, Film, Play, Plus, ScanLine, Target, Timer, Trophy } from 'lucide-react'
import { useRef } from 'react'
import { Link, Navigate, useParams } from 'react-router-dom'

import { useEffect } from 'react'

import { forgetEffectsTask, forgetVerticalTask, rememberEffectsTask, rememberVerticalTask } from '../activeTask'
import { mediaUrl } from '../api'
import type { Job, Output, Segment } from '../api'
import { useLocale } from '../locale'
import { useJob } from '../useJob'

const phases = [
  { status: 'starting', title: 'preparePhase', description: 'prepareDetail' },
  { status: 'detecting', title: 'detectPhase', description: 'detectPhaseDetail' },
  { status: 'generating', title: 'exportPhase', description: 'exportPhaseDetail' },
] as const

function Loading({ error }: { error: string }) {
  const { t } = useLocale()

  return <section className="panel empty-panel" aria-live="polite">
    <span className="subtle-icon"><Timer size={22} /></span>
    <h1>{error ? t.waitingConnection : t.loading}</h1>
    {error && <p>{t.connectionError} {t.retryConnection}</p>}
  </section>
}

function TaskError({ title, message }: { title: string; message: string }) {
  const { t } = useLocale()

  return <section className="panel empty-panel">
    <span className="subtle-icon"><CircleAlert size={22} /></span>
    <h1>{title}</h1>
    <p>{message}</p>
    <Link to="/" className="secondary-link">{t.newEdit} <ArrowRight size={16} /></Link>
  </section>
}

function Settings({ job }: { job: Job }) {
  const { t } = useLocale()
  const effects = job.settings && 'makeCaption' in job.settings ? job.settings : null
  const edit = job.settings && 'before' in job.settings ? job.settings : null

  return (
    <aside className="panel detail-panel">
      <h2>{t.jobDetails}</h2>
      <div className="task-file"><span className="subtle-icon"><Film size={19} /></span><strong>{job.filename ?? t.uploadedVideo}</strong></div>
      {edit && <dl>
        <div><dt>{t.before}</dt><dd>{t.seconds(edit.before)}</dd></div>
        <div><dt>{t.after}</dt><dd>{t.seconds(edit.after)}</dd></div>
        <div><dt>{t.annotation}</dt><dd>{edit.annotate ? t.on : t.off}</dd></div>
      </dl>}
      {effects && <dl>
        <div><dt>{t.makeCaption}</dt><dd>{effects.makeCaption ? t.on : t.off}</dd></div>
        <div><dt>{t.runningScore}</dt><dd>{effects.runningScore ? t.on : t.off}</dd></div>
        <div><dt>{t.statsCard}</dt><dd>{effects.statsCard ? t.on : t.off}</dd></div>
        <div><dt>{t.glowTrail}</dt><dd>{effects.glowTrail ? t.on : t.off}</dd></div>
      </dl>}
      {job.kind === 'vertical' && <dl>
        <div><dt>{t.verticalAspect}</dt><dd>9:16</dd></div>
        <div><dt>{t.followBall}</dt><dd>{t.on}</dd></div>
      </dl>}
    </aside>
  )
}

function Processing({ job, error }: { job: Job; error: string }) {
  const { locale, t } = useLocale()
  const effectJob = job.kind === 'effects'
  const verticalJob = job.kind === 'vertical'
  const steps = effectJob || verticalJob
    ? [
        { status: 'starting', title: 'preparePhase', description: 'prepareDetail' },
        { status: 'detecting', title: 'detectPhase', description: 'detectPhaseDetail' },
        { status: 'generating', title: verticalJob ? 'verticalPhase' : 'renderPhase', description: verticalJob ? 'verticalRenderDetail' : 'renderDetail' },
      ] as const
    : phases
  let stage = t.queued
  if (job.status === 'detecting') {
    stage = job.current != null ? t.frames(job.current, job.total)
      : job.progress <= 5 ? t.loadingModel : t.scanning
  } else if (job.status === 'generating') {
    stage = effectJob || verticalJob
      ? (job.current != null ? t.rendered(job.current, job.total) : verticalJob ? t.verticalPhase : t.renderPhase)
      : (job.current != null && job.total ? t.clips(job.current, job.total) : t.rendering)
  }
  if (locale === 'zh-CN' && job.current == null) stage = job.stage

  const current = steps.findIndex((phase) => phase.status === job.status)
  return (
    <>
      <section className="page-intro compact">
        <div className="eyebrow"><ScanLine size={15} /> {t.processing}</div>
        <h1>{verticalJob ? t.verticalProcessingTitle : effectJob ? t.effectsProcessingTitle : t.processingTitle}</h1>
        <p>{verticalJob ? t.verticalProcessingDetail : effectJob ? t.effectsProcessingDetail : t.processingDetail}</p>
      </section>
      <section className="task-grid">
        <div className="panel phase-panel">
          <div className="phase-heading"><div aria-live="polite"><h2>{stage}</h2><p>{error ? t.reconnecting : t.processingSpeed}</p></div><strong>{job.progress}<small>%</small></strong></div>
          <progress max={100} value={job.progress} aria-label={t.progress} />
          <ol className="phases">
            {steps.map((phase, index) => (
              <li key={phase.status} className={index === current ? 'current' : ''} aria-current={index === current ? 'step' : undefined}>
                <span className="phase-icon">{index < current ? <Check size={18} /> : index === current ? <ScanLine size={18} /> : <span />}</span>
                <div><strong>{t[phase.title]}</strong><small>{t[phase.description]}</small></div>
                <span className="phase-state">{index < current ? t.completed : index === current ? t.active : t.pending}</span>
              </li>
            ))}
          </ol>
        </div>
        <Settings job={job} />
      </section>
    </>
  )
}

function clock(seconds: number) {
  const time = Math.floor(seconds)
  const minutes = Math.floor(time / 60)
  return `${String(minutes).padStart(2, '0')}:${String(time % 60).padStart(2, '0')}`
}

function Result({ result, kind }: { result: Output; kind?: Job['kind'] }) {
  const effects = kind === 'effects'
  const vertical = kind === 'vertical'
  const { t } = useLocale()

  const video = useRef<HTMLVideoElement>(null)
  const segments = result.segments ?? []
  const filename = result.highlightVideo
  const reelLength = segments.reduce((sum, segment) => sum + segment.source_end - segment.source_start, 0)

  function seek(segment: Segment) {
    if (!video.current) return
    video.current.currentTime = segment.reel_start
    void video.current.play().catch(() => undefined)
  }

  return (
    <>
      <section className="page-intro compact result-intro">
        <div><div className="eyebrow"><Check size={15} /> {t.finished}</div>
          <h1>{filename ? (vertical ? t.verticalReady : effects ? t.effectsReady : t.ready) : t.noMakes}</h1>
          <p>{filename ? (vertical ? t.verticalResultDetail : effects ? t.effectsResultDetail : t.resultDetail) : t.noMakesDetail}</p></div>
        <div className="result-actions">
          <Link to={vertical ? '/vertical' : effects ? '/effects' : '/'} className="outline-button"><Plus size={17} /> {vertical ? t.vertical : effects ? t.effects : t.newEdit}</Link>
          {filename && !effects && !vertical && <Link to="/effects" className="outline-button">{t.addEffectsLink}</Link>}
          {filename && !vertical && <Link to="/vertical" className="outline-button">{t.makeVertical}</Link>}
          {filename && <a href={mediaUrl(filename, true)} className="primary-button"><Download size={18} /> {t.download}</a>}
        </div>
      </section>
      <section className="stats" aria-label={t.stats}>
        <div className="panel stat"><Target size={21} /><span>{t.attempts}<strong>{result.totalShots}</strong></span></div>
        <div className="panel stat"><Trophy size={21} /><span>{t.makes}<strong>{result.madeShots}</strong></span></div>
        <div className="panel stat"><ScanLine size={21} /><span>{t.accuracy}<strong>{result.totalShots ? `${result.accuracy.toFixed(1)}%` : '—'}</strong></span></div>
      </section>
      {filename ? (
        <section className={`task-grid result-grid ${effects || vertical ? 'effects-result' : ''} ${vertical ? 'vertical-result' : ''}`}>
          <div className="panel result-video">
            <video ref={video} src={mediaUrl(filename)} controls playsInline preload="metadata" aria-label={vertical ? t.vertical : t.highlights} />
            <div className="video-caption"><Clapperboard size={18} /><strong>{vertical ? t.vertical : effects ? t.effects : t.highlights}</strong><span>MP4{reelLength > 0 ? ` · ${clock(reelLength)}` : ''}{result.fileSize ? ` · ${(result.fileSize / 1024 ** 2).toFixed(1)} MB` : ''}</span></div>
          </div>
          {!effects && !vertical && <aside className="panel detail-panel moments">
            <h2>{t.moments}<span>{segments.length}</span></h2>
            {segments.length ? <ol>{segments.map((segment, index) => (
              <li key={segment.shot_frame}><button type="button" onClick={() => seek(segment)}>
                <span className="subtle-icon"><Play size={15} /></span>
                <span><strong>{t.moment(index + 1)}</strong><small>{t.sourceTime(clock(segment.shot_time))}</small></span>
                <span className="timestamp">{clock(segment.reel_start)}</span>
              </button></li>
            ))}</ol> : <p>{t.noIndex}</p>}
          </aside>}
        </section>
      ) : <section className="panel empty-panel"><Clapperboard size={25} /><h2>{t.noExport}</h2></section>}
    </>
  )
}

function TaskView({ id, resultPage }: { id: string; resultPage: boolean }) {
  const { locale, t } = useLocale()
  const { job, error, missing } = useJob(id)

  useEffect(() => {
    if (job?.kind === 'effects') {
      if (!job.completed) rememberEffectsTask(id)
      else if (resultPage || job.status === 'failed') forgetEffectsTask(id)
    }
    if (job?.kind === 'vertical') {
      if (!job.completed) rememberVerticalTask(id)
      else if (resultPage || job.status === 'failed') forgetVerticalTask(id)
    }
  }, [id, job, resultPage])

  if (job?.status === 'completed' && !resultPage) return <Navigate to={`/result/${id}`} replace />
  if (job && !job.completed && resultPage) return <Navigate to={`/progress/${id}`} replace />

  return <div className="task-page">
    <Link to={job?.kind === 'vertical' ? '/vertical' : job?.kind === 'effects' ? '/effects' : '/'} className="back-link"><ArrowLeft size={17} /> {job?.kind === 'vertical' ? t.vertical : job?.kind === 'effects' ? t.effects : t.back}</Link>
    {missing ? <TaskError title={t.missingTitle} message={t.missingDetail} />
      : !job ? <Loading error={error} />
        : job.status === 'failed' ? <TaskError title={t.failed} message={(locale === 'zh-CN' && job.error) || t.failedDetail} />
          : job.result ? <Result result={job.result} kind={job.kind} /> : <Processing job={job} error={error} />}
  </div>
}

export function Task({ resultPage = false }: { resultPage?: boolean }) {
  const { taskId = '' } = useParams()
  return <TaskView key={taskId} id={taskId} resultPage={resultPage} />
}
