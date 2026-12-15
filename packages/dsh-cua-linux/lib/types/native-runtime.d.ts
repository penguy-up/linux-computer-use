import type { Context } from '@deepseek-ai/cordis';
import { type NativeChannel, type NativeClientConfig } from '@deepseek-ai/dsh-cua/native-client';
import type { SubprocessRuntime } from '@deepseek-ai/dsh-subprocess';
/** Resolve the default helper launcher script inside the linux-computer-use repository. */
export declare function defaultLinuxHelperPath(): string;
export interface LinuxRuntimeOptions {
    waylandDisplay?: string;
    display?: string;
    restoreCursor: boolean;
    restoreFocus: boolean;
    inputGapMs?: number;
    userActivePolicy?: 'wait' | 'reject';
    inputGapWaitTimeoutMs?: number;
    ocrFallback?: boolean;
}
/**
 * Create an Agent-scoped NativeChannel backed by `scripts/dsh_cua_helper.sh`.
 */
export declare function createLinuxChannel(ctx: Context, owner: {
    subprocess: Pick<SubprocessRuntime, 'spawn'>;
}, config: NativeClientConfig, options: LinuxRuntimeOptions): NativeChannel;
//# sourceMappingURL=native-runtime.d.ts.map