"""Generate docs/TOOL_MATRIX.md from the shared catalogue, or check that it is current.

    python scripts/tool-matrix.py           rewrite the document
    python scripts/tool-matrix.py --check   exit 1 when the document is out of date

Everything in the document is read from the code: the tool registry, the phases,
the installation manifest, the routing rule, the Desktop catalogue, the built-in
flows and the Henon parser families. The only hand-written parts are the two
small tables below that say what a prompted value is, and the wording.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import api_keys, henon_export, proxy  # noqa: E402
from core.availability import KEY_GATED  # noqa: E402
from core.flow_definitions import FLOWS  # noqa: E402
from core.phases import PHASES  # noqa: E402
from core.redaction import SECRET_FIELDS  # noqa: E402
from core.tool_manifest import PLATFORMS, TOOL_MANIFEST  # noqa: E402
from core.tools import TOOLS  # noqa: E402
from desktop.catalog import catalog  # noqa: E402

DOCUMENT = ROOT / "docs" / "TOOL_MATRIX.md"

# Prompted values that name a file. Every other prompted value is plain text.
# A new placeholder that is neither a target field, the wordlist, an API key nor
# a prompt makes the generator fail, so the matrix cannot silently lose an input.
FILE_INPUTS = frozenset({"hashfile", "capfile", "userfile"})
FILE_OUTPUTS = frozenset({"outfile", "pcap"})
TARGET_FIELDS = {"host": "target host", "url": "target URL"}

PHASE_TITLES = {
    "01_osint": "OSINT and passive reconnaissance",
    "02_recon": "Network scan",
    "03_web_enum": "Web enumeration",
    "04_vulnscan": "Vulnerabilities",
    "05_exploitation": "Exploitation",
    "06_postexploit": "Post-exploitation and privileges",
    "07_passwords": "Passwords",
    "08_windows": "Windows and Active Directory",
    "09_wireless": "Wi-Fi",
    "10_network": "Network and MITM",
}
HENON_FAMILIES = {
    "hosts": "hosts", "a_record": "A records", "ports": "ports and services",
    "httpx": "web endpoints", "urls": "URL list", "nuclei": "findings", "cloud": "cloud",
}
METHODS = {"system-package": "package", "release": "release", "file": "file",
           "installer": "installer", "pip": "pip", "pip-source": "pip"}


def cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(cell(value) for value in row) + " |" for row in rows]
    return lines


def placeholders(preset: dict) -> list[str]:
    found: list[str] = []
    for part in preset["cmd"]:
        for name in re.findall(r"\{(\w+)\}", part):
            if name not in found:
                found.append(name)
    return found


def phase_of(key: str) -> str:
    return next(phase["id"] for phase in PHASES if key in phase["tools"])


def routed(tool: dict, mode: str) -> bool:
    with patch.dict(proxy.PROXY_STATE, {"mode": mode}):
        return bool(proxy.should_proxy_tool(tool))


def flow_index() -> dict[tuple[str, int], list[str]]:
    used: dict[tuple[str, int], list[str]] = {}
    for flow_key, flow in FLOWS.items():
        for step in flow["steps"]:
            used.setdefault(tuple(step), []).append(flow_key)
    return used


def consumes(key: str, preset: dict) -> str:
    prompts = preset.get("prompt") or {}
    needed_key = preset.get("needs_key")
    parts: list[str] = []
    for name in placeholders(preset):
        if name in TARGET_FIELDS:
            parts.append(TARGET_FIELDS[name])
        elif name == "wordlist":
            if not preset.get("wordlist"):
                raise ValueError(f"{key}: {{wordlist}} used without the wordlist flag")
            parts.append("wordlist")
        elif needed_key and name == f"{needed_key}_key":
            parts.append(f"{api_keys.SPEC_BY_ID[needed_key]['label']} API key")
        elif name in prompts:
            if name in FILE_OUTPUTS:
                continue
            kind = "file" if name in FILE_INPUTS else "prompt"
            secret = " (secret)" if name in SECRET_FIELDS else ""
            parts.append(f"{kind}: {prompts[name]}{secret}")
        else:
            raise ValueError(f"{key}: placeholder {{{name}}} has no known source")
    unused = [name for name in prompts if name not in placeholders(preset)]
    if unused:
        raise ValueError(f"{key}: prompted values never used: {unused}")
    return "; ".join(parts) or "nothing"


def produces(tool: dict, preset: dict) -> str:
    prompts = preset.get("prompt") or {}
    written = [f"file written by the tool: {prompts[name]}"
               for name in placeholders(preset) if name in FILE_OUTPUTS]
    if preset.get("output"):
        return "; ".join([f"`{tool['output_dir']}/{preset['output']}_*.txt`", *written])
    if written:
        return "; ".join(written)
    return "interactive session, not saved" if tool.get("interactive") else "terminal only, not saved"


def henon_family(preset: dict) -> str:
    family = henon_export._classify(preset["output"]) if preset.get("output") else ""
    return HENON_FAMILIES[family] if family else "no"


def needs(key: str, tool: dict, preset: dict) -> str:
    parts = []
    if preset.get("requires_root", tool.get("requires_root")):
        parts.append("root")
    gate = preset.get("needs_key") or KEY_GATED.get(key)
    if gate:
        parts.append(f"{api_keys.SPEC_BY_ID[gate]['label']} API key")
    if tool.get("interactive"):
        parts.append("terminal")
    if tool.get("requires_ip"):
        parts.append("IP address (a host name is resolved first)")
    return ", ".join(parts) or "none"


def route(tool: dict) -> str:
    if tool["category"] == "passwords":
        return "never routed"
    tor, vpn = routed(tool, "tor"), routed(tool, "vpn")
    if not tor and not vpn:
        return "direct only"
    return ", ".join(name for name, on in (("Tor", tor), ("VPN", vpn)) if on)


def platform_cell(key: str, platform: str) -> str:
    record = TOOL_MANIFEST[key]["platforms"][platform]
    return METHODS[record["method"]] if record["status"] == "automatic" else "manual"


def profile_rows(keys: list[str], used: dict) -> list[list]:
    rows = []
    for key in keys:
        tool = TOOLS[key]
        for index, preset in enumerate(tool["presets"]):
            rows.append([f"`{key}`", index + 1, preset["label"], consumes(key, preset),
                         produces(tool, preset), henon_family(preset), needs(key, tool, preset),
                         ", ".join(used.get((key, index), [])) or "none"])
    return rows


def findings(used: dict) -> list[str]:
    total = sum(len(tool["presets"]) for tool in TOOLS.values())
    reached = {step for step in used}
    flow_tools = {key for key, _ in reached}
    flow_phases = sorted({phase_of(key) for key in flow_tools})
    silent = sorted(key for key in TOOLS if key not in flow_tools)
    local_with_target = sorted(
        key for key, tool in TOOLS.items() if tool["category"] == "passwords"
        and any(name in TARGET_FIELDS for preset in tool["presets"] for name in placeholders(preset)))
    lines = [
        "These are observations read from the code, not proposals.",
        "",
        "1. **No step reads the output of another step.** A profile is filled from the target "
        "(`{host}`, `{url}`), the selected wordlist, a stored API key and values typed by the "
        "operator. The flow runner calls each profile in turn and passes nothing between them.",
        "2. **Subdomains found by a flow are not scanned by that flow.** The subdomain scope "
        "is filled only by the separate enumeration action of the target screen "
        "(`core/subdomains.py`). The `subfinder` and `amass` steps save their list, and the "
        "following steps still run on the base host unless the scope was filled beforehand.",
        "3. **Every saved result is the captured terminal text.** No profile asks its tool for "
        "a structured format. In flows 2 and 3 the URL lists from `katana` and `gau` are "
        "saved, and the `nuclei` step that follows scans the single target URL.",
    ]
    number = 4
    for flow_key, flow in FLOWS.items():
        unparsed = [f"`{key}`" for key, index in flow["steps"]
                    if henon_family(TOOLS[key]["presets"][index]) == "no"]
        direct = [f"`{key}`" for key, index in flow["steps"] if not routed(TOOLS[key], "tor")]
        wordlist = [f"`{key}`" for key, index in flow["steps"]
                    if TOOLS[key]["presets"][index].get("wordlist")]
        notes = []
        if unparsed:
            notes.append(f"the Henon export does not read the results of {', '.join(unparsed)}")
        if direct:
            notes.append(f"with Tor routing on, {', '.join(direct)} run directly and are shown as "
                         "`DIRECT (TOR skipped)` (`core.proxy.should_proxy_tool`)")
        if wordlist:
            notes.append(f"the chain stops at {', '.join(wordlist)} to ask for a wordlist")
        if notes:
            lines.append(f"{number}. **Flow {flow_key}, {flow['name']}:** " + "; ".join(notes) + ".")
            number += 1
    keys = list(FLOWS)
    for position, first in enumerate(keys):
        for second in keys[position + 1:]:
            one, two = FLOWS[first]["steps"], FLOWS[second]["steps"]
            if len(one) != len(two):
                continue
            same = sum(1 for a, b in zip(one, two) if tuple(a) == tuple(b))
            if same >= len(one) - 1:
                lines.append(f"{number}. **Flows {first} and {second} are the same chain** apart "
                             f"from {len(one) - same} step ({same} of {len(one)} identical)"
                             + (" and the Henon export at the end."
                                if FLOWS[second].get("export") or FLOWS[first].get("export") else "."))
                number += 1
    families_without_tool = sorted(
        label for family, label in HENON_FAMILIES.items()
        if not any(henon_export._classify(preset["output"]) == family
                   for tool in TOOLS.values() for preset in tool["presets"] if preset.get("output")))
    lines += [
        f"{number}. **Flows reach {len(reached)} of {total} profiles and {len(flow_tools)} of "
        f"{len(TOOLS)} tools**, all in phases {', '.join(f'`{p}`' for p in flow_phases)}. "
        f"The {len(silent)} tools outside every flow are: "
        + ", ".join(f"`{key}`" for key in silent) + ".",
    ]
    number += 1
    if families_without_tool:
        lines.append(f"{number}. **The Henon export has a parser with no producing profile:** "
                     + ", ".join(families_without_tool) + ".")
        number += 1
    if local_with_target:
        lines.append(f"{number}. **A network tool is treated as local:** "
                     + ", ".join(f"`{key}`" for key in local_with_target)
                     + " takes the target host and sits in the `passwords` category, which is "
                     "labelled `LOCAL / direct` and left out of VPN routing.")
    return lines


def render() -> str:
    used = flow_index()
    desktop = {entry["key"]: entry["mode"] for entry in catalog()}
    total = sum(len(tool["presets"]) for tool in TOOLS.values())
    out = [
        "# Tool matrix",
        "",
        "[Back to the README](../README.md)",
        "",
        f"What each of the {len(TOOLS)} tools and {total} profiles of the shared catalogue "
        "consumes, produces and needs. This file is generated by "
        "[`scripts/tool-matrix.py`](../scripts/tool-matrix.py) from the code; "
        "`tests/test_tool_matrix.py` fails when it no longer matches. Do not edit it by hand.",
        "",
        "## How to read it",
        "",
        "- **Consumes.** *target host* and *target URL* come from the current target. A profile "
        "that uses either runs once per host when the subdomain scope is on. *prompt* is a value "
        "typed by the operator, *file* a path typed by the operator. No profile reads the saved "
        "result of another profile.",
        "- **Produces.** A path is relative to the results directory of the target; `*` stands "
        "for the target name and the run stamp. The file holds the captured terminal text.",
        "- **Henon.** The parser family of [the Henon export](HENON_EXPORT.md) that reads the "
        "saved result, or *no*.",
        "- **Needs.** *root* is asked by the tool or the profile, *terminal* means an "
        "interactive tool that takes over the terminal.",
        "- **Route.** What `core.proxy.should_proxy_tool` allows in the CLI. *Tor*: the command "
        "is wrapped with proxychains in Tor mode. *VPN*: the VPN interface guard applies in VPN "
        "mode. *direct only*: neither. *never routed* is the `passwords` category, which the "
        "CLI labels `LOCAL / direct`.",
        "- **Desktop.** *native*: the Desktop runs a local executable; *linux*: only through a "
        "Linux backend (local, WSL or SSH); *builtin*: an engine shipped inside the application.",
        "- **Platform columns.** How the installation manifest provides the tool: a "
        "distribution *package*, a pinned *release*, *file*, *installer* or *pip* artifact, or "
        "*manual* when no automatic source is recorded.",
        "",
        "## Phases",
        "",
    ]
    out += table(["Phase", "Title", "Tools", "Profiles"], [
        [f"`{phase['id']}`", PHASE_TITLES[phase["id"]], len(phase["tools"]),
         sum(len(TOOLS[key]["presets"]) for key in phase["tools"])] for phase in PHASES])
    out += ["", "## Tools", ""]
    rows = []
    for phase in PHASES:
        for key in phase["tools"]:
            tool = TOOLS[key]
            binaries = ", ".join(f"`{name}`" for name in
                                 dict.fromkeys([tool["binary"], *tool.get("binary_alternatives", [])]))
            rows.append([f"`{key}`", f"`{phase['id']}`", binaries, len(tool["presets"]),
                         route(tool), desktop[key],
                         *[platform_cell(key, platform) for platform in PLATFORMS]])
    out += table(["Tool", "Phase", "Binary", "Profiles", "Route", "Desktop", *PLATFORMS], rows)
    out += ["", "## Profiles", ""]
    for phase in PHASES:
        out += [f"### `{phase['id']}` {PHASE_TITLES[phase['id']]}", ""]
        out += table(["Tool", "#", "Profile", "Consumes", "Produces", "Henon", "Needs", "Flows"],
                     profile_rows(phase["tools"], used))
        out.append("")
    out += ["## Flows", ""]
    for flow_key, flow in FLOWS.items():
        export = " The Henon export is written when the last step ends." if flow.get("export") else ""
        out += [f"### Flow {flow_key}: {flow['name']}", "", f"{len(flow['steps'])} steps.{export}", ""]
        rows = []
        for position, (key, index) in enumerate(flow["steps"], 1):
            tool, preset = TOOLS[key], TOOLS[key]["presets"][index]
            rows.append([position, f"`{key}`", index + 1, preset["label"], consumes(key, preset),
                         produces(tool, preset), henon_family(preset), route(tool)])
        out += table(["Step", "Tool", "#", "Profile", "Consumes", "Produces", "Henon", "Route"], rows)
        out.append("")
    out += ["## Findings", ""]
    out += findings(used)
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        current = DOCUMENT.read_text(encoding="utf-8") if DOCUMENT.exists() else ""
        if current != text:
            print("docs/TOOL_MATRIX.md is out of date: run python scripts/tool-matrix.py")
            return 1
        return 0
    DOCUMENT.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
