/** Linux (Deepin 25 / Treeland Wayland + AT-SPI2) provider for @deepseek-ai/dsh-cua. */
import { isAbsolute } from 'node:path'
import type { Context } from '@deepseek-ai/cordis'
import Schema from '@deepseek-ai/schemastery'
import { CuaConfig, installCua, type CuaStartupCapabilities } from '@deepseek-ai/dsh-cua'
import { CuaConfigFields } from '@deepseek-ai/dsh-cua/config'
import { linuxGuidance } from './guidance.js'
import { createLinuxChannel, defaultLinuxHelperPath } from './native-runtime.js'

const CAPABILITIES: CuaStartupCapabilities = {
  platform: 'linux',
  methods: [
    'getCapabilities',
    'listApps',
    'findApps',
    'getApp',
    'launchApp',
    'activate',
    'show',
    'listWindows',
    'getState',
    'listActions',
    'getActionSchema',
    'performAction',
    'invoke',
    'mouseMove',
    'toggleMouse',
    'click',
    'setValue',
    'selectText',
    'typeText',
    'paste',
    'pressKey',
    'sendKeyEvent',
    'scroll',
    'drag',
    'screenshot',
  ],
  appLevelAccessibility: true,
  systemInput: true,
  keyboard: ['app', 'window'],
  browser: false,
  coordinateSpace: 'screenshot-pixels',
}

/** Loader identity of the Linux provider. */
export const name = 'cua-linux'

/** Services required by shared CUA execution and managed helper processes. */
export const inject = ['computerUse', 'tools', 'systemPrompt', 'subprocess', 'agents']

/** Linux provider configuration extending shared CUA bounds. */
export interface Config extends CuaConfig {
  waylandDisplay?: string
  display?: string
  restoreCursor: boolean
  restoreFocus: boolean
}

/** Validate Linux provider configuration. */
export const Config = Schema.object({
  ...CuaConfigFields,
  timeoutMs: CuaConfigFields.timeoutMs.default(60_000),
  connectTimeoutMs: CuaConfigFields.connectTimeoutMs.default(30_000),
  screenshotTimeoutMs: CuaConfigFields.screenshotTimeoutMs.default(30_000),
  axTimeoutMs: CuaConfigFields.axTimeoutMs.default(30_000),
  pasteReadTimeoutMs: CuaConfigFields.pasteReadTimeoutMs.default(30_000),
  graceMs: CuaConfigFields.graceMs.default(15_000),
  textEventIntervalMs: CuaConfigFields.textEventIntervalMs.default(0),
  maxRequestBytes: CuaConfigFields.maxRequestBytes.max(2 ** 31 - 1),
  maxResponseBytes: CuaConfigFields.maxResponseBytes.max(2 ** 31 - 1),
  maxClipboardBytes: CuaConfigFields.maxClipboardBytes.max(2 ** 31 - 1),
  waylandDisplay: Schema.string().description('Override WAYLAND_DISPLAY for the helper process'),
  display: Schema.string().description('Override DISPLAY for XWayland fallback'),
  restoreCursor: Schema.boolean().default(false).description('Enable Cursor Guard restoration after clicks'),
  restoreFocus: Schema.boolean().default(false).description('Enable Focus Guard restoration after keyboard actions'),
}) as Schema<Record<string, unknown>, Config>

/**
 * Install the Linux CUA provider into DeepSeek Harness.
 */
export async function apply(ctx: Context, config: Config): Promise<void> {
  const helperPath = config.helperPath ?? defaultLinuxHelperPath()
  if (!isAbsolute(helperPath)) {
    throw new Error('Linux CUA helperPath must be absolute')
  }

  installCua(ctx, config, {
    helperPath,
    createChannel: (owner, native) =>
      createLinuxChannel(ctx, owner, native, {
        waylandDisplay: config.waylandDisplay,
        display: config.display,
        restoreCursor: config.restoreCursor,
        restoreFocus: config.restoreFocus,
      }),
    getGuidance: (_kind, systemInput) => linuxGuidance(systemInput),
    capabilities: CAPABILITIES,
    acceptsPidSelector: true,
    heldInputState: true,
    permissionParameters: (_method, permission) => ({ permission }),
  })
}
