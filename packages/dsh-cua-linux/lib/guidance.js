/** Linux (Deepin 25 / Treeland Wayland + AT-SPI2) guidance prefixed to shared CUA instructions. */
import { COMMON_GUIDANCE, PLATFORM_INPUT_NOTES } from '@deepseek-ai/dsh-cua/guidance';
/** Linux operation levels, application selectors, and input availability. */
export const PLATFORM_GUIDANCE = 'Linux (Deepin 25 / Treeland Wayland): accessibility tree operations are available at both app and window level via AT-SPI2. Simulated keyboard input is available at app and window level; simulated mouse input is available at window level. Supported modifiers: ctrl, alt, shift, win, super. control is an alias for ctrl.';
const methodDetails = new Map([
    [
        'cua.listApps',
        'Linux aggregates running applications from Treeland Wayland toplevels, enriched with XDG .desktop metadata and PIDs.',
    ],
    [
        'cua.getApp',
        'Pass an exact id, identity, decimal String(pid), .desktop ID, display name, or absolute executable path. Stopped applications are launched in a detached session without stealing focus when possible.',
    ],
    [
        'cua.findApps',
        'Linux searches running applications, XDG .desktop entries, and Deepin ApplicationManager1.',
    ],
    [
        'getAccessibilityTree',
        'Set maxElements (1..10000) and maxDepth (1..100). Element IDs are opaque strings like "e12" valid for the current snapshotId. Prefer AT-SPI invoke(), setValue(), and selectText() for Level 4 background control without stealing focus or moving the cursor. When AT-SPI nodes are sparse (e.g., Electron or custom-rendered apps), the Linux helper automatically synthesizes virtual RapidOCR elements that support click(elementId).',
    ],
    [
        'screenshot',
        'Captures the selected window in the background via Wayland ext_image_copy_capture_v1 / DMA-BUF without raising or focusing the window.',
    ],
    [
        'paste',
        'Writes text to the Wayland clipboard via ext_data_control_v1, sends Ctrl+V, and restores the prior clipboard contents if unchanged.',
    ],
]);
const backgroundInputNotes = `Wayland security note:
- Wayland does not allow background synthetic mouse/keyboard injection into unfocused windows. Use AT-SPI2 invoke(), setValue(), and selectText() for zero-disruption Level 4 background control whenever possible.
- Keyboard operations (typeText, paste, pressKey, sendKeyEvent) focus the target window if it is not already active.`;
const systemInputNotes = `With useSystemInput: true, Linux dispatches absolute pointer events via /dev/uinput and keyboard events via zwp_virtual_keyboard_v1.`;
const catalog = `${PLATFORM_GUIDANCE}

${COMMON_GUIDANCE.replace(/^CuaAppInfo = .*$/m, '$& On Linux, pass id, identity, or String(pid) to cua.getApp to disambiguate multiple instances.').replace(/^- ([\w.]+)\(.*$/gm, (entry, method) => {
    const detail = methodDetails.get(method);
    if (!detail)
        return entry;
    if (method === 'getAccessibilityTree' || method === 'paste') {
        return `${entry.replace(/ — .*$/, '')} — ${detail}`;
    }
    return `${entry} ${detail}`;
})}`;
/**
 * Build Linux CUA guidance for the model.
 * @param systemInput Whether explicit system input is enabled in the profile.
 * @returns Platform-specific instructions.
 */
export function linuxGuidance(systemInput) {
    const notes = systemInput ? `${backgroundInputNotes}\n${systemInputNotes}` : backgroundInputNotes;
    return catalog.replace(PLATFORM_INPUT_NOTES, `${notes}\n\n`);
}
//# sourceMappingURL=guidance.js.map