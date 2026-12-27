# Private desktop packaging experiment

Keep the [wheel and Node example](INTEROP.md) when Python is already managed.
For a trusted Linux host without Python on the target, start with **onedir**.
Copy the entire directory atomically, including its private runtime. It avoids
per-call extraction. Choose onefile only when a single executable is worth
the slower starts and temporary storage. Both still require a compatible OS
and an independently installed, trusted local Ollama model. Neither starts a
background service. No desktop binary is published.

## Repeat locally

Use a disposable **Linux x86-64** builder. Tested with Debian glibc 2.41,
shared /usr/bin/python3 3.13.5 with venv, pip 26.3 on the build host, binutils,
Node 24.24.0 and a free 127.0.0.1:11434. Run from the checkout with the
[verified v1.14.1 wheel](DISTRIBUTIONS.md) at the absolute path WHEEL.
The optional build downloads hash-pinned build wheels. To build offline,
supply a trusted local wheel directory via PIP_FIND_LINKS and PIP_NO_INDEX=1.

```sh
set -eu
src="$PWD/examples/desktop"
work=$(mktemp -d)
cp "$WHEEL" "$work/"
cd "$work"
sh "$src/build.sh"
sha256sum -c onedir.sha256
sha256sum -c onefile.sha256
python -I "$src/probe.py"
```

[Build inputs](../examples/desktop/build.txt) are separate from Core.
The [launcher](../examples/desktop/entry.py) accepts only capsule example,
doctor and invoke, plus budget configure, audit and status. It requires an
absolute AI_CORE_STATE_DB. This allowlist limits accidental use. Only a
trusted operator may control the executable, commands, project, state,
model, recipe and configuration.

For real use after local review, set an absolute executable path to
`onedir/local-chat/local-chat` or `onefile/local-chat`. Use the
[four capsule steps](CAPSULE.md) with that executable in place of ai-core.
Keep state outside the bundle in a per-user private directory. Generate and
validate the recipe and configure a project once, then invoke with a stable
opaque job ID per intent. Reverting to the installed v1.14.1 CLI uses the same
database. Stop workers first and inspect outstanding attempts before any
operator recovery. Replacing the executable never clears holds.

## What the lab measured

Two synthetic Linux runs on a shared AMD EPYC 9V74 host. Paired values follow build order. First launch means
the first example command in a fresh working directory. The OS page cache
was not flushed. Each invoke starts a new process. The median covers ten
more successful requests after the first. Times exclude installation,
building, Node startup and real inference. Sizes use du -sb in MiB. RSS is
one /proc sample during a blocked POST summed across the process group,
including shared pages more than once if mapped twice. It is not peak RSS.

| Deployment | MiB | First launch ms | First invoke ms | Next ten median ms | RSS MiB |
|---|---:|---:|---:|---:|---:|
| Installed CLI, pip-free venv, host Python excluded | 0.78 | 240 / 180 | 207 / 279 | 239 / 218 | 24.7 / 24.7 |
| onedir | 22.61 | 468 / 213 | 230 / 641 | 318 / 317 | 31.1 / 31.0 |
| onefile | 9.73 | 534 / 536 | 491 / 403 | 455 / 415 | 32.0 / 32.1 |

Two initially unseeded builds differed in base_library.zip entry order.
Fixing PYTHONHASHSEED for the builder only produced matching SHA-256 lists
for all 36 onedir files and both onefile files across two fresh directories
on this host. Cross-machine reproducibility remains untested.

The original wheel is 114,751 bytes. The frozen bundles include CPython.
The [probe](../examples/desktop/probe.py) starts each variant with empty PATH,
a private working directory, database and temporary directory and no inherited
credentials. It checks the frozen process group executable and bundled
libpython mapping during dispatch. The installed CLI uses its venv shebang.
The host harness itself uses Python. No clean target OS image was tested.

- Each variant made 16 local tags GETs and 15 local chat POSTs, including
  twelve successful calls (one from a real Node process), a deadline, SIGINT,
  forced termination and one missing-model GET. No provider account, external
  model request, model installation or automatic retry. Duplicate IDs caused
  no additional dispatch. Planning and setup sent no requests.
- A completed receipt used exit 0. Handled failures and cancellation used 2.
  A one-second deadline and SIGINT after dispatch both left holds. A process
  group SIGKILL produced no usable receipt. The audit showed 48 used and
  15 held units. A kill cannot prove upstream cancellation. Never retry an
  uncertain dispatch under a new ID.
- Normal exits cleaned up extraction. SIGKILL left one _MEI directory for
  onefile. Keep a private executable temporary filesystem and reclaim only
  owned, inactive scratch data. Preserve the journal. The disposable harness
  cleans its own temporary directories.
- A failed model check can trigger short discovery backoff. In an earlier run
  the next attempt was rejected before dispatch. Test missing-model last to
  distinguish this from an in-flight deadline. An initial custom Python 3.12
  build also failed before dispatch because a distribution-specific TLS data
  file was absent. Rebuilding with distribution Python 3.13.5 fixed the test
  without changing TLS verification. A passing doctor alone is insufficient.

## Host boundaries

Use the optional sixth argument of the [Node helper](../examples/capsule-node.mjs)
on Linux. Supply a trusted absolute directory owned by the current user
(mode 0700) and configure the project with AI_CORE_STATE_DB set to its
state.db before invoking.

```js
const {receipt, output} = await invoke(binary, recipe, 'reader', jobId, prompt, privateDir);
```

This binds cwd, HOME, TMPDIR and the database, clears PATH and sends a small
UTF-8 environment without inheriting host credentials. The probe overrides
the Node parent's database setting to verify the binding. Omitting the
directory retains the original inherited environment. Use no shell.
Send only bounded text over stdin. Keep prompts, credentials and
output out of logs. Validate the receipt against project and job ID. Keep
process control, budget and recovery in the trusted host.

- [Electron IPC](https://www.electronjs.org/docs/latest/tutorial/ipc) and
  [security](https://www.electronjs.org/docs/latest/tutorial/security) —
  keep the executable outside ASAR at an app-controlled resource path.
  Use a sandboxed isolated renderer and a narrow preload function. Validate
  sender frame and trusted origin in main. Expose no generic IPC, paths,
  flags, secrets, shell or budget operations.
- [Tauri external binaries](https://v2.tauri.app/develop/sidecar/) —
  bundle.externalBin needs an executable suffixed with the build target
  triple, for example local-chat-x86_64-unknown-linux-gnu. onedir also needs
  the adjacent _internal tree. Verify the packaged layout before use.
  Prefer a narrow Rust command with fixed arguments over webview shell grants.

Only the Node host was exercised. Electron, Tauri, Windows, macOS, ARM,
signing, updates, offline installer UX and real developer onboarding remain
untested. This lab establishes no adoption percentage.

## Distribution review remains open

[PyInstaller operating modes](https://pyinstaller.org/en/stable/operating-mode.html)
are platform-specific. [Its licensing terms](https://pyinstaller.org/en/stable/license.html)
include GPL-2.0-or-later with a bootloader exception and Apache-2.0 terms for
applicable files. Community hooks distinguish build hooks (GPL-2.0-or-later)
and runtime hooks (Apache-2.0). Build-only inputs also include altgraph and
setuptools (MIT) and packaging (Apache-2.0 or BSD-2-Clause). The first stock
build collected GNU Readline (GPL-3.0-or-later). The final build excludes
that unused interactive dependency.

Preserve the full [MITNC-1.0 terms](../LICENSE), including exclusions and
flow-down. The script copies that notice only. Before any redistribution
inventory each target's actual included files, origins and patches, including
CPython and stdlib notices, OpenSSL, SQLite, expat, ffi, uuid, bz2, lzma,
zlib and zstd. Review compatibility, supply all applicable notices and source
obligations, pin the builder image and verify native installation, rollback
and integrity on each target. Local hashes detect byte changes only. No
signature, provenance attestation or permission to redistribute a combined
bundle is inferred.
