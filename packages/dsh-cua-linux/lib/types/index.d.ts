import type { Context } from '@deepseek-ai/cordis';
import Schema from '@deepseek-ai/schemastery';
import { CuaConfig } from '@deepseek-ai/dsh-cua';
/** Loader identity of the Linux provider. */
export declare const name = "cua-linux";
/** Services required by shared CUA execution and managed helper processes. */
export declare const inject: string[];
/** Linux provider configuration extending shared CUA bounds. */
export interface Config extends CuaConfig {
    waylandDisplay?: string;
    display?: string;
    restoreCursor: boolean;
    restoreFocus: boolean;
    inputGapMs: number;
    userActivePolicy: 'wait' | 'reject';
    inputGapWaitTimeoutMs: number;
    ocrFallback: boolean;
}
/** Validate Linux provider configuration. */
export declare const Config: Schema<Record<string, unknown>, Config>;
/**
 * Install the Linux CUA provider into DeepSeek Harness.
 */
export declare function apply(ctx: Context, config: Config): Promise<void>;
//# sourceMappingURL=index.d.ts.map