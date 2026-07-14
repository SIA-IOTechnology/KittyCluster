# KittyCluster

`KittyCluster` is a KittySploit UI extension for managing authorized KittySploit nodes from a central dashboard.

## Features

- Register remote KittySploit nodes with URL, token, role, tags, and coordinates
- Check node health and visualize the topology on a map-style view
- Send KittySploit CLI commands to one node or to all enabled nodes
- Keep a local command dispatch history
- Run the same extension in node mode to expose `/api/node/status` and `/api/node/command`

## Installation

From the KittySploit-framework console:

```bash
kittysploit> market install kittycluster
```

The marketplace installer downloads the extension into `extensions/kittycluster/` and creates a launcher at the KittySploit project root:


## Usage

Start the dashboard from the KittySploit root directory:

```bash
python3 launch_kittycluster.py
```

Then open the web interface (default: `http://127.0.0.1:8668`).

Commands are executed through the same `CommandRegistry` path as the KittySploit CLI. Interactive/session-breaking commands are blocked, and dangerous commands require explicit confirmation from the UI/API.

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/1.png" alt="Topology view"></td>
    <td width="50%"><img src="docs/screenshots/2.png" alt="Commands view"></td>
  </tr>
  <tr>
    <td align="center"><i>Network topology</i></td>
    <td align="center"><i>Command view</i></td>
  </tr>
</table>
