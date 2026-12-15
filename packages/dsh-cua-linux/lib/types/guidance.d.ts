/** Linux operation levels, application selectors, and input availability. */
export declare const PLATFORM_GUIDANCE = "Linux (Deepin 25 / Treeland Wayland): accessibility tree operations are available at both app and window level via AT-SPI2. Simulated keyboard input is available at app and window level; simulated mouse input is available at window level. Supported modifiers: ctrl, alt, shift, win, super. control is an alias for ctrl.";
/**
 * Build Linux CUA guidance for the model.
 * @param systemInput Whether explicit system input is enabled in the profile.
 * @returns Platform-specific instructions.
 */
export declare function linuxGuidance(systemInput: boolean): string;
//# sourceMappingURL=guidance.d.ts.map