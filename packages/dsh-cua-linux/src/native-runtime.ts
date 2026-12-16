/** Managed subprocess channel to the persistent Python DSH CUA helper. */
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Context } from '@deepseek-ai/cordis'
import { NativeError, type NativeChannel, type NativeClientConfig } from '@deepseek-ai/dsh-cua/native-client'
import type { SubprocessRuntime } from '@deepseek-ai/dsh-subprocess'

/** Resolve the default helper launcher script inside the linux-computer-use repository. */
export function defaultLinuxHelperPath(): string {
  return resolve(fileURLToPath(new URL('../../..', import.meta.url)), 'scripts/dsh_cua_helper.sh')
}

export interface LinuxRuntimeOptions {
  waylandDisplay?: string
  display?: string
  restoreCursor: boolean
  restoreFocus: boolean
  inputGapMs?: number
  userActivePolicy?: 'wait' | 'reject'
  inputGapWaitTimeoutMs?: number
  ocrFallback?: boolean
}

/**
 * Create an Agent-scoped NativeChannel backed by `scripts/dsh_cua_helper.sh`.
 */
export function createLinuxChannel(
  ctx: Context,
  owner: { subprocess: Pick<SubprocessRuntime, 'spawn'> },
  config: NativeClientConfig,
  options: LinuxRuntimeOptions,
): NativeChannel {
  const env: Record<string, string> = {}
  for (const [k, v] of Object.entries(process.env)) {
    if (v !== undefined) env[k] = v
  }
  if (options.waylandDisplay) env.WAYLAND_DISPLAY = options.waylandDisplay
  if (options.display) env.DISPLAY = options.display
  if (options.restoreCursor) env.DCU_RESTORE_CURSOR = '1'
  if (options.restoreFocus) env.DCU_RESTORE_FOCUS = '1'
  if (options.inputGapMs !== undefined) env.DCU_INPUT_GAP_MS = String(Math.max(0, Math.round(options.inputGapMs)))
  if (options.userActivePolicy) env.DCU_USER_ACTIVE_POLICY = options.userActivePolicy
  if (options.inputGapWaitTimeoutMs && options.inputGapWaitTimeoutMs > 0) {
    env.DCU_INPUT_GAP_WAIT_TIMEOUT_MS = String(options.inputGapWaitTimeoutMs)
  }
  if (options.ocrFallback !== undefined) env.DCU_OCR_FALLBACK = options.ocrFallback ? '1' : '0'

  const argv = existsSync(config.helperPath)
    ? [config.helperPath]
    : ['python3', '-m', 'deepin_computer_use.dsh_helper']

  const handle = owner.subprocess.spawn({
    argv,
    cwd: config.cwd,
    env,
    graceMs: config.graceMs,
    stdio: { stdin: 'pipe', stdout: 'pipe', stderr: { maxBytes: 65_536 } },
  })
  assert(handle.stdin && handle.stdout, 'Linux CUA helper requires piped stdin and stdout')
  const stdin = handle.stdin
  const stdout = handle.stdout

  const done = handle.done.then((outcome) => {
    if (outcome.exitCode !== 0 || outcome.signal !== null) {
      const stderrText = handle.collected.stderr?.readFrom(0).text ?? ''
      const detail = stderrText ? `: ${stderrText.trim()}` : ''
      throw new NativeError(
        'NATIVE_EXITED',
        `Linux CUA helper exited (${String(outcome.exitCode)}, ${String(outcome.signal)})${detail}`,
      )
    }
  })

  // Prevent unhandled rejection if caller only observes stdout close
  void done.catch((err) => {
    ctx.logger.warn('dsh-cua-linux helper exited unexpectedly: %s', err)
  })

  return {
    stdin,
    stdout,
    done,
    close(): void {
      try {
        stdin.end()
      } catch {
        // Ignore stream already closed
      }
      if (handle instanceof EventEmitter) {
        // No-op; managed below in waitForClose
      }
    },
    async waitForClose(): Promise<void> {
      try {
        stdin.end()
      } catch {
        // Ignore
      }
      const timer = setTimeout(() => {
        handle.terminate()
      }, config.graceMs)
      try {
        await handle.done.catch(() => {})
        await handle.waitForExit()
      } finally {
        clearTimeout(timer)
      }
    },
  }
}
