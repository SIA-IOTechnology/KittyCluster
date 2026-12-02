# KittyCluster

**One dashboard. Every authorized node. Commands where they belong.**

KittyCluster is the cluster control UI for [KittySploit](https://github.com/SIA-IOTechnology/Kittysploit-framework). Register remote instances you are allowed to operate, see who is online, sketch the layout on a map, and run framework CLI commands against one node or the whole fleet—without opening a shell on each machine.

<p align="center">
  <img src="docs/screenshots/1.png" alt="KittyCluster topology view showing registered nodes, roles, and connection paths on a map-style canvas" width="100%">
</p>

Real UI. Master view of registered KittySploit nodes.

## Why it matters

- **Authorized nodes only.** Each slave is registered with URL, token, role, and tags—the same trust model as the framework node API.
- **Health at a glance.** Ping one node or the entire cluster; status, version, and last error stay visible in the table.
- **Topology that matches reality.** Roles (master, slave, relay), relay chains, and optional coordinates render as a living map—not just a flat list.
- **Fleet commands, one grammar.** Dispatch uses the KittySploit `CommandRegistry`. Interactive or session-breaking commands are blocked; dangerous ones need explicit confirmation in the UI.
- **History you can audit.** Every dispatch is stored locally so you can see what ran, on whom, and what came back.

## At a glance

### Register nodes and watch status

Open **Nodes**. Add a KittySploit instance that exposes `/api/node/status` and `/api/node/command` (framework node mode). Set TLS options, tags, and map coordinates if you use the topology view. **Ping all** refreshes the whole fleet.

### Map relays and downstream slaves

Some environments are not directly reachable. Register a **relay** node (or download the standalone `kittycluster_relay.py` agent from the UI) so the master talks to a downstream slave through a controlled hop.

<p align="center">
  <img src="docs/screenshots/2.png" alt="KittyCluster command dispatch view with target selection and terminal-style output per node" width="100%">
</p>

### Dispatch CLI commands from the browser

In **Commands**, type the same line you would enter in `kittysploit>`. Pick a single node, a subset, or all enabled slaves. The UI classifies the command first (safe, dangerous, blocked) and shows per-node results. **History** keeps the last runs for review.

Commands are powerful—they run on real framework instances. Use them only on systems you own or have written permission to test.

## Install via KittySploit

KittyCluster is **not a standalone app**. Install it from the [KittySploit](https://github.com/SIA-IOTechnology/Kittysploit-framework) marketplace as a **UI extension**—the same console where you run modules and manage workspaces.

**1. Install [KittySploit](https://github.com/SIA-IOTechnology/Kittysploit-framework)** (if you do not have it yet):

```bash
git clone https://github.com/SIA-IOTechnology/Kittysploit-framework.git
cd Kittysploit-framework
./install/install.sh
python3 kittyconsole.py
```

**2. Install KittyCluster from the framework shell:**

```bash
kittysploit> market install kittycluster
```

That drops the extension under `extensions/kittycluster/latest/` and creates **`launch_kittycluster.py`** at the framework root (generated file).

**3. Start the control plane** (from the KittySploit root):

```bash
python3 launch_kittycluster.py
```

Or from this repo during development:

```bash
kittysploit> market install /path/to/KittyCluster
```

**4. Open the UI**

Browse to **`http://127.0.0.1:8668`** (default). Node registry and command history are stored under `data/kittycluster/` in your framework tree unless you override `--state-dir` or `KITTYCLUSTER_STATE_DIR`.

Requires KittySploit **≥ 1.0.0** (`kittysploit_min` in `extension.toml`). If the framework root is not auto-detected, set `KITTYSPLOIT_HOME` to your install directory.

| Option | Default | Description |
|--------|---------|-------------|
| `--api-port` | `8668` | Web UI / API port |
| `--api-host` | `127.0.0.1` | API bind address |
| `--state-dir` | `data/kittycluster` | Persistent node registry and history |
| `--node-role` | `master` | Role of this local profile in topology |
| `--node-lat` / `--node-lng` | unset | Optional coordinates for the local node |
| `-v` | off | Verbose logging |

## Remote slaves

Each registered node must be a KittySploit instance that allows remote command execution through the node API (typically started with the framework’s cluster/node API enabled and a shared token). KittyCluster does not bypass authentication—it calls the same endpoints the framework exposes for authorized orchestration.

For air-gapped or NAT-heavy setups, use a **relay** role or the bundled standalone relay script so the master never needs a direct route to the inner slave.

## In the UI

- **Nodes** — register, edit, enable/disable, ping
- **Topology** — map-style view of masters, slaves, and relays
- **Commands** — classify, confirm dangerous lines, dispatch, per-node output
- **History** — local audit log of dispatches
- **Relay agent** — download stdlib-only relay helper for edge nodes

## Development

Application code lives under `src/kittycluster/`. Entry point: `src/main.py`. FastAPI app and routes: `src/kittycluster/api.py`.

MIT License—see [LICENSE](LICENSE).