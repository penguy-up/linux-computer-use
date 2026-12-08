# Third-Party Notices

This repository includes precompiled x86-64 Linux helper binaries in `bin/` as optional fallbacks when system-installed equivalents are unavailable:

- **`bin/grim`** — Screenshot utility for Wayland (`zwlr_screencopy_manager_v1`), from [emersion/grim](https://sr.ht/~emersion/grim/), licensed under the **MIT License**.
- **`bin/wlrctl`** — Command-line utility for Wayland compositors (`zwlr_foreign_toplevel_manager_v1`), from [jesseleite/wlrctl](https://git.sr.ht/~brocellous/wlrctl), licensed under the **MIT License**.
- **`bin/wtype`** — `xdotool type` equivalent for Wayland (`zwp_virtual_keyboard_manager_v1`), from [atx/wtype](https://github.com/atx/wtype), licensed under the **MIT License**.

On non-x86_64 architectures or when native system binaries are installed in `PATH`, `deepin-computer-use` automatically prefers the system-installed binaries over `bin/`.
