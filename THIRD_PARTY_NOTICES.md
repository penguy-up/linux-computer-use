# Third-Party Notices

`deepin-computer-use` is distributed as a pure-Python, architecture-independent package (`py3-none-any`) supporting `x86_64`, `arm64`, and `loongarch64` via native Python Wayland protocol bindings.

When native Wayland protocols are unavailable on an environment, the following optional system CLI tools may be used as fallbacks if installed from your distribution's repositories:

| Utility | Purpose | License |
| :--- | :--- | :--- |
| `grim` ([emersion/grim](https://sr.ht/~emersion/grim/)) | Wayland screencopy fallback | MIT |
| `wlrctl` ([jesseleite/wlrctl](https://git.sr.ht/~brocellous/wlrctl)) | Toplevel window fallback | MIT |
| `wtype` ([atx/wtype](https://github.com/atx/wtype)) | Virtual keyboard fallback | MIT |
| `wl-copy` ([wl-clipboard](https://github.com/bugaevc/wl-clipboard)) | Clipboard paste fallback | GPL-3.0 |
| `bwrap` ([bubblewrap](https://github.com/containers/bubblewrap)) | Optional isolated app sandbox | LGPL-2.0+ |
