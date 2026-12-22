import { getActiveJobs, getJob, RequestError } from './api'

const effectsKey = 'hoopcut.effectsTask'

export function rememberEffectsTask(taskId: string) {
  localStorage.setItem(effectsKey, taskId)
}

export function forgetEffectsTask(taskId?: string) {
  if (!taskId || localStorage.getItem(effectsKey) === taskId) localStorage.removeItem(effectsKey)
}

export function rememberedEffectsTask() {
  return localStorage.getItem(effectsKey)
}

export async function effectsReturnPath(signal: AbortSignal): Promise<string | null> {
  try {
    const active = (await getActiveJobs(signal)).find((job) => job.kind === 'effects')
    if (active) {
      rememberEffectsTask(active.taskId)
      return `/progress/${active.taskId}`
    }
  } catch (issue) {
    if (signal.aborted) throw issue
  }

  const remembered = rememberedEffectsTask()
  if (!remembered) return null
  try {
    const job = await getJob(remembered, signal)
    if (job.kind !== 'effects') {
      forgetEffectsTask(remembered)
      return null
    }
    if (!job.completed) return `/progress/${remembered}`
    return job.status === 'completed' ? `/result/${remembered}` : `/progress/${remembered}`
  } catch (issue) {
    if (signal.aborted) throw issue
    if (issue instanceof RequestError && issue.status === 404) forgetEffectsTask(remembered)
    return null
  }
}
