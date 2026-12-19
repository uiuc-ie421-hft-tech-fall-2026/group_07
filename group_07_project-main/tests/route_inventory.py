"""Static route inventory: extract the routes the services answer and diff them against the matrix.

The extraction is deliberately heuristic evidence, not a proof: it reads the exact idioms the
codebase uses to dispatch requests (mg_match/uri equality/prefix matches in kvm-web's C++,
``path ==`` and ``re.fullmatch`` in the Python services, ``handle_path`` in the Caddyfile) and
pairs them with the HTTP methods compared within a few lines. Guards that only reject requests
(negated matches, the auth gate in main.cpp) count as path evidence but never anchor method
evidence, so a method the gate happens to mention is not attributed to a route.

The diff runs in both directions: every discovered (method, path) must have a matrix row, and
every matrix row must be discovered. Both directions are needed — the first catches a route added
without a matrix entry, the second catches a matrix row whose route was removed or renamed.
test_route_coverage.py exercises both negative controls in memory.
"""

import json
import re
from pathlib import Path

METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]
METHOD_CLASS = "(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)"

# ---------------------------------------------------------------------------
# kvm-web (C++ in src/)
# ---------------------------------------------------------------------------

CPP_LITERALS = [
    (re.compile(r'mg_match\(hm->uri,\s*mg_str\("([^"]+)"'), False),
    (re.compile(r'mg_strcmp\(hm->uri,\s*mg_str\("([^"]+)"'), False),
    (re.compile(r'(?:^|[^/\w])uri\s*==\s*"([^"]+)"'), False),
    (re.compile(r'(?:^|[^/\w])uri\s*!=\s*"([^"]+)"'), False),
    (re.compile(r'starts_with\(uri,\s*"([^"]+)"\)'), True),
    (re.compile(r'uri\.rfind\("([^"]+)",\s*0\)'), True),
]
CPP_CONST = re.compile(r'(?:constexpr const char \*\w+|const char \w+\[\]|const std::string \w+)\s*=\s*"([^"]+)"')
CPP_METHOD = re.compile(
    r'mg_strcasecmp\(hm->method,\s*mg_str\("' + METHOD_CLASS + r'"\)'
    r'|mg_strcmp\(hm->method,\s*mg_str\("' + METHOD_CLASS + r'"\)'
    r'|method_is\(hm,\s*"' + METHOD_CLASS + r'"\)')


def plausible_cpp(path):
    return (path.startswith("/") and "%" not in path and "*" not in path
            and "?" not in path and "\\" not in path and " " not in path)


def extract_web(root):
    found = []
    for source in sorted((Path(root) / "src").iterdir()):
        if not source.name.endswith(".cpp"):
            continue
        text = source.read_text()
        lines = text.split("\n")
        # The auth gate in main.cpp mentions routes while deciding read/control access; literals
        # there are evidence the path exists but must not anchor method evidence.
        gate_start, gate_end = -1, 1 << 30
        for index, line in enumerate(lines):
            if "if (!auth_is_public(hm))" in line:
                gate_start = index
            if gate_start >= 0 and gate_end == (1 << 30) and index > gate_start and "if (audit_handle_http(" in line:
                gate_end = index

        occurrences = []

        def line_of(position):
            return text.count("\n", 0, position)

        for pattern, prefix in CPP_LITERALS:
            for match in pattern.finditer(text):
                if plausible_cpp(match.group(1)):
                    occurrences.append({"p": match.group(1), "line": line_of(match.start()), "prefix": prefix})
        for match in CPP_CONST.finditer(text):
            if plausible_cpp(match.group(1)) and len(match.group(1)) >= 8:
                occurrences.append({"p": match.group(1), "line": line_of(match.start()), "prefix": True})
        if source.name == "thermal_camera.cpp":
            # rest-relative literals join the fixed module prefix /api/thermal-camera
            for match in re.finditer(r'rest\s*==\s*"([^"]+)"', text):
                occurrences.append({"p": "/api/thermal-camera" + match.group(1),
                                    "line": line_of(match.start()), "prefix": False})
            for match in re.finditer(r'rest\.rfind\("([^"]+)",\s*0\)', text):
                occurrences.append({"p": "/api/thermal-camera" + match.group(1),
                                    "line": line_of(match.start()), "prefix": True})

        literal_lines = {occurrence["line"] for occurrence in occurrences}
        for occurrence in occurrences:
            line_no = occurrence["line"]
            in_gate = gate_start >= 0 and gate_start <= line_no <= gate_end
            negated = re.search(r'!mg_match|uri\s*!=|return false', lines[line_no]) is not None
            methods = set()
            if not in_gate and not negated:
                # Collect method idioms from the anchor line and following NON-literal lines.
                # Consecutive literal lines are passed through (route tables like bmc_proxy.cpp's
                # compute one method bool for a group) but their own method idioms belong to them.
                window = [lines[line_no]]
                index = line_no + 1
                while index < min(len(lines), line_no + 8):
                    is_literal = index in literal_lines
                    if is_literal and (index - 1) not in literal_lines:
                        break
                    if not is_literal:
                        window.append(lines[index])
                    if not is_literal and index >= line_no + 3:
                        break
                    index += 1
                for match in CPP_METHOD.finditer("\n".join(window)):
                    methods.add(next(group for group in match.groups() if group))
            if not methods:
                found.append({"service": "kvm-web", "path": occurrence["p"], "prefix": occurrence["prefix"],
                              "method": None})
            else:
                for method in sorted(methods):
                    found.append({"service": "kvm-web", "path": occurrence["p"], "prefix": occurrence["prefix"],
                                  "method": method})
    return found


# ---------------------------------------------------------------------------
# Python services (kvm-hub, kvm-bmc-video)
# ---------------------------------------------------------------------------

def expand_regex(pattern):
    """Expand one of the routers' simple fullmatch regexes into path templates.

    Dynamic capture groups (anything with a character class or quantifier) collapse to a single
    ``<>`` segment, literal alternations expand, and optional groups expand both ways. This is a
    small parser for the shapes the routers use, not a general regex engine.
    """

    def parse_group(source, start):
        # source[start] == '('; returns (content, index after the matching ')')
        depth, index = 0, start
        while index < len(source):
            if source[index] == "(":
                depth += 1
            elif source[index] == ")":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        return source[start + 1:index], index + 1

    def split_top_level(source):
        parts, depth, current = [], 0, ""
        for char in source:
            if char == "(":
                depth += 1
            if char == ")":
                depth -= 1
            if char == "|" and depth == 0:
                parts.append(current)
                current = ""
                continue
            current += char
        parts.append(current)
        return parts

    def expand_seq(source):
        results, index, current = [""], 0, ""

        def flush():
            nonlocal current, results
            results = [prefix + current for prefix in results]
            current = ""

        while index < len(source):
            char = source[index]
            if char == "(":
                content, end = parse_group(source, index)
                inner = content[2:] if content.startswith("?:") else content
                optional = end < len(source) and source[end] == "?"
                if re.search(r"[\\[\]{}]", inner):
                    alternatives = ["<>"]  # dynamic capture group (character class or quantifier)
                else:
                    alternatives = expand_branches(inner)
                if optional:
                    alternatives = alternatives + [""]
                flush()
                results = [prefix + alternative for prefix in results for alternative in alternatives]
                index = end + (1 if optional else 0)
            else:
                current += char
                index += 1
        flush()
        return results

    def expand_branches(source):
        out = []
        for branch in split_top_level(source):
            out.extend(expand_seq(branch))
        return out

    return expand_branches(pattern)


def extract_python_service(root, rel_files, service, api_prefix):
    found = []
    for rel in rel_files:
        text = (Path(root) / rel).read_text()
        lines = text.split("\n")
        occurrences = []

        def line_of(position):
            return text.count("\n", 0, position)

        for match in re.finditer(r'(?:^|[^\w])path\s*==\s*"([^"]+)"', text):
            occurrences.append({"raw": match.group(1), "line": line_of(match.start()), "regex": False})
        for match in re.finditer(r're\.fullmatch\(r"([^"]+)",\s*path\)', text):
            occurrences.append({"raw": match.group(1), "line": line_of(match.start()), "regex": True})
        occurrences.sort(key=lambda occurrence: occurrence["line"])
        idiom_lines = {occurrence["line"] for occurrence in occurrences}
        for occurrence in occurrences:
            templates = expand_regex(occurrence["raw"]) if occurrence["regex"] else [occurrence["raw"]]
            # method evidence: same line + forward 8 lines, stopping where a new route idiom starts
            window = [lines[occurrence["line"]]]
            index = occurrence["line"] + 1
            while index < min(len(lines), occurrence["line"] + 9):
                if index in idiom_lines and (index - 1) not in idiom_lines:
                    break
                window.append(lines[index])
                index += 1
            wtext = "\n".join(window)
            methods = set()
            for match in re.finditer(r'method\s*(?:==|!=)\s*"(GET|POST|PUT|DELETE|PATCH|HEAD)"', wtext):
                methods.add(match.group(1))
            for match in re.finditer(r'method\s+in\s+\(([^)]+)\)', wtext):
                for inner in re.finditer(r'"(GET|POST|PUT|DELETE|PATCH|HEAD)"', match.group(1)):
                    methods.add(inner.group(1))
            for template in templates:
                if " " in template or "%" in template:
                    continue
                path = template if template.startswith("/") else api_prefix + template
                # A regex expanding to several templates is action-dispatched: the method coupling
                # per expansion is ambiguous, so emit path-level evidence only.
                ambiguous = len(templates) > 1
                if not methods or ambiguous:
                    found.append({"service": service, "path": path, "prefix": False, "method": None})
                else:
                    for method in sorted(methods):
                        found.append({"service": service, "path": path, "prefix": False, "method": method})
    return found


# ---------------------------------------------------------------------------
# Caddy edge
# ---------------------------------------------------------------------------

def extract_caddy(root):
    # handle_path strips the prefix before proxying; /whep/* is the only upstream surface the
    # services cannot themselves discover (it belongs to mediamtx).
    found = []
    text = (Path(root) / "config/Caddyfile").read_text()
    for match in re.finditer(r'handle_path\s+([^\s{]+)\s*\{', text):
        found.append({"service": "mediamtx", "path": match.group(1).rstrip("*"),
                      "prefix": True, "method": None})
    return found


HUB_FILES = ["services/kvm-hub/hub.py", "services/kvm-hub/bios_optimize.py",
             "services/kvm-hub/thermal_tuning.py", "services/kvm-hub/routine.py",
             "services/kvm-hub/hardware_profile.py", "services/kvm-hub/experiment_orchestrator.py"]


def discover(root):
    """All statically discovered route evidence, as a list of {service, path, prefix, method}."""
    return (extract_web(root)
            + extract_python_service(root, HUB_FILES, "kvm-hub", "/hub/api/")
            + extract_python_service(root, ["services/kvm-bmc-video/main.py"], "kvm-bmc-video", "")
            + extract_caddy(root))


# ---------------------------------------------------------------------------
# matrix matching and the two-direction diff
# ---------------------------------------------------------------------------

def load_matrix(root):
    return json.loads((Path(root) / "tests/role_route_matrix.json").read_text())


def normalize_matrix_path(path):
    """Matrix placeholders are typed for readers (<server>, <id>, ...); matching treats them alike."""
    return "/".join("<>" if re.fullmatch(r"<[^>]+>", segment) else segment for segment in path.split("/"))


def pattern_regex(normalized):
    parts = []
    for segment in normalized.split("/"):
        parts.append("[^/]+" if segment == "<>" else re.escape(segment))
    return re.compile("^" + "/".join(parts) + "$")


def merge_evidence(evidences):
    """service -> path -> {"prefix": bool, "methods": set}; methods merge across occurrences."""
    out = {}
    for evidence in evidences:
        by_path = out.setdefault(evidence["service"], {})
        record = by_path.setdefault(evidence["path"],
                                    {"path": evidence["path"], "prefix": evidence["prefix"], "methods": set()})
        record["prefix"] = record["prefix"] or evidence["prefix"]
        if evidence["method"]:
            record["methods"].add(evidence["method"])
    return out


def diff_matrix(matrix_rows, evidence):
    """Diff matrix rows against discovered evidence; returns problem strings naming method and path.

    Direction 1 (missing): every discovered path needs a covering matrix row and every discovered
    method needs a row with that method. Direction 2 (stale): every matrix row must be discovered.
    """
    problems = []
    by_service = merge_evidence(evidence)
    rows = [dict(row, norm=normalize_matrix_path(row["path"])) for row in matrix_rows]
    rows_by_service = {}
    for row in rows:
        rows_by_service.setdefault(row["service"], []).append(row)

    for service, by_path in sorted(by_service.items()):
        service_rows = rows_by_service.get(service, [])
        for record in sorted(by_path.values(), key=lambda record: record["path"]):
            path, prefix, methods = record["path"], record["prefix"], record["methods"]

            def covers(row):
                if prefix:
                    return row["norm"].startswith(path.rstrip("/") + "/") or row["norm"] == path
                return pattern_regex(row["norm"]).match(path) is not None

            covering = [row for row in service_rows if covers(row)]
            if not covering:
                if not methods:
                    problems.append(f"discovered route has no matrix row: {service} "
                                    f"{'prefix ' if prefix else ''}{path}")
                else:
                    for method in sorted(methods):
                        problems.append(f"discovered route has no matrix row: {service} {method} {path}")
                continue
            for method in sorted(methods):
                if not any(row["method"] == method for row in covering):
                    problems.append(f"discovered route has no matrix row: {service} {method} {path}")

    for row in rows:
        by_path = by_service.get(row["service"], {})
        regex = pattern_regex(row["norm"])
        hit = False
        for record in by_path.values():
            path, prefix = record["path"], record["prefix"]
            if prefix:
                if row["norm"].startswith(path.rstrip("/") + "/") or row["norm"] == path.rstrip("/"):
                    hit = True
                    break
                if regex.match(path.rstrip("/") + "/x"):
                    hit = True
                    break
            elif regex.match(path):
                hit = True
                break
        if not hit:
            problems.append(f"matrix row names no discovered route: {row['service']} {row['method']} {row['path']}")
    return problems


def main():
    import sys
    root = Path(__file__).resolve().parents[1]
    evidence = discover(root)
    by_service = merge_evidence(evidence)
    for service, by_path in sorted(by_service.items()):
        print(f"{service}: {len(by_path)} distinct paths")
        if "--dump" in sys.argv:
            for record in sorted(by_path.values(), key=lambda record: record["path"]):
                methods = ",".join(sorted(record["methods"])) or "?"
                print(f"  {methods:20} {'PFX' if record['prefix'] else '   '} {record['path']}")
    problems = diff_matrix(load_matrix(root)["rows"], evidence)
    print(f"diff problems: {len(problems)}")
    for problem in problems:
        print(" ", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
