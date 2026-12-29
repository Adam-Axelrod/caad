# CAAD's PC service

The same CAAD page, with the models and the CAD kernel on a computer of yours instead of in the browser:

- **The models are a folder on the PC.** Open CAAD from any computer that can reach it; nothing is stored in the browser.
- **The PC's own build123d builds them**: a page is ready in a second or two (instead of about a minute) and rebuilds are much faster.
- **Agents work on the same files, also with no page open**: they edit the Python and use the `caad` command to check, render and export. An open page shows their changes within a second or two.

```
browser ──HTTP, WebSocket──► server.mjs ──► the models folder ◄── agents (their own editor, `caad`)
                                 └──► worker.py: a kernel per page (caad_kernel.py, caad.py in native Python)
```

## Install (Linux)

Needs Node 22+ and [uv](https://docs.astral.sh/uv/).

```bash
app/service/setup.sh ~/cad-models    # Python + build123d, the built app, the `caad` command, a systemd user service
caad url                             # the links to open, once per browser
```

Run it again after pulling an update. `journalctl --user -u caad` shows the log.

## The `caad` command

| Command | |
| :-- | :-- |
| `caad list` | Projects and designs |
| `caad check bracket` | Builds it: timeline, errors, size, volume, whether each part is a valid solid. Exit code 1 when something is wrong |
| `caad render bracket` | A picture with six views (`--view iso`, `front`, … for one; `-o` for the file) |
| `caad export bracket --format stl` | Into the project's `exports/`: `stl`, `step` or `3mf` |
| `caad tool get_selection` | A tool of the open page (`bridge/tools.json`): what the user has selected, their notes, their view |
| `caad guide` | The agent's guide: how to write designs |

`check`, `render` and `export` don't need the service. They show parts as drawn: mates don't move them.

## Settings

`~/.config/caad/config.json`:

| | Default | |
| :-- | :-- | :-- |
| `workspace` | `~/cad-models` | The models folder |
| `folders` | `{}` | More folders by name, e.g. `{"robot": "~/robot/cad"}`: each shows in the workspace under its name, for designs that live with something else's code. The service saves files there but **never commits or pushes them**: that repository has its own rules. One that isn't there (yet) is left out. The page can add and remove them too: *Files → New → CAD in another repository…*, and *Remove from CAAD* in the repository's menu (its files stay) |
| `port` | `7350` | |
| `interfaces` | `["tailscale0"]` | Network interfaces to listen on besides this computer itself (`127.0.0.1`) |
| `autocommit` | `true` | When the models folder is a git repository: commit changes after a quiet minute |
| `autopush` | `false` | Also push those commits to the branch's upstream (`git push -u` once by hand first), as a backup. Never by force; tried again while offline. `caad status` says when some aren't pushed. Use a private repository unless your models are public |

## Security

**Whoever can open CAAD can run programs on the PC as you**: a design is a Python program. So:

- Every request needs the token in `~/.config/caad/token`. The link from `caad url` puts it in a cookie. To shut everyone out, delete the file and restart the service.
- It listens on this computer and the listed interfaces only. The traffic isn't encrypted by CAAD: use a private network that is (Tailscale, WireGuard), not open Wi-Fi, and never the internet.
- File access stays inside the models folder and skips hidden files; a *design's own code* isn't held back by that. Open only designs you trust.

## Edits from both sides

The page sends the version of the file its change was made from. When the file has changed since, the service writes nothing; the page then shows the other version and keeps yours one Undo away. A build that runs longer than three minutes is stopped.

Tests: `node --test tests/full/service.test.mjs` (after `npm run build`).

## Fusion designs

`caad import FILE.f3z [LINKED.f3d…] [--project P] [--name N]` writes a Fusion design (`.f3d`, or `.f3z` with its linked designs; a `.f3d` doesn't hold those, so export them too and name them after it, under their Fusion names) into a project as CAAD designs with their timeline: parameters, constrained sketches, features, bodies as parts. It prints which steps came across, what was left out and whether each finished part is the same as Fusion's. `service/cadmpeg.sh` gets the program that reads the file, [cadmpeg](https://github.com/cadmpeg/cadmpeg) (Apache-2.0); it runs without network when `bwrap` is installed. On the page the same is behind **Import** in the toolbar, in the menus of the Files tab, and when a file is dropped on the view. The service runs it in the background (`imports.mjs`), one at a time and for up to half an hour; it goes on when the page is closed. It never replaces a design: a second import gets a name of its own (`bracket_2`). Stopping it leaves nothing behind. How it works and what it knows: [docs/13](../../docs/13-fusion-import.md).
